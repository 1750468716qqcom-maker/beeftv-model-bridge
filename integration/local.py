"""Per-user Windows configuration and loopback service lifecycle."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import socket
from threading import Thread
import time

import uvicorn
import win32crypt

from .beeftv import SetupError


def home():
    default = Path(os.environ["LOCALAPPDATA"]) / "BeefTVModelBridge"
    path = Path(os.environ.get("BTV_BRIDGE_HOME") or default).expanduser().resolve()
    if path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise SetupError("BTV_BRIDGE_HOME 需要放在程序目录以外的位置，以便更新时保留账户。")
    os.environ["BTV_BRIDGE_HOME"] = str(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def protected_read(path):
    if not path.exists():
        return {}
    try:
        raw = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
        return json.loads(raw)
    except Exception:
        raise SetupError("本机配置读取失败。请用最初安装时的 Windows 用户打开。") from None


def protected_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False).encode("utf-8")
    encoded = win32crypt.CryptProtectData(data, "BeefTV Model Bridge", None, None, None, 1)
    tmp = path.with_name(path.name + "." + secrets.token_hex(6) + ".tmp")
    try:
        with tmp.open("xb") as writer:
            writer.write(encoded)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def instance_lock(folder):
    import msvcrt
    with (folder / "bridge.lock").open("a+b") as marker:
        marker.seek(0)
        try:
            msvcrt.locking(marker.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SetupError("本机已有一个运行窗口，请回到原窗口操作。") from None
        try:
            yield
        finally:
            marker.seek(0)
            msvcrt.locking(marker.fileno(), msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def reserve(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            raise SetupError(f"端口 {port} 已被使用，请先退出旧版本的本地服务。") from None
        yield sock


@contextlib.contextmanager
def serving(server, sock):
    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started and thread.is_alive():
                break
            if not thread.is_alive():
                raise SetupError("本机服务启动失败。请检查防火墙和端口设置。")
            time.sleep(0.05)
        else:
            raise SetupError("本机服务启动超时。")
        yield thread
    finally:
        server.should_exit = True
        thread.join(timeout=130)


def api_server(app):
    return uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=17892,
                          proxy_headers=False, access_log=False, log_config=None, log_level="critical",
                          server_header=False, timeout_graceful_shutdown=120))
