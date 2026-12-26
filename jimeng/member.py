"""BeefTV's local account view. The official CLI owns login and account credentials."""
import os
import re
import secrets
import threading
import time

import psutil
from fastapi import Request
from fastapi.responses import JSONResponse, Response

import catalog
import dreamina
import artifacts
from dreamina import DATA, Problem, binding, call, personal_space, project_file
from jobs import ACTIVE, failure_details, load, read_job, record, record_lock, save

ORIGINS = {"http://wails.localhost", "https://wails.localhost"}
ROUTES = {"/member/status": "GET", "/member/login": "POST", "/member/sync": "POST",
          "/member/intent": "POST", "/member/recover": "POST", "/member/open": "POST",
          "/member/video": "POST", "/member/ledger": "POST"}


def desktop_client(port, server_port=17891):
    """Only the current user's BeefTV WebView may read the local account view."""
    try:
        pid = next((row.pid for row in psutil.net_connections(kind="tcp4") if row.pid
                    and row.laddr == ("127.0.0.1", port) and row.raddr == ("127.0.0.1", server_port)), None)
        if not pid:
            return False
        process = psutil.Process(pid)
        if process.username() != psutil.Process().username():
            return False
        if process.name().lower() not in ("msedgewebview2.exe", "beeftv.exe"):
            return False
        return any(p.name().lower() == "beeftv.exe" for p in [process, *process.parents()])
    except (psutil.Error, OSError):
        return False


def bind_current():
    space = personal_space()
    current = binding()
    if not (DATA / "member.json").exists():
        save(DATA / "member.json", {"profile": current["profile"], "owner": space["owner"]})
    return space


_known_failures = {}


def old_failure(job):
    key = (job["project"], job["id"])
    if key not in _known_failures:
        try:
            receipt = call("operation", "status", job["id"], "--project-id", job["project"], timeout=7)
            _known_failures[key] = failure_details(receipt, receipt.get("resources") or [])
        except Problem:
            return {}
    return _known_failures[key]


def video_fields(job):
    """Use the provider's tier. A square 480p clip can have 640 x 640 pixels."""
    saved = job.get("videoSpec") or {}
    resources = job.get("resources") or []
    verified = bool(job["status"] == "completed" and resources and saved.get("resourceId") == resources[0])
    return {"requested": job.get("size"), "resolution": saved["resolution"] if verified else job.get("size"),
            "seconds": job.get("seconds"), "verified": verified,
            "width": saved.get("width") if verified else None, "height": saved.get("height") if verified else None}


def video_spec(job, profile):
    resource = job["resources"][0]
    try:
        result = call("resource", "get", resource, "--project-id", job["project"], profile=profile, timeout=8)
    except Problem:
        return None
    if (result.get("resourceId") != resource or result.get("sourceProjectId") != job["project"]
            or result.get("submitId", job["id"]) != job["id"] or result.get("type") != "video"
            or result.get("status") not in ("success", "succeeded", "completed")):
        return None
    video = result.get("video") or {}
    width, height = video.get("width"), video.get("height")
    resolution = video.get("resolution")
    if (not isinstance(resolution, str) or not re.fullmatch(r"[0-9]{1,5}(?:[.][0-9])?[pPkK]", resolution)
            or type(width) is not int or type(height) is not int or min(width, height) < 1):
        return None
    return {"resourceId": resource, "resolution": resolution, "width": width, "height": height}


def recent(owner):
    folder = DATA / "tasks"
    canvas = project_file(owner)
    project = load(canvas)["id"] if canvas.exists() else None
    items = []
    for path in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            job = load(path)
            if job.get("owner") != owner and ("owner" in job or not project or job.get("project") != project):
                continue
            row = {k: job.get(k) for k in ("id", "model", "created", "status", "quoted", "finishedAt",
                                           "saved", "restored", "count", "kind", "downloadPending")}
            row["recoverable"] = row["status"] in ACTIVE or row["status"] == "completed" or bool(job.get("partial"))
            if row["kind"] == "video":
                row.update(video_fields(job))
            error = job.get("error") or {}
            if job.get("downloadPending"):
                row["reason"] = "成品下载中断，正在按原任务号重试。"
            elif row["status"] == "blocked":
                row["reason"] = {
                    "declined": "积分确认取消或超时，草稿已保留。",
                    "over_budget": "报价超过上限，草稿已保留。可在画布费用明细设置本次上限。",
                    "plan_mismatch": "即梦草稿参数与画布选择不一致，已在扣费前停止。",
                    "draft_changed": "即梦草稿或参考素材已变化，已在扣费前停止。",
                    "frame_ratio_mismatch": "首尾帧与所选画幅不一致，请换用同画幅素材。",
                }.get(job.get("blockedReason"), "已在提交前停止，未发起生成。")
            elif row["status"] == "failed":
                if "owner" not in job and not error.get("serviceCode") and not _known_failures:
                    error = old_failure(job)
                elif "owner" not in job:
                    error = _known_failures.get((job["project"], job["id"]), error)
                row["reason"] = ("20102 · 生成文本未通过内容审核。积分结算待核实。"
                                 if str(error.get("serviceCode")) == "20102" else "请核对即梦任务详情和积分明细。")
            elif row["status"] == "unknown":
                row["reason"] = "提交状态待核对，请先查询原任务。"
            items.append(row)
            if len(items) >= 100:
                break
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(items, key=lambda item: item.get("created") or 0, reverse=True)


