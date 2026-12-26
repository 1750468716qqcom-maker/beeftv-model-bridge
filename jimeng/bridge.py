"""Start the loopback service or reopen its settings for the local Windows user."""
import ctypes
import hmac
import http.client
import json
import os
import secrets
import subprocess
import sys
import socket
import time
from pathlib import Path

import uvicorn
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

import api
import member
from api import BASE, PORT, app, file_lock, session
from dreamina import DATA, Problem, binding, digest, personal_space, project_file
from jobs import load

TICKET = DATA / "open-panel"
accounts = member.install(app, session, api.retrieval)
server = uvicorn.Server(uvicorn.Config(
    app, host="127.0.0.1", port=PORT, proxy_headers=False, access_log=False,
    log_config=None, server_header=False, timeout_graceful_shutdown=125,
))


def require_local(request: Request):
    if request.headers.get("origin", BASE) != BASE:
        raise Problem("请从本机启动器打开面板。", 403)


def require_admin(request: Request):
    require_local(request)
    token = request.headers.get("authorization", "").encode()
    if not hmac.compare_digest(token, ("Bearer " + api.PANEL_KEY).encode()):
        raise Problem("请从本机启动器重新打开即梦设置面板。", 401)


@app.get("/")
def panel_page():
    return FileResponse(Path(__file__).with_name("panel.html"), headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                   "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
    })


@app.post("/panel/session", dependencies=[Depends(require_local)])
def exchange(request: Request):
    ticket = request.headers.get("authorization", "").removeprefix("Bearer ")
    with file_lock:
        if (TICKET.is_file() and 0 <= time.time() - TICKET.stat().st_mtime < 90
                and hmac.compare_digest(digest(ticket.encode()), TICKET.read_text("ascii"))):
            TICKET.unlink()
            return {"token": api.PANEL_KEY}
    raise Problem("打开链接已失效，请重新打开即梦设置面板。", 401)


panel = APIRouter(prefix="/panel", dependencies=[Depends(require_admin)])


@panel.get("/key")
def local_key():
    return {"key": api.API_KEY}


@panel.get("/account")
def account():
    space = personal_space()
    return {"vip": space["vip"], "credits": space["credits"]}


@panel.get("/status")
def current():
    owner = binding().get("owner")
    project = project_file(owner) if owner else DATA / "canvas.json"
    return {"limit": session.limit, "reserved": session.reserved, "last": session.last,
            "askEach": session.ask_each, "desktopSeen": accounts.desktop_seen, "lastSync": accounts.last_sync,
            "canvas": load(project).get("url") if project.exists() else None}


@panel.post("/budget")
def budget(body: dict):
    if body.get("askEach") is True:
        session.ask_for_each_task()
    else:
        session.set_limit(body.get("limit"))
    return current()


@panel.post("/stop")
def stop():
    session.set_limit(0)
    server.should_exit = True
    return {"ok": True}


app.include_router(panel)


def running():
    with socket.socket() as probe:
        probe.settimeout(0.3)
        if probe.connect_ex(("127.0.0.1", PORT)) != 0:
            return False
    con = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
    try:
        con.request("GET", "/health")
        reply = con.getresponse()
        if reply.status != 200 or json.loads(reply.read(512)).get("service") != "jimeng-local":
            raise RuntimeError("本机端口已被其他程序使用。")
        return True
    except ConnectionRefusedError:
        return False
    finally:
        con.close()


def ensure_service():
    if not running():
        subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--serve"],
                         creationflags=subprocess.CREATE_NO_WINDOW, cwd=Path(__file__).parent,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(25):
            time.sleep(0.25)
            if running():
                break
        else:
            raise RuntimeError("服务未能启动，请检查端口 17891。")


def open_panel():
    ensure_service()
    ticket = secrets.token_urlsafe(32)
    TICKET.write_text(digest(ticket.encode()), encoding="ascii")
    os.startfile(f"{BASE}/#{ticket}")


if __name__ == "__main__":
    if "--serve" in sys.argv:
        server.run()
    else:
        try:
            open_panel()
        except Exception as exc:
            ctypes.windll.user32.MessageBoxW(0, str(exc), "即梦本机 API", 0x10)
