"""Check for GitHub releases. Extract verified updates beside the existing version."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
REPO = "1750468716qqcom-maker/beeftv-model-bridge"
BASE = "https://github.com/" + REPO + "/releases"
ASSET = "beeftv-model-bridge.zip"
LIMIT = 8 * 1024 * 1024


def version(value):
    if not re.fullmatch(r"v?\d{1,6}\.\d{1,6}\.\d{1,6}", value):
        raise ValueError("版本号格式无效")
    return tuple(int(part) for part in value.lstrip("v").split("."))


def release():
    request = Request("https://api.github.com/repos/" + REPO + "/releases/latest",
                      headers={"User-Agent": "BeefTV-Model-Bridge"})
    with urlopen(request, timeout=5) as response:
        meta = json.load(response)
    tag = meta["tag_name"]
    if version(tag) <= version((ROOT / "VERSION").read_text().strip()):
        return None
    asset = next(a for a in meta["assets"] if a["name"] == ASSET)
    if asset["size"] > LIMIT:
        raise ValueError("更新包过大")
    return tag, asset.get("digest")


def notify():
    if os.environ.get("BTV_SKIP_UPDATE_CHECK") == "1":
        return
    try:
        result = release()
    except Exception:
        print("暂时无法检查 GitHub 版本。")
        return
    if result:
        print("新版", result[0], "已发布。退出本机服务后双击 update.cmd 安装。")


def extract(data, tag, expected, parent):
    if not expected or "sha256:" + sha256(data).hexdigest() != expected:
        raise ValueError("下载校验失败")
    version(tag)
    destination = parent / ("beeftv-model-bridge-" + tag)
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=parent) as tmp, ZipFile(io.BytesIO(data)) as archive:
        root = Path(tmp)
        if sum(item.file_size for item in archive.infolist()) > LIMIT * 4:
            raise ValueError("解压内容超出预期")
        for item in archive.infolist():
            parts = PurePosixPath(item.filename).parts
            if (not parts or parts[0] != "beeftv-model-bridge" or ".." in parts
                    or ":" in item.filename or "\\" in item.filename):
                raise ValueError("压缩包路径无效")
            if item.is_dir():
                continue
            target = root.joinpath(*parts)
            if not target.resolve().is_relative_to(root.resolve()):
                raise ValueError("文件路径越界")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(archive.read(item))
        app = root / "beeftv-model-bridge"
        if (app / "VERSION").read_text().strip() != tag.lstrip("v") or not (app / "start.cmd").exists():
            raise ValueError("安装包版本不符")
        app.rename(destination)
    return destination


def update():
    result = release()
    if not result:
        print("当前已是最新发布版。")
        return
    tag, expected = result
    address = BASE + "/download/" + tag + "/" + ASSET
    with urlopen(address, timeout=35) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("更新包过大")
    destination = extract(data, tag, expected, ROOT.parent)
    print("校验完成。请在新目录双击 start.cmd，沿用当前 Windows 用户的设置。")
    print(destination)
    os.startfile(destination)


if __name__ == "__main__":
    try:
        update()
    except Exception as exc:
        print("无法自动更新", type(exc).__name__)
        print("可在 GitHub 下载新版并解压到新目录", BASE + "/latest")
        raise SystemExit(1)