def model_rows(profiles, specs):
    result = []
    for key, profile in profiles.items():
        kind = profile["capability"]
        config = profile["capabilityConfig"][kind]
        refs = config["references"]
        levels = config.get("resolutions") if kind == "video" else config.get("quality", {}).get("values")
        result.append({"id": key, "kind": kind, "name": specs[key].get("displayName") or key,
                       "resolutions": levels or [],
                       "menu": profile["displayName"], "maxImages": refs.get("maxImages", 0),
                       "maxVideos": refs.get("maxVideos", 0), "maxAudios": refs.get("maxAudios", 0)})
    return result


class Member:
    def __init__(self, session):
        self.session = session
        self.lock = threading.Lock()
        self.sync_models = None
        self.find_video = None
        self.ledger = None
        self.saved = None
        self.message = ""
        self.checked = 0
        self.desktop_seen = 0
        self.last_sync = 0

    def video(self, body):
        if self.session.switching or not self.find_video:
            return None
        account = binding()
        if not account.get("owner"):
            return None
        target = self.find_video(body)
        if not target:
            return None
        job = read_job(target["id"])
        if (job["id"] != target["id"] or job["model"] != target["model"]
                or job.get("owner", account["owner"]) != account["owner"]
                or job["kind"] != "video" or job["status"] != "completed"
                or job.get("count") != 1 or len(job.get("resources") or []) != 1):
            return None
        for field, key in (("canvasKey", "canvasId"), ("nodeKey", "nodeId")):
            if field in job and job[field] != dreamina.digest(body[key].encode()):
                return None
        if not video_fields(job)["verified"]:
            spec = video_spec(job, account["profile"])
            if spec:
                with record_lock:
                    current = read_job(job["id"])
                    if current.get("resources") != job["resources"] or current["status"] != "completed":
                        return None
                    record(current, videoSpec=spec)
                    self.saved = None
                    job = current
        sound = artifacts.sound_check(job)
        if self.session.switching or binding() != account:
            return None
        return {"model": job["model"], "name": job.get("display_name") or job["model"],
                **({"hasAudio": sound != "missing", "audioCheck": sound} if sound != "unknown" else {}),
                "quoted": job.get("quoted"), **video_fields(job)}

    def read(self, force=False, sync=False):
        with self.lock:
            if self.session.switching:
                return {"state": "pending"}
            if (not force and not sync and self.saved and time.monotonic() - self.checked < 18
                    and self.saved.get("accountSession") == self.session.canvas.account):
                return self.saved
            try:
                space = bind_current()
                if sync:
                    dreamina.models(refresh=True)
                profiles, specs = catalog.discover()
                if not profiles:
                    raise Problem("没有可同步的生成模型，请核对个人空间。")
                if sync:
                    if self.sync_models is None:
                        raise Problem("请先启动 BeefTV 模型桥接器，再同步模型。")
                    changed = self.sync_models(profiles, specs)
                    self.last_sync = int(time.time())
                    self.message = "已同步账号和模型。" + ("重新打开画布可刷新模型菜单。" if changed else "")
                rows = model_rows(profiles, specs)
                self.saved = dict(state="ready", name=space["name"], vip=space["vip"], credits=space["credits"],
                                  accountSession=self.session.canvas.account, perClick=self.session.ask_each,
                                  checkedAt=int(time.time()), models=rows, recent=recent(space["owner"]),
                                  images=sum(m["kind"] == "image" for m in rows),
                                  videos=sum(m["kind"] == "video" for m in rows), message=self.message)
                self.checked = time.monotonic()
                self.message = ""
                return self.saved
            except Problem as exc:
                self.saved = None
                state = "login" if exc.error.get("requires_login") else "error"
                if exc.error.get("code") == "account_changed":
                    state = "mismatch"
                return {"state": state, "message": self.message or exc.error["message"]}
            except Exception:
                self.saved = None
                return {"state": "error", "message": "账号或目录同步失败，请检查 BeefTV 的连接和即梦授权。"}

    def login(self):
        with self.lock:
            if self.session.switching:
                return {"state": "pending"}
            if not self.session.lock.acquire(blocking=False):
                return {"state": "error", "message": "任务正在提交，待完成后再切换账号。"}
            try:
                for path in (DATA / "tasks").glob("*.json"):
                    job = load(path)
                    if job.get("status") in ("queued", "in_progress", "unknown"):
                        return {"state": "error", "message": "还有待取回的任务，请核对原任务后再切换。"}
                self.session.switching = True
                self.saved = None
                self.message = ""
                threading.Thread(target=self.authorize, daemon=True).start()
                return {"state": "pending"}
            finally:
                self.session.lock.release()

    def authorize(self):
        # A new CLI profile preserves the previous login if authorization is cancelled.
        profile = "beeftv-" + secrets.token_hex(6)
        logged_in = False
        try:
            reply = call("auth", "login", profile=profile)
            if reply.get("status") == "authorization_required":
                device = reply["challenge"]["deviceCode"]
                call("auth", "wait", "--device-code", device, "--timeout", "5m", timeout=310, profile=profile)
            elif reply.get("status") not in ("logged_in", "reused"):
                raise Problem("即梦授权未完成。")
            space = personal_space(profile=profile)
            with self.session.lock:
                save(DATA / "member.json", {"profile": profile, "owner": space["owner"]})
                self.session.owner = space["owner"]
                self.session.canvas.reset()
                self.session.limit = self.session.reserved = 0
                self.session.ask_each = True
                self.session.last = ""
                dreamina._catalog_until = 0
                logged_in = True
        except Exception:
            self.message = "即梦登录未完成，原绑定已保留。请重新打开官方授权页面。"
        finally:
            with self.lock:
                self.session.switching = False
                self.saved = None
        if logged_in:
            result = self.read(sync=True)
            if result["state"] != "ready":
                self.message = "已登录，请检查本机连接并点击同步模型。"


