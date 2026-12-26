"""One personal canvas, one session budget and durable submission IDs."""
import json
import ctypes
import os
import secrets
import threading
import time
import uuid

from dreamina import DATA, Problem, binding, call, digest, local_prices, models, personal_space, prepare, project_file, uid


def save(path, value):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def job_path(job_id):
    return DATA / "tasks" / f"{uuid.UUID(str(job_id))}.json"


def read_job(job_id):
    path = job_path(job_id)
    if not path.is_file():
        raise Problem("找不到这项任务。", 404, "unknown_job")
    job = load(path)
    owner = binding().get("owner")
    if owner and job.get("owner", owner) != owner:
        raise Problem("任务属于另一即梦账号，请切换账号查看。", 403, "account_changed")
    if owner and "owner" not in job:
        project = project_file(owner)
        if not project.exists() or job.get("project") != load(project)["id"]:
            raise Problem("原画布与当前账号不匹配。", 403, "account_changed")
    return job


def record(job, **changes):
    job.update(changes)
    save(job_path(job["id"]), job)


def check_subject(data, owner):
    subject = data.get("consumptionSubject") or {}
    if (str(subject.get("kind")).lower() != "personal" or subject.get("teamId")
            or digest(str(subject.get("userId")).encode()) != owner):
        raise Problem("即梦返回的扣分账号与当前个人空间不匹配。", 409, "space_mismatch")


def project_for(owner):
    path = project_file(owner)
    if not path.exists():
        save(path, {"id": uid(), "owner": owner, "ready": False})
    project = load(path)
    if project["owner"] != owner:
        raise Problem("即梦账号已切换，请登录首次启用此服务的账号。", 409, "account_changed")
    if not project["ready"]:
        result = call("canvas", "create", "本机 API 创作", "--project-id", project["id"])
        if result["project"]["projectId"] != project["id"]:
            raise Problem("即梦画布编号与请求不一致。", 409)
        project.update(ready=True, url=result["project"].get("webUrl"))
        save(path, project)
    return project["id"]


def create_args(job, options, resources):
    title = "画布图片" if job["kind"] == "image" else "画布视频"
    args = ["node", "create", job["kind"], "--title", title, "--node-id", job["node"],
            "--project-id", job["project"], "--update-id", job["update"], *options]
    for resource in resources:
        args.extend(["--ref", f"res:{resource}"])
    return args


def verify(job, options, mode):
    args = create_args(job, options, job["uploads"])
    result = call(*args, "--run", "--submit-id", job["id"], "--credit-ceiling", 0, "--dry-run")
    if result.get("dryRun") is not True or result.get("sideEffects") != []:
        raise Problem("即梦未返回有效的本地校验结果。", 502)
    plan = result["plan"]["generation"]
    expected = {"model": job["model"], "mode": mode, "outputCount": job["count"]}
    fields = {"--ratio":"ratio", "--width":"width", "--height":"height",
              "--resolution":"resolution", "--duration":"durationSeconds"}
    for flag, value in zip(options[::2], options[1::2]):
        if flag in fields:
            expected[fields[flag]] = value
    for field, value in expected.items():
        if plan.get(field) != value:
            raise Problem(f"即梦预检返回的 {field} 与所选参数不一致，已停止提交。", 409, "plan_mismatch")
    return {"dry_run": True, "model": job["model"], "mode": mode, "count": job["count"],
            "references": len(job["uploads"]), "parameters": {
                key: plan[key] for key in ("ratio", "width", "height", "resolution", "durationSeconds")
                if key in plan}}


