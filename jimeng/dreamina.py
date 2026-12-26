"""Translate canvas request formats into documented local CLI calls."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

LOCAL_APP_DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
DATA = Path(os.environ.get("BTV_BRIDGE_HOME") or LOCAL_APP_DATA / "BeefTVModelBridge").expanduser().resolve() / "jimeng"
DATA.mkdir(parents=True, exist_ok=True)
CLI = (os.environ.get("DREAMINA_CLI") or shutil.which("dreamina-canvas.exe")
       or str(Path(os.environ.get("ProgramData") or "C:/ProgramData")
              / "dreamina-canvas" / "bin" / "dreamina-canvas.exe"))
DEFAULTS = {"image": "seedream_5.5", "video": "seedance_2.5"}
MAX_REFERENCES = 70
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 64 * 1024 * 1024
MAX_AUDIO_BYTES = 32 * 1024 * 1024
MEDIA_NAMES = {"image": "图片", "video": "视频", "audio": "音频"}
MEDIA_LIMITS = {"image": MAX_IMAGE_BYTES, "video": MAX_VIDEO_BYTES, "audio": MAX_AUDIO_BYTES}


class Problem(Exception):
    def __init__(self, message, status=400, code="invalid_request", **context):
        super().__init__(message)
        self.status = status
        self.error = {"message": message, "code": code, **context}


def uid():
    return str(uuid.uuid4())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def local_prices():
    """Optional display estimates only. Confirmation always uses a new CLI quote."""
    try:
        saved = json.loads((DATA / "prices.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict) or not isinstance(saved.get("items"), dict):
        return {}
    return {key: item for key, item in saved["items"].items() if isinstance(item, dict)}


def binding():
    path = DATA / "member.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    legacy = DATA / "canvas.json"
    owner = json.loads(legacy.read_text(encoding="utf-8"))["owner"] if legacy.exists() else None
    return {"profile": "default", "owner": owner}


def project_file(owner):
    legacy = DATA / "canvas.json"
    if legacy.exists() and json.loads(legacy.read_text(encoding="utf-8"))["owner"] == owner:
        return legacy
    return DATA / ("canvas-" + owner + ".json")


def call(*args, timeout=55, profile=None):
    if not Path(CLI).is_file():
        raise Problem("找不到即梦画布 CLI，请检查本机安装。", 503, "cli_missing")
    profile = profile or binding()["profile"]
    command = [CLI, *map(str, args), "--profile", profile, "--non-interactive", "--format", "json"]
    # Windows counts UTF-16 code units including argument quoting and the terminator.
    if len(subprocess.list2cmdline(command).encode("utf-16-le")) >= 32767 * 2:
        raise Problem("本次参数超过 Windows 命令长度，请缩短提示词或减少参考图。")
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        # The CLI prints successful envelopes on stdout and errors on stderr.
        # Never retry a submission just because one of the two streams is empty.
        reply = json.loads(result.stdout.strip() or result.stderr.strip())
        if not isinstance(reply, dict):
            raise ValueError("unexpected response")
    except subprocess.TimeoutExpired:
        raise Problem("即梦响应中断，请按原任务编号查询。", 502, "cli_interrupted") from None
    except OSError as exc:
        system_code = getattr(exc, "winerror", None) or exc.errno
        raise Problem(f"即梦组件启动失败（系统错误 {system_code}）。",
                      502, "cli_start_failed") from None
    except ValueError:
        raise Problem(f"即梦响应格式异常（退出码 {result.returncode}），请先核对原任务。",
                      502, "cli_invalid_response") from None
    if result.returncode or not reply.get("ok"):
        error = reply.get("error") or {}
        code = error.get("code", result.returncode)
        messages = {
            2: "即梦参数校验失败，请检查所选模型的尺寸、参考图和时长。",
            10: "即梦要求重新确认积分上限，请在面板查看报价。",
            11: "请先在本机重新登录即梦画布 CLI。",
            13: "即梦拒绝了该请求，请检查模型权限和素材。",
            20: "即梦仍在处理，请查询原任务。",
        }
        message = messages.get(result.returncode, "即梦未能完成此操作，请查看即梦画布。")
        raise Problem(f"{message}（即梦代码 {code}）", 402 if result.returncode == 10 else 400,
                      f"jimeng_{code}", requires_login=result.returncode == 11,
                      request_id=reply.get("meta", {}).get("requestId"))
    return reply["data"]


def personal_space(profile=None):
    current = binding()
    data = call("space", "current", profile=profile or current["profile"])
    if data.get("kind") != "personal" or not data.get("userId"):
        raise Problem("请先在即梦画布 CLI 中选中个人空间。", 409, "personal_space_required")
    owner = digest(str(data["userId"]).encode())
    if profile is None and current.get("owner") and owner != current["owner"]:
        raise Problem("当前即梦账号与绑定账号不同，请在 BeefTV 的即梦账号页切换。", 409, "account_changed")
    value = str((data.get("credits") or {}).get("available", "")).strip()
    return {
        "owner": owner,
        "name": str(data.get("displayName") or "个人空间")[:100],
        "vip": bool(data.get("isVip")),
        "credits": int(value) if value.isdecimal() and len(value) <= 15 else None,
    }


_catalog = {}
_catalog_until = 0


def supported_mode(mode, kind):
    """Ignore future CLI modes whose required inputs the bridge cannot provide."""
    allowed = ("t2i", "i2i") if kind == "image" else ("t2v", "first_last_frame", "m2v")
    if mode.get("name") not in allowed:
        return False
    flags = {f["flag"]: f for f in mode.get("flags", [])}
    if "--prompt" not in flags or not mode.get("references"):
        return False
    for name in ("--ratio", "--resolution"):
        options = flags.get(name, {})
        if not options.get("values") or options.get("defaultValue") not in options["values"]:
            return False
    if kind == "image":
        return bool(flags.get("--count", {}).get("max"))
    duration = flags.get("--duration", {})
    return "min" in duration and "max" in duration and duration.get("step", 1) > 0


def models(refresh=False):
    global _catalog, _catalog_until
    if refresh or time.monotonic() >= _catalog_until:
        catalog = {}
        for kind in ("image", "video"):
            for item in call("model", "ls", "--type", kind)["items"]:
                if item.get("type") != kind or not item.get("model"):
                    continue
                supported = [mode for mode in item.get("modes", []) if supported_mode(mode, kind)]
                # Recreate-only models use a separate CLI operation.
                if any(mode["name"] in ("t2i", "t2v", "first_last_frame", "m2v") for mode in supported):
                    catalog[item["model"]] = {**item, "modes": supported}
        _catalog = catalog
        _catalog_until = time.monotonic() + 600
    return _catalog


def media_extension(data, kind):
    """Select a fixed local suffix from the media signature, never a user filename."""
    if kind == "image":
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "png"
        if data.startswith(b"\xff\xd8\xff"):
            return "jpg"
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return "webp"
        raise Problem("支持 PNG、JPEG 或 WebP 参考图。")
    if data[4:8] == b"ftyp" and len(data) >= 12:
        brand = data[8:12]
        if kind == "audio" and brand in (b"M4A ", b"M4B ", b"isom", b"mp42", b"mp41"):
            return "m4a"
        if kind == "video":
            if brand == b"qt  ":
                return "mov"
            if brand.startswith((b"iso", b"mp4", b"avc", b"M4V", b"dash", b"MSNV")):
                return "mp4"
    if data.startswith(b"\x1aE\xdf\xa3"):
        if b"webm" in data[:256]:
            return "webm"
        if kind == "video" and b"matroska" in data[:256]:
            return "mkv"
    if kind == "video":
        if data.startswith(b"RIFF") and data[8:12] == b"AVI ":
            return "avi"
        raise Problem("请使用 MP4、MOV、WebM、MKV 或 AVI 参考视频。")
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "wav"
    if data.startswith(b"fLaC"):
        return "flac"
    if data.startswith(b"OggS"):
        return "ogg"
    if data.startswith(b"ID3") or (len(data) > 3 and data[0] == 255 and data[1] & 0xE6 == 0xE2):
        return "mp3"
    if len(data) > 6 and data[0] == 255 and data[1] & 0xF6 == 0xF0:
        return "aac"
    raise Problem("请使用 WAV、MP3、AAC、M4A、FLAC、Ogg 或 WebM 参考音频。")


@dataclass
class Reference:
    data: bytes | str
    role: str = ""
    kind: str = "image"
    order: int | None = None
    duration_ms: int | float | None = None

    def __post_init__(self):
        if self.kind not in MEDIA_NAMES:
            raise Problem("参考素材类型应为图片、视频或音频。")
        name = MEDIA_NAMES[self.kind]
        if self.role in ("reference", self.kind + "_reference") or (self.kind == "image" and self.role == "edit_source"):
            self.role = "reference_" + self.kind
        if self.role not in ("", "reference_" + self.kind):
            if self.kind != "image" or self.role not in ("first_frame", "last_frame"):
                raise Problem(f"请核对参考{name}的角色设置。")
        if self.order is not None and (type(self.order) is not int or self.order < 0):
            raise Problem("素材顺序 order 应为非负整数。")
        if self.duration_ms is not None and (type(self.duration_ms) not in (int, float)
                                             or not 0 <= self.duration_ms < math.inf):
            raise Problem("素材时长 durationMs 应为非负毫秒数。")
        limit = MEDIA_LIMITS[self.kind]
        too_large = f"单份参考{name}上限为 {limit // 1024 // 1024} MiB。"
        if isinstance(self.data, str):
            if self.data.startswith("data:"):
                head, _, payload = self.data.partition(",")
                mime = head[5:].split(";", 1)[0].lower()
                if not head.lower().endswith(";base64") or not (
                    mime.startswith(self.kind + "/") or mime == "application/octet-stream"
                ):
                    raise Problem(f"请传入参考{name}的 Base64 Data URL。")
                if len(payload) > 4 * ((limit + 2) // 3):
                    raise Problem(too_large, 413)
                try:
                    self.data = base64.b64decode(payload, validate=True)
                except (ValueError, binascii.Error):
                    raise Problem(f"参考{name} Base64 无效。") from None
            elif self.kind == "image":
                # The official CLI handles legacy image URLs remotely. Never fetch a URL here.
                try:
                    url = urlsplit(self.data)
                except ValueError:
                    raise Problem("参考图网址无效。") from None
                if (url.scheme not in ("http", "https") or not url.hostname or url.username
                        or url.password or len(self.data) > 8192 or "\0" in self.data):
                    raise Problem("请传入图片文件、图片 Data URL 或即梦可访问的图片网址。")
                return
        if not isinstance(self.data, bytes):
            raise Problem(f"参考{name}需要本机文件或内联 Base64 Data URL。")
        if len(self.data) > limit:
            raise Problem(too_large, 413)
        self.ext = media_extension(self.data, self.kind)

    def upload(self, project, resource):
        args = ["resource", "upload", "--project-id", project, "--type", self.kind,
                "--resource-id", resource]
        if isinstance(self.data, str):
            data = call(*args, "--source-url", self.data)
        else:
            with tempfile.TemporaryDirectory(dir=DATA) as folder:
                path = Path(folder) / f"reference.{self.ext}"
                path.write_bytes(self.data)
                data = call(*args, "--file", path, timeout=180)
        if (str(data.get("mediaType", "")).lower() != self.kind or
                data.get("sourceProjectId", project) != project or not data.get("resourceId")):
            raise Problem("参考素材归属或类型校验失败。", 409)
        return data["resourceId"]


def choose_mode(kind, refs):
    if kind == "image":
        if any(ref.kind != "image" for ref in refs):
            raise Problem("生图只支持参考图片。")
        return "i2i" if refs else "t2i"
    if not refs:
        return "t2v"
    roles = [item.role for item in refs]
    if len(refs) > 2 or "reference_image" in roles or any(ref.kind != "image" for ref in refs):
        if "first_frame" in roles or "last_frame" in roles:
            raise Problem("首尾帧模式和全能参考模式请分开使用。")
        return "m2v"
    if roles[0] == "last_frame" or (len(roles) == 2 and roles[1] == "first_frame"):
        raise Problem("首尾帧应按首帧、尾帧的顺序传入。")
    return "first_last_frame"


def validate_references(rule, refs):
    if not rule["min"] <= len(refs) <= rule["max"]:
        raise Problem(f"此模式需要 {rule['min']} 至 {rule['max']} 份参考素材。")
    limits = {entry["mediaType"]: entry for entry in rule.get("types", [])}
    supplied = {ref.kind for ref in refs}
    for kind, name in MEDIA_NAMES.items():
        count = sum(ref.kind == kind for ref in refs)
        limit = limits.get(kind, {})
        minimum, maximum = limit.get("min", 0), limit.get("max", 0)
        if count > maximum:
            if not maximum:
                raise Problem(f"该模式不支持参考{name}。")
            raise Problem(f"该模式最多接收 {maximum} 份参考{name}。")
        if count < minimum:
            raise Problem(f"该模式至少需要 {minimum} 份参考{name}。")
    required = rule.get("requireAnyOfTypes")
    if required and supplied.isdisjoint(required):
        options = "或".join(MEDIA_NAMES.get(k, k) for k in required)
        raise Problem(f"该模式至少需要一份{options}参考。")


def integer(value, label):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value):
        value = int(value)
    if type(value) is not int or value <= 0:
        raise Problem(f"{label}需要正整数。")
    return value


def default_resolution(kind, flag):
    preferred = "2k" if kind == "image" else "720p"
    return next((v for v in flag["values"] if v.lower() == preferred), flag["defaultValue"])


def dimensions(kind, body, metadata, spec, flags):
    ratio = body.get("aspect_ratio") or body.get("ratio") or metadata.get("ratio")
    resolution = body.get("resolution") or metadata.get("resolution")
    size = str(body.get("size") or "").strip().lower()
    pixels = re.fullmatch(r"([1-9]\d{1,4})[x×]([1-9]\d{1,4})", size)
    if pixels:
        w, h = map(int, pixels.groups())
        common = math.gcd(w, h)
        target = f"{w // common}:{h // common}"
        if ratio and ratio != target:
            raise Problem("size 和画面比例不一致。")
        ratio = target
        if kind == "image":
            custom = spec.get("imageSize", {}).get("custom")
            if not custom or resolution:
                raise Problem("该参数组合请改用 aspect_ratio 和 resolution，省略像素尺寸。")
            if (min(w, h) < custom["min_length"] or max(w, h) > custom["max_length"]
                    or w % custom["length_multiple"] or h % custom["length_multiple"]
                    or max(w, h) / min(w, h) > custom["max_aspect_ratio"]
                    or not custom["min_pixel_num"] <= w * h <= custom["max_pixel_num"]):
                raise Problem(f"{size} 超出当前模型的尺寸范围。")
            return ["--width", w, "--height", h]
        resolution = resolution or ("4k" if min(w, h) == 2160 else f"{min(w, h)}p")
    elif ":" in size:
        ratio = ratio or size
    elif size not in ("", "auto"):
        resolution = resolution or size

    ratio = ratio or flags["--ratio"]["defaultValue"]
    if ratio not in flags["--ratio"]["values"]:
        raise Problem("可选比例为 " + "、".join(flags["--ratio"]["values"]))
    values = flags["--resolution"]["values"]
    resolution = str(resolution or default_resolution(kind, flags["--resolution"]))
    actual = next((v for v in values if v.lower() == resolution.lower()), None)
    if not actual:
        raise Problem("可选分辨率为 " + "、".join(values))
    return ["--ratio", ratio, "--resolution", actual]


def prepare(kind, body, refs):
    if len(refs) > MAX_REFERENCES:
        raise Problem(f"本机即梦渠道每次最多接收 {MAX_REFERENCES} 份参考素材。")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or "\0" in prompt:
        raise Problem("请填写提示词 prompt。")
    metadata = body.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise Problem("metadata 应为 JSON 对象。")
    if any(body.get(k) or metadata.get(k) for k in (
            "mask", "negative_prompt", "audio_url", "video_url", "videos", "audios", "reference_videos", "reference_audios",
            "generate_audio", "stream", "style", "edit_operation")):
        raise Problem("此接口仅支持提示词、参考素材、尺寸、张数和视频时长，请移除其他创作参数。")
    if body.get("seed") is not None or body.get("quality") not in (None, "", "auto", "standard"):
        raise Problem("即梦所选接口不接收 seed 或自定义 quality。")
    if kind == "image" and body.get("response_format", "b64_json") not in ("url", "b64_json"):
        raise Problem("response_format 应为 url 或 b64_json。")
    model = body.get("model", DEFAULTS[kind])
    item = models().get(model) if isinstance(model, str) else None
    if not item or item["type"] != kind:
        raise Problem("请从 /v1/models 选择匹配的即梦模型。")
    mode = choose_mode(kind, refs)
    if mode == "t2v" and not any(s["name"] == "t2v" for s in item["modes"]):
        raise Problem("这个视频模型需要首帧或参考图。")
    variants = [s for s in item["modes"] if s["name"] == mode]
    if not variants:
        raise Problem("该模型不支持全能参考，请切换模型或使用首帧。" if mode == "m2v" else "模型不支持该生成方式。")
    spec = next((s for s in variants if s["references"]["min"] <= len(refs) <= s["references"]["max"]), variants[0])
    validate_references(spec["references"], refs)
    flags = {f["flag"]: f for f in spec["flags"]}
    prompt_limit = flags["--prompt"].get("maxLength", 10000)
    if len(prompt) > prompt_limit:
        raise Problem(f"所选模型的提示词最多 {prompt_limit} 个字符，当前有 {len(prompt)} 个。")
    count = integer(body.get("n", body.get("count", 1)), "输出数量")
    limits = flags.get("--count", {})
    max_count = 1 if kind == "video" else limits.get("max", 1)
    if count < limits.get("min", 1):
        raise Problem(f"该模型每次至少输出 {limits['min']} 张，请在画布调整张数后重试。")
    if count > max_count:
        raise Problem(f"该模型每次最多输出 {max_count} 份。")
    args = ["--model", model, "--mode", mode, "--prompt", prompt.replace("{{", r"\{{"),
            "--count", count, *dimensions(kind, body, metadata, spec, flags)]
    background = body.get("background")
    if background and background != "auto":
        if background not in flags.get("--background", {}).get("values", []):
            raise Problem("所选模型不支持此背景设置。")
        args += ["--background", background]
    if kind == "video":
        seconds = integer(body.get("seconds", body.get("duration", 5)), "视频时长")
        rule = flags["--duration"]
        if not rule["min"] <= seconds <= rule["max"]:
            raise Problem(f"视频时长需在 {rule['min']} 至 {rule['max']} 秒内。")
        if (seconds - rule["min"]) % rule.get("step", 1):
            raise Problem(f"此模型从 {rule['min']} 秒起，每次递增 {rule['step']} 秒。")
        args += ["--duration", seconds]
    return model, mode, count, args
