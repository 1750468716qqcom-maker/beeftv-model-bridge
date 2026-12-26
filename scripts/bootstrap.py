"""Bootstrap a per-release environment using the installed Windows Python."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".venv"
PYTHON = ENV / "Scripts" / "python.exe"


def run(exe, *args):
    return subprocess.run([str(exe), "-B", "-X", "utf8", *args], cwd=ROOT).returncode


def start():
    if sys.platform != "win32" or sys.version_info < (3, 11):
        print("请安装 Windows 版 Python 3.13，最低支持 Python 3.11。")
        return 1
    if sys.argv[1:] == ["--update"]:
        return run(sys.executable, "scripts/update.py")
    if not PYTHON.is_file():
        print("正在准备独立运行环境…", flush=True)
        if run(sys.executable, "-m", "venv", str(ENV)):
            return 1
    marker = ENV / "installed-requirements"
    expected = sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    if not marker.is_file() or marker.read_text().strip() != expected:
        print("正在安装依赖，首次启动需要联网…", flush=True)
        if run(PYTHON, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
               "--no-input", "-q", "-r", "requirements.txt") or run(PYTHON, "-m", "pip", "check"):
            print("安装中断。请检查网络与 Python 版本后再打开 start.cmd。")
            return 1
        marker.write_text(expected, encoding="ascii")
    return run(PYTHON, "main.py", *sys.argv[1:])


if __name__ == "__main__":
    try:
        raise SystemExit(start())
    except KeyboardInterrupt:
        raise SystemExit(130)
    except OSError:
        print("无法启动，请把 ZIP 完整解压到可写的本地目录，再双击 start.cmd。")
        raise SystemExit(1)