def confirmation_text(job, prompt, cost):
    price = local_prices().get(job["model"], {})
    name = job.get("display_name") or job["model"]
    count = job["count"]
    video = job["kind"] == "video"
    output = f"{job['seconds']} 秒" if video else f"{count} 张"
    source = {"t2i": "文生图", "i2i": "图生图", "t2v": "文生视频",
              "first_last_frame": "首尾帧" if len(job["uploads"]) == 2 else "首帧生视频",
              "m2v": "全能参考"}[job["mode"]]
    unit = "秒" if video else "张"
    average = cost / (job["seconds"] if video else count)
    kinds = job.get("media", ["image"] * len(job["uploads"]))
    reference = " · ".join(f"{label} {kinds.count(kind)} {unit}" for kind, label, unit in (
        ("image", "参考图", "张"), ("video", "参考视频", "段"), ("audio", "参考音频", "段"))
        if kind in kinds) or "无参考图"
    ratio = job.get("ratio")
    selection = " · ".join(filter(None, [ratio, job["size"], output, reference]))
    notice = ""
    if job["model"].endswith("_draft"):
        notice = "样片有有效期，过期后无法转正片。转正片需另行报价。\n"
    elif price.get("base") == 0 and cost > 0:
        notice = "本次报价高于菜单中的 0 积分参考价。\n"
    balance = job.get("before")
    if balance is not None:
        notice += f"即梦可用 {balance} 积分，按上限扣除后预计剩余 {balance - cost} 积分。\n"
    return (f"本次最多 {cost} 积分，平均 {average:g} 积分/{unit}\n"
            f"{name}  ·  {source}\n{selection}\n"
            f"{notice}\n{prompt.strip()[:115]}\n\n"
            "是否仅确认这一次生成？60 秒内未确认将保留草稿。")


