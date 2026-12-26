"""One personal canvas, one session budget and durable submission IDs."""
import json
import os
import secrets
import threading
import time
import uuid

import artifacts
from dreamina import DATA, Problem, binding, call, digest, models, personal_space, prepare, project_file, uid
from specs import check_draft, check_fields, check_uploaded_frames, expected_generation, validate_frames


ACTIVE = {"queued", "in_progress", "unknown"}
record_lock = threading.RLock()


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
    with record_lock:
        job.update(changes)
        save(job_path(job["id"]), job)


def recoverable(job, retry):
    """Reconnect a lost delivery before a second paid run of the same request."""
    for path in sorted((DATA / "tasks").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        previous = load(path)
        if (previous.get("owner") != job["owner"] or previous.get("fingerprint") != job["fingerprint"]
                or previous.get("kind") != job["kind"]):
            continue
        if job.get("action") and job["action"] == previous.get("action"):
            # Additional items belonging to the same visible multi-video action.
            continue
        if job.get("nodeKey") and previous.get("nodeKey") and job["nodeKey"] != previous["nodeKey"]:
            continue
        status = previous.get("status")
        if status in ACTIVE:
            return read_job(previous["id"])
        if status == "completed":
            if retry or ("delivery" in previous and len(previous["delivery"]) < previous["count"]):
                return read_job(previous["id"])
            break
        if status == "failed":
            break
    return None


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
    expected = expected_generation(job, dict(zip(options[::2], options[1::2])))
    check_fields(plan, expected, "预检")
    return {"dry_run": True, "model": job["model"], "mode": mode, "count": job["count"],
            "references": len(job["uploads"]), "parameters": {
                key: plan[key] for key in ("ratio", "width", "height", "resolution", "durationSeconds")
                if key in plan}}


def click_key(model, kind, mode, prompt, size, ratio, seconds, images, videos, audios):
    # The desktop may use CRLF while the protocol serializes LF.
    text = prompt.strip().replace("\r\n", "\n")
    return (model, kind, mode, digest(text.encode()), size.lower(), ratio, seconds, images, videos, audios)


def check_video_sound(job):
    """Called inside the submission lock, before uploads, drafts or charges."""
    if job["kind"] != "video" or job.get("allowSilent"):
        return
    if job["model"] == "seedance_pro_fast":
        raise Problem("1.0 Fast 按无声模型处理，已在扣费前停止。请换模型，或在费用明细中选择本次接受无声。",
                      403, "audio_required")
    history = []
    for file in (DATA / "tasks").glob("*.json"):
        previous = load(file)
        if (previous.get("kind") != "video" or previous.get("allowSilent")
                or any(previous.get(k) != job.get(k) for k in ("owner", "model", "mode", "size"))
                or (job.get("canvasKey") and previous.get("canvasKey")
                    and previous["canvasKey"] != job["canvasKey"])):
            continue
        if previous.get("status") in ACTIVE:
            raise Problem("上一条视频仍在生成，请先核对它的声音。本条已在扣费前停止。",
                          403, "audio_pending")
        if previous.get("status") == "completed":
            history.append(previous)
    if not history:
        if job["count"] > 1:
            raise Problem("请先生成 1 条验证声音，再批量生成。", 403, "audio_pending")
        return
    last = max(history, key=lambda j: (j.get("submittedAt", 0), j.get("created", 0)))
    for index in range(last["count"]):
        sound = artifacts.sound_check(last, index)
        if sound == "audible":
            continue
        if sound in ("missing", "quiet"):
            raise Problem("上一条原片无音轨或音量极低，本次已在扣费前停止。请更换模型或选择本次接受无声。",
                          403, "audio_required")
        if sound == "track":
            raise Problem("检测到音轨，需要 FFmpeg 验证音量后继续。也可在费用明细中选择本次接受无声。",
                          403, "audio_pending")
        raise Problem("上一条原片的声音尚未核实，本次已在扣费前停止。请先取回原片。", 403, "audio_pending")


class CanvasLimits:
    """Consume a displayed credit cap only for the corresponding desktop action."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pending = {}
        self.account = secrets.token_urlsafe(18)

    def reset(self):
        with self.lock:
            self.account = secrets.token_urlsafe(18)
            self.pending.clear()

    def register(self, data):
        for name in ("nodeId", "model", "kind", "prompt", "resolution"):
            if not isinstance(data.get(name), str) or not data[name].strip():
                raise Problem("请在画布填写完整的生成参数。")
        kind = data["kind"]
        mode = data.get("mode")
        if mode not in (("t2i", "i2i") if kind == "image" else ("t2v", "first_last_frame", "m2v")):
            raise Problem("请明确选择参考模式。", 400, "selection_mismatch")
        seconds = data.get("seconds") if kind == "video" else None
        ratio = data.get("ratio")
        count, ceiling = data.get("count"), data.get("ceiling")
        refs = [data.get(key) for key in ("images", "videos", "audios")]
        if (kind not in ("image", "video") or type(count) is not int or not 1 <= count <= 100
                or type(ceiling) is not int or not 0 <= ceiling <= 10**9
                or any(type(n) is not int or not 0 <= n <= 70 for n in refs)
                or (kind == "video" and (type(seconds) is not int or seconds < 1))
                or (ratio is not None and not isinstance(ratio, str))):
            raise Problem("请核对画布的数量、时长和积分上限。")
        key = click_key(data["model"], kind, mode, data["prompt"], data["resolution"], ratio, seconds, *refs)
        with self.lock:
            if data.get("accountSession") != self.account:
                raise Problem("请先在 BeefTV 刷新即梦账号。", 403, "account_changed")
            now = time.monotonic()
            self.pending = {node: row for node, row in self.pending.items() if row["expires"] > now}
            canvas = data.get("canvasId")
            self.pending[data["nodeId"]] = dict(key=key, expires=now + 45, count=count, ceiling=ceiling,
                                                canvas=canvas if isinstance(canvas, str) else None,
                                                action=uid(), retry=data.get("retry") is True,
                                                allow_silent=kind == "video" and count == 1 and data.get("allowSilent") is True)

    def consume(self, job, prompt, *, enforce_selection=False):
        refs = job["media"]
        key = click_key(job["model"], job["kind"], job["mode"], prompt,
                        job.get("selectedSize", job["size"]), job.get("selectedRatio", job.get("ratio")), job.get("seconds"),
                        refs.count("image"), refs.count("video"), refs.count("audio"))
        with self.lock:
            conflict = False
            for node, row in list(self.pending.items()):
                if row["expires"] <= time.monotonic():
                    del self.pending[node]
                    continue
                if (row["key"] != key or job["count"] > row["count"]
                        or (job["kind"] == "image" and job["count"] != row["count"])):
                    if row["key"][3] == key[3]:
                        conflict = True
                    continue
                # BeefTV can split one multi-output click into individual requests.
                # Even an interrupted submission consumes its share, never a second allowance.
                portion = row["ceiling"] * job["count"] // row["count"]
                row["count"] -= job["count"]
                row["ceiling"] -= portion
                if not row["count"]:
                    del self.pending[node]
                job.update(nodeKey=digest(node.encode()), action=row["action"], retry=row["retry"])
                if row["allow_silent"]:
                    job["allowSilent"] = True
                if row["canvas"]:
                    job["canvasKey"] = digest(row["canvas"].encode())
                if row["count"]:
                    row["expires"] = time.monotonic() + 180
                return portion
            if enforce_selection and conflict:
                raise Problem("收到的参数与本次画布选择不一致，已拦截提交。", 403, "selection_mismatch")
        return None


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.canvas = CanvasLimits()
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
            self.canvas.reset()
            self.limit = value
            self.ask_each = False

    def ask_for_each_task(self):
        with self.lock:
            self.canvas.reset()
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
        if beef and body.get("_custom_selection"):
            job["selectedSize"], job["selectedRatio"] = body["_custom_selection"]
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
            per_click = beef and self.ask_each
            if not per_click and self.limit <= self.reserved:
                raise Problem("生成已暂停或预算用完，请打开即梦设置面板调整本次总上限。",
                              402, "budget_disabled")
            if beef:
                validate_frames(mode, job["ratio"], refs)
                # Check the CLI's actual plan before creating drafts or uploading references.
                verify(job, args, mode)
            space = personal_space()
            owner = space["owner"]
            job.update(owner=owner, before=space.get("credits"))
            if self.owner is not None and owner != self.owner:
                raise Problem("当前即梦账号已更换，生成已停止。", 409, "account_changed")
            self.owner = owner
            selected = self.canvas.consume(job, body["prompt"], enforce_selection=True) if beef else None
            ceiling = selected if per_click else None
            if beef and not idem:
                previous = recoverable(job, job.pop("retry", False))
                if previous:
                    return previous
            if per_click and selected is None:
                raise Problem("画布参数未核对通过。请核对模型、分辨率、比例、数量、时长和参考模式后再提交。",
                              403, "selection_mismatch")
            if beef:
                check_video_sound(job)
                job["delivery"] = []
            job["project"] = project_for(self.owner)
            record(job)
            try:
                resources = [ref.upload(job["project"], rid) for ref, rid in zip(refs, job["uploads"])]
                if beef:
                    job["uploads"] = resources
                    check_uploaded_frames(call, job, resources)
                result = call(*create_args(job, args, resources))
                if (result["node"]["nodeId"] != job["node"]
                        or result["node"]["projectId"] != job["project"]):
                    raise Problem("即梦返回的节点与当前任务不匹配。", 409)
                self.run_saved(job, ceiling, expected_generation(job, options) if beef else None)
            except Problem as exc:
                exc.error["id"] = job_id
                if job["status"] == "preparing":
                    record(job, status="blocked", blockedReason=exc.error.get("code"))
                    self.last = str(exc)
                else:
                    self.last = f"请核对原任务 {job_id}，已保留预算。"
                    if job["status"] == "unknown" and beef:
                        return job
                raise
        return job

    def run_saved(self, job, ceiling=None, expected=None):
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
        available = self.limit - self.reserved if ceiling is None else ceiling
        if cost > available:
            hint = ("请调整本次总预算。" if ceiling is None else "请点画布费用设置本次上限，再点生成。")
            raise Problem(f"即梦报价 {cost} 积分，可用上限 {available} 积分。已保留草稿。{hint}",
                          402, "over_budget", quoted=cost)
        if expected is not None:
            check_draft(call, job, expected)
        auth = call("node", "confirm", *target, "--credit-ceiling", cost)
        check_subject(auth, self.owner)
        if auth.get("creditCeiling") != cost or not auth.get("creditConfirmationToken"):
            raise Problem("即梦未确认本次积分上限。", 409, "credit_check_failed")
        # The credit token bounds cost but does not freeze the saved draft.
        if expected is not None:
            check_draft(call, job, expected)
        # Record the attempt before crossing the billable boundary. Never replay it on timeout.
        record(job, status="unknown", quoted=cost, submittedAt=int(time.time()))
        if ceiling is None:
            self.reserved += cost
        result = call("node", "run", *target, "--submit-id", job["id"],
                      "--credit-token", auth["creditConfirmationToken"])
        items = result.get("items") if isinstance(result, dict) else None
        item = items[0] if isinstance(items, list) and len(items) == 1 else None
        if not isinstance(item, dict) or item.get("submitId") != job["id"] or item.get("nodeId") != job["node"]:
            raise Problem("即梦受理结果待核对，请查询原任务。", 409, "unknown_submission")
        status = str(item.get("state")).lower()
        if status == "rejected":
            record(job, status="failed")
            raise Problem("即梦拒绝了此任务，请核对即梦画布。", 400, "rejected")
        if status != "accepted":
            raise Problem("受理状态待确认，请查询原任务。", 409, "unknown_submission")
        # A slow run acknowledgement can arrive after a successful status lookup.
        with record_lock:
            existing = read_job(job["id"])
            if existing["status"] == "unknown":
                record(job, status="queued", acceptedAt=int(time.time()))
            else:
                job.update(existing)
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
    successful = list(dict.fromkeys(r["resourceId"] for r, value in zip(results, states)
                                    if value in success and r.get("resourceId")))
    if state in failures or (any(value in failures for value in states)
                             and len(states) == job["count"] and all(v in failures | success for v in states)):
        normalized = [dict(r, state=s) for r, s in zip(results, states)]
        job.update(status="failed", error=failure_details({"state": state}, normalized))
        if successful:
            job["partial"] = successful
    elif state in success and len(results) == len(successful) == job["count"]:
        job.update(status="completed", resources=successful)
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
    if any(r.get("submitId", job["id"]) != job["id"]
           or r.get("sourceProjectId", job["project"]) != job["project"]
           or r.get("type", job["kind"]) != job["kind"] for r in results):
        return from_node(job)
    update_results(job, state, results)
    if job["status"] == "failed" and (data.get("serviceCode") or data.get("message")) and not job["error"].get("serviceCode"):
        job["error"] = failure_details(data, results)
    if job["status"] == "unknown" or (state in ("success", "succeeded", "completed") and job["status"] == "in_progress"):
        return from_node(job)
    return job