def desktop_routes(app, member=None, ledger=None):
    port = 17891 if member else 17892
    routes = ROUTES if member else {"/member/ledger": "POST"}
    @app.middleware("http")
    async def member_access(request: Request, call_next):
        method = routes.get(request.url.path)
        if not request.url.path.startswith("/member/"):
            return await call_next(request)
        origin = request.headers.get("origin")
        if (not method or origin not in ORIGINS or request.headers.get("host") != f"127.0.0.1:{port}"
                or not request.client or request.client.host != "127.0.0.1"):
            return Response(status_code=403)
        headers = {"Access-Control-Allow-Origin": origin, "Vary": "Origin", "Cache-Control": "no-store"}
        if request.method == "OPTIONS":
            headers.update({"Access-Control-Allow-Methods": method, "Access-Control-Allow-Headers": "X-BeefTV-Member, Content-Type",
                            "Access-Control-Max-Age": "300", "Access-Control-Allow-Private-Network": "true"})
            return Response(status_code=204, headers=headers)
        if (request.method != method or request.headers.get("x-beeftv-member") != "1" or
                not desktop_client(request.client.port, port)):
            return JSONResponse({"state": "error", "message": "请从 BeefTV 桌面应用打开即梦账号。"}, 403, headers=headers)
        if member:
            member.desktop_seen = int(time.time())
        response = await call_next(request)
        response.headers.update(headers)
        return response

    @app.post("/member/ledger")
    def report(body: dict):
        service = member.ledger if member else ledger
        if not service or (member and member.session.switching):
            return JSONResponse({"state": "unavailable"}, 503)
        try:
            return service.report(body.get("canvasId"), body.get("force") is True)
        except Exception:
            return JSONResponse({"state": "unavailable"}, 503)


def install(app, session, retrieval=None):
    member = Member(session)
    desktop_routes(app, member=member)

    @app.get("/member/status")
    def status(refresh: bool = False):
        return member.read(force=refresh)

    @app.post("/member/video")
    def video(body: dict):
        try:
            return {"video": member.video(body)}
        except (Problem, OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"video": None}

    @app.post("/member/intent")
    def intent(body: dict):
        if session.switching:
            raise Problem("请先刷新即梦账号和预算。", 403, "account_changed")
        session.canvas.register(body)
        return {"ok": True}

    def original(body):
        if session.switching or body.get("accountSession") != session.canvas.account:
            raise Problem("请先在 BeefTV 刷新即梦账号。", 403, "account_changed")
        try:
            job = read_job(body["id"])
        except (KeyError, ValueError):
            raise Problem("请从最近任务中选择原任务。") from None
        return job

    @app.post("/member/recover")
    def recover(body: dict):
        job = original(body)
        if not retrieval or (job["status"] not in ACTIVE | {"completed"} and not job.get("partial")):
            raise Problem("此任务没有可取回的成品。")
        retrieval.request(job["id"])
        return {"ok": True}

    @app.post("/member/open")
    def open_result(body: dict):
        job = original(body)
        path = artifacts.folder(job)
        if not job.get("saved") or not path.is_dir():
            raise Problem("成品还未保存，请点取回原件。")
        os.startfile(str(path))
        return {"ok": True}

    @app.post("/member/login")
    def login():
        return member.login()

    @app.post("/member/sync")
    def sync():
        return member.read(sync=True)

    return member