def confirm_one(job, prompt, cost):
    question = confirmation_text(job, prompt, cost)
    # IDYES (6) is the only accepting response. No is the default.
    result = ctypes.windll.user32.MessageBoxTimeoutW(
        None, question, "BeefTV · 即梦积分确认", 0x00050000 | 0x124, 0, 60000)
    return result == 6


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.limit = self.reserved = 0
        self.ask_each = True
        self.owner = None
        self.last = ""
        self.switching = False

    def set_limit(self, value):
        if type(value) is not int or value < 0:
            raise Problem("请输入非负整数。")
        with self.lock:
            if value:
                space = personal_space()
                if self.owner and self.owner != space["owner"]:
                    raise Problem("本次服务已关联另一账号，请重新启动。", 409)
                self.owner = space["owner"]
                if value < self.reserved:
                    raise Problem(f"本次已预留 {self.reserved} 积分，可暂停生成或增大总上限。")
            self.limit = value
            self.ask_each = False

    def ask_for_each_task(self):
        with self.lock:
            self.limit = 0
            self.ask_each = True

    def submit(self, kind, body, refs, idem, dry, beef=False):
        model, mode, count, args = prepare(kind, body, refs)
        options = dict(zip(args[::2], args[1::2]))
        size = options.get("--resolution") or str(body["size"])
        seconds = options.get("--duration")
        fingerprint = digest(json.dumps([
            kind, args, [(ref.role, digest(ref.data if isinstance(ref.data, bytes)
                                           else ref.data.encode())) for ref in refs]
        ]).encode())
        job_id = uid() if not idem else str(uuid.UUID(hex=digest(idem.encode())[:32], version=4))
        job = {"id": job_id, "kind": kind, "model": model, "count": count, "created": int(time.time()),
               "size": size, "ratio": options.get("--ratio"), "seconds": seconds, "mode": mode,
               "fingerprint": fingerprint, "project": uid(), "node": "node_" + secrets.token_hex(5),
               "update": uid(), "uploads": [uid() for _ in refs], "status": "preparing"}
        if dry:
            return verify(job, args, mode)
        job["display_name"] = models()[model].get("displayName") or model
        job["media"] = [ref.kind for ref in refs]
        with self.lock:
            if self.switching:
                raise Problem("即梦正在切换账号，请完成授权后再提交。", 409, "account_changed")
            if job_path(job_id).exists():
                job = read_job(job_id)
                if job["fingerprint"] != fingerprint:
                    raise Problem("相同 Idempotency-Key 已用于不同任务。", 409, "key_conflict")
                if job["status"] in ("preparing", "blocked"):
                    raise Problem("原请求停在提交前，请核对面板和原任务。", 409, job["status"], id=job_id)
                return job
            ask = beef and self.ask_each
            if not ask and self.limit <= self.reserved:
                raise Problem("生成已暂停或预算用完，请打开即梦设置面板调整本次总上限。",
                              402, "budget_disabled")
            if beef:
                # Check the CLI's actual plan before creating drafts or uploading references.
                verify(job, args, mode)
            space = personal_space()
            owner = space["owner"]
            job.update(owner=owner, before=space.get("credits"))
            if self.owner is not None and owner != self.owner:
                raise Problem("当前即梦账号已更换，生成已停止。", 409, "account_changed")
            self.owner = owner
            job["project"] = project_for(self.owner)
            record(job)
            try:
                resources = [ref.upload(job["project"], rid) for ref, rid in zip(refs, job["uploads"])]
                result = call(*create_args(job, args, resources))
                if (result["node"]["nodeId"] != job["node"]
                        or result["node"]["projectId"] != job["project"]):
                    raise Problem("即梦返回的节点与当前任务不匹配。", 409)
                self.run_saved(job, body["prompt"] if ask else None)
            except Problem as exc:
                exc.error["id"] = job_id
                if job["status"] == "preparing":
                    record(job, status="blocked", blockedReason=exc.error.get("code"))
                    self.last = str(exc)
                else:
                    self.last = f"请核对原任务 {job_id}，已保留预算。"
                raise
        return job

    def run_saved(self, job, confirmation_prompt=None):
        target = ["--project-id", job["project"], "--node-id", job["node"]]
        quote = call("node", "quote", *target)
        check_subject(quote, self.owner)
        items = quote.get("items", [])
        cost = quote.get("totalMaxCredits")
        if (type(cost) is not int or cost < 0 or len(items) != 1 or items[0].get("error")
                or items[0].get("nodeId") != job["node"] or items[0].get("maxCredits") != cost):
            raise Problem("即梦尚未给出完整报价，请核对画布草稿。", 409, "quote_unavailable")
        job["quoted"] = cost
        if job.get("before") is not None and cost > job["before"]:
            raise Problem(f"即梦报价 {cost} 积分，账号可用 {job['before']} 积分，已保留草稿。", 402, "insufficient_credits")
        if confirmation_prompt is not None:
            if not confirm_one(job, confirmation_prompt, cost):
                raise Problem("本次生成已取消，草稿保留在即梦画布。", 409, "declined")
        elif cost > self.limit - self.reserved:
            raise Problem(f"本次报价 {cost} 积分，剩余预算 {self.limit - self.reserved} 积分。已保留草稿。",
                          402, "over_budget", quoted=cost)
        auth = call("node", "confirm", *target, "--credit-ceiling", cost)
        check_subject(auth, self.owner)
        if auth.get("creditCeiling") != cost or not auth.get("creditConfirmationToken"):
            raise Problem("即梦未确认本次积分上限。", 409, "credit_check_failed")
        # Record the attempt before crossing the billable boundary. Never replay it on timeout.
        record(job, status="unknown", quoted=cost)
        if confirmation_prompt is None:
            self.reserved += cost
        result = call("node", "run", *target, "--submit-id", job["id"],
                      "--credit-token", auth["creditConfirmationToken"])
        item = result["items"][0]
        if item.get("submitId") != job["id"] or item.get("nodeId") != job["node"]:
            raise Problem("即梦受理结果待核对，请查询原任务。", 409, "unknown_submission")
        status = str(item.get("state")).lower()
        if status == "rejected":
            record(job, status="failed")
            raise Problem("即梦拒绝了此任务，请核对即梦画布。", 400, "rejected")
        if status != "accepted":
            raise Problem("受理状态待确认，请查询原任务。", 409, "unknown_submission")
        record(job, status="queued")
        self.last = f"{job['model']} 已提交，本次预留 {cost} 积分。"


def failure_details(data, resources):
    """Keep the actionable upstream reason without copying private prompts or URLs."""
    failed = next((r for r in resources if str(r.get("state", "")).lower() == "failed"), {})
    code = str(failed.get("serviceCode") or failed.get("errorCode") or data.get("serviceCode") or "")
    if not code.isascii() or not code.isdecimal() or len(code) > 10:
        code = ""
    raw = str(failed.get("message") or data.get("message") or "").lower()
    if code == "20102" or "generated text failed content moderation" in raw:
        reason = "生成文本未通过内容审核，请核对文本和素材。"
        category = "content_moderation"
    elif "content moderation" in raw:
        reason = "内容审核未通过，请核对素材。"
        category = "content_moderation"
    else:
        reason = "生成失败，请在即梦原画布查看任务详情。"
        category = "generation_failed"
    prefix = f"即梦 {code} · " if code else "即梦 · "
    message = prefix + reason + "积分结算请查即梦积分明细。"
    result = {"code": category, "message": message}
    if code:
        result["serviceCode"] = code
    return result


def from_node(job):
    """Recover only resources belonging to this submission, even on a reused canvas."""
    if not job.get("node"):
        return job
    doc = call("node", "show", "--node-id", job["node"], "--project-id", job["project"], timeout=20)
    if doc.get("projectId") != job["project"]:
        return job
    for row in doc.get("nodes", []):
        node = row.get("node") or {}
        if (node.get("nodeId") != job["node"] or node.get("projectId") != job["project"]
                or node.get("type") != job["kind"]):
            continue
        resources = [r for r in node.get("resources", []) if r.get("submitId") == job["id"]
                     and r.get("type") == job["kind"] and r.get("sourceProjectId", job["project"]) == job["project"]]
        if resources:
            update_results(job, "success", resources)
        break
    return job


def update_results(job, state, results):
    success = {"success", "succeeded", "completed"}
    failures = {"failed", "canceled", "cancelled", "rejected"}
    states = [str(r.get("state") or r.get("status") or "").lower() for r in results]
    if state in failures or any(value in failures for value in states):
        normalized = [dict(r, state=s) for r, s in zip(results, states)]
        job.update(status="failed", error=failure_details({"state": state}, normalized))
    elif (state in success and len(results) == job["count"] and all(value in success for value in states)
          and all(r.get("resourceId") for r in results)
          and len({r["resourceId"] for r in results}) == job["count"]):
        job.update(status="completed", resources=[r["resourceId"] for r in results])
    elif state in ("pending", "running", "processing", "queued", "in_progress") or results:
        job["status"] = "in_progress"
    else:
        job["status"] = "unknown"


def poll(job, wait=False):
    if job["status"] not in ("queued", "in_progress", "unknown"):
        return job
    task = ["operation", "wait" if wait else "status", job["id"], "--project-id", job["project"]]
    if wait:
        task.extend(["--timeout", "85s", "--interval", "3s"])
    try:
        data = call(*task, timeout=100 if wait else 25)
    except Problem as exc:
        if exc.error.get("code") in ("jimeng_40012", "cli_interrupted", "cli_invalid_response"):
            return from_node(job)
        exc.error.update(id=job["id"], status_url="/v1/jobs/" + job["id"])
        raise
    state = str(data.get("state") or data.get("status") or "").lower()
    results = data.get("resources") or []
    if any(r.get("submitId", job["id"]) != job["id"] for r in results):
        return from_node(job)
    update_results(job, state, results)
    if job["status"] == "failed" and (data.get("serviceCode") or data.get("message")) and not job["error"].get("serviceCode"):
        job["error"] = failure_details(data, results)
    if job["status"] == "unknown" or (state in ("success", "succeeded", "completed") and job["status"] == "in_progress"):
        return from_node(job)
    return job
