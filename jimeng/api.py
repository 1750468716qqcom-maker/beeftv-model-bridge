"""Local, keyed canvas API. All Dreamina traffic is handled by the CLI."""
import base64
import hmac
import json
import math
import re
import secrets
import threading
import time
from uuid import UUID

import win32crypt
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.middleware.trustedhost import TrustedHostMiddleware

import artifacts
from retrieval import Retrieval, delivered, observe
from catalog import discover
from dreamina import (DATA, DEFAULTS, MAX_REFERENCES, MEDIA_LIMITS, Problem, Reference,
                      choose_mode, default_resolution, models)
from jobs import Session, read_job

PORT = 17891
BASE = f"http://127.0.0.1:{PORT}"
MAX_BODY = 192 * 1024 * 1024
session = Session()
retrieval = Retrieval()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=retrieval.lifespan)
app.add_middleware(CORSMiddleware, allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
                   allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
file_lock = threading.Lock()


def get_key():
    (DATA / "tasks").mkdir(parents=True, exist_ok=True)
    path = DATA / "local-key.bin"
    if not path.exists():
        secret = ("sk-jm-" + secrets.token_urlsafe(32)).encode()
        protected = win32crypt.CryptProtectData(secret, "Jimeng local API", None, None, None, 1)
        with path.open("xb") as f:
            f.write(protected)
    return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1].decode()


API_KEY = get_key()
PANEL_KEY = secrets.token_urlsafe(32)


def authorize(request: Request):
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(),
                               f"Bearer {API_KEY}".encode()):
        raise Problem("请使用本机面板中的 API Key。", 401, "invalid_api_key")


v1 = APIRouter(prefix="/v1", dependencies=[Depends(authorize)])
beef = APIRouter(prefix="/beeftv/v1", dependencies=[Depends(authorize)])


@app.exception_handler(Problem)
async def problem_response(request, exc):
    if request.url.path.startswith("/beeftv/") and exc.error.get("code") in (
            "account_changed", "insufficient_credits", "over_budget", "budget_disabled", "plan_mismatch",
            "draft_changed", "selection_mismatch", "frame_ratio_mismatch", "frame_size_unknown",
            "audio_required", "audio_pending"):
        return JSONResponse({"error": {"code": exc.error["code"], "message": exc.error["message"]}}, status_code=403)
    return JSONResponse({"error": exc.error}, status_code=exc.status)


@app.exception_handler(Exception)
async def unexpected(request, exc):
    return JSONResponse({"error": {"message": "本机服务异常，请先在面板核对原任务。",
                                   "code": "bridge_error"}}, status_code=500)


@app.get("/health")
def health():
    return {"service": "jimeng-local", "ok": True}


def model_info(model, profile):
    image = model["type"] == "image"
    names = {m["name"] for m in model["modes"]}
    modes = [label for mode, label in (
        ("t2i", "text-to-image"), ("i2i", "image-to-image"), ("t2v", "text-to-video"),
        ("first_last_frame", "image-to-video"), ("m2v", "reference-to-video"),
    ) if mode in names]
    config = profile["capabilityConfig"][model["type"]]
    return {"id": model["model"], "object": "model", "owned_by": "jimeng", "created": 0,
            "type": model["type"], "name": model.get("displayName") or model["model"],
            "price_label": profile["displayName"],
            "capabilities": {"protocol": "openai-images-edit" if image else "openai-videos",
                             "supported_modes": modes,
                             "max_input_images": config["references"]["maxImages"],
                             "max_input_videos": config["references"].get("maxVideos", 0),
                             "max_input_audios": config["references"].get("maxAudios", 0),
                             "image_edits": "i2i" in names, "first_frame": "first_last_frame" in names,
                             "reference_images": "i2i" in names or "m2v" in names}}


@v1.get("/models")
def list_models():
    profiles, specs = discover()
    return {"object": "list", "data": [model_info(specs[k], p) for k, p in profiles.items()]}


@beef.get("/models")
def beef_models():
    profiles, specs = discover()
    items = []
    for key, profile in profiles.items():
        item = model_info(specs[key], profile)
        image = item["type"] == "image"
        config = profile["capabilityConfig"][item["type"]]
        if image:
            options = {"aspect_ratio": config["size"]["values"], "resolution": config["quality"]["values"]}
            defaults = {"aspect_ratio": config["size"]["default"], "resolution": config["quality"]["default"]}
        else:
            rule = config["duration"]
            options = {"aspect_ratio": config["ratios"], "resolution": config["resolutions"],
                       "duration_seconds": range(rule["min"], rule["max"] + 1, rule["step"])}
            defaults = {"aspect_ratio": config["defaultRatio"], "resolution": config["defaultResolution"],
                        "duration_seconds": str(rule["default"])}
        refs = config["references"]
        item.update(model_type=item["type"], display_name=profile["displayName"],
                    supported_endpoint_types=[profile["protocol"]],
                    input_modalities=profile["inputModalities"], supports_images=bool(refs["maxImages"]),
                    min_images=refs.get("minImages", 0), max_images=refs["maxImages"],
                    max_videos=refs.get("maxVideos", 0), max_audios=refs.get("maxAudios", 0),
                    default_parameters=defaults,
                    options={name: [{"label": str(v), "value": str(v)} for v in values]
                             for name, values in options.items()})
        items.append(item)
    return {"object": "list", "data": items}


# Older BeefTV tasks stored ratios as pixel presets. Rounded dimensions such
# as 1824x1024 cannot be converted back by simply reducing the fraction.
BEEF_PIXEL_RATIOS = {
    "1024x1024": "1:1",
    "1536x1024": "3:2", "1024x1536": "2:3",
    "1360x1024": "4:3", "1024x1360": "3:4",
    "1280x1024": "5:4", "1024x1280": "4:5",
    "1824x1024": "16:9", "1024x1824": "9:16",
    "2352x1008": "21:9", "1008x2352": "9:21",
    "1536x768": "2:1", "768x1536": "1:2",
    "1776x592": "3:1", "592x1776": "1:3",
    "2048x512": "4:1", "512x2048": "1:4",
    "3072x384": "8:1", "384x3072": "1:8",
}


def ratio_parts(value):
    match = re.fullmatch(r"([1-9]\d{0,4})\s*[:：x×]\s*([1-9]\d{0,4})", str(value).lower().strip())
    if not match:
        raise Problem("请用宽高比设置画幅，例如 16:9。")
    return tuple(map(int, match.groups()))


def canonical_ratio(value, allowed):
    """Keep declared ratio names, including 21:9 (which reduces to 7:3)."""
    width, height = ratio_parts(value)
    if any(c in str(value).lower() for c in ("x", "×")):
        preset = BEEF_PIXEL_RATIOS.get(f"{width}x{height}")
        if preset in allowed:
            return preset
    for candidate in allowed:
        x, y = map(int, candidate.split(":"))
        if width * y == height * x:
            return candidate
    factor = math.gcd(width, height)
    return f"{width // factor}:{height // factor}"


def custom_image_pixels(ratio, resolution, constraints):
    """BeefTV's custom ratio picker supplies a ratio and tier, not raw pixels."""
    bounds = constraints["custom"]
    band = next((s for s in constraints.get("resolution_pixel_ranges", [])
                 if s["resolution"].lower() == resolution.lower()), None)
    if not band:
        raise Problem("自定义画幅需要选择该图片模型支持的分辨率。")
    width, height = ratio_parts(ratio)
    long, short = max(width, height), min(width, height)
    limit = bounds["max_aspect_ratio"]
    if long > short * limit:
        raise Problem(f"此模型自定义画幅的长短边比例上限为 {limit:g}:1。")
    step = bounds["length_multiple"]
    min_area = max(bounds["min_pixel_num"], band["min_pixel_num"])
    max_area = min(bounds["max_pixel_num"], band["max_pixel_num"])
    edge = bounds["max_length"]
    # First take the largest exact scale in the chosen price tier.
    scale = min(edge // long, math.isqrt(max_area // (long * short)))
    scale -= scale % step
    a, b = long * scale, short * scale
    if b < bounds["min_length"] or a * b < min_area:
        # An arbitrary ratio may not fit a whole step. Round only to the
        # nearest permissible pixel step and never cross a price tier.
        b = min(math.isqrt(max_area * short // long), edge * short // long)
        b -= b % step
        while b >= bounds["min_length"] and b * edge >= min_area:
            a = round(b * long / (short * step)) * step
            if a <= edge and a <= b * limit and min_area <= a * b <= max_area:
                break
            b -= step
        else:
            raise Problem(f"自定义比例 {ratio} 无法满足 {resolution} 的像素范围，请调整比例或分辨率。")
    return f"{a}x{b}" if width >= height else f"{b}x{a}"


def beef_image_size(body, spec, flags, quality):
    metadata = body.get("metadata") or {}
    size = str(body.get("size") or "").strip().lower().replace("×", "x")
    pixels = re.fullmatch(r"([1-9]\d{1,4})\s*x\s*([1-9]\d{1,4})", size)
    resolution = body.get("resolution") or metadata.get("resolution")
    constraints = spec.get("imageSize", {})
    custom = constraints.get("custom")
    allowed = flags["--ratio"]["values"]
    specified = body.get("aspect_ratio") or body.get("ratio") or metadata.get("ratio")
    ratio = canonical_ratio(specified, allowed) if specified else None
    if pixels:
        width, height = map(int, pixels.groups())
        size = f"{width}x{height}"
        body["size"] = size
        # A real custom-size request must keep its exact pixel dimensions.
        if custom and (size not in BEEF_PIXEL_RATIOS or not (quality or resolution)):
            return
        preset = canonical_ratio(size, allowed)
        if preset not in allowed:
            raise Problem("该图片模型不支持此像素画幅，请从以下比例中选择：" + "、".join(allowed))
        if ratio and ratio != preset:
            raise Problem("size 和画面比例不一致。")
        ratio = preset
        body.pop("size")
    elif ":" in size or "：" in size:
        preset = canonical_ratio(size, allowed)
        if ratio and ratio != preset:
            raise Problem("size 和画面比例不一致。")
        ratio = preset
        body.pop("size")
    if quality and not resolution:
        levels = flags["--resolution"]["values"]
        tiers = {"low": levels[0], "medium": "2K", "high": "4K" if "4K" in levels else levels[-1]}
        body["resolution"] = tiers.get(quality, quality.upper())
    if ratio and ratio not in allowed and custom:
        level = body.get("resolution") or default_resolution("image", flags["--resolution"])
        body["size"] = custom_image_pixels(ratio, level, constraints)
        width, height = ratio_parts(body["size"])
        a, b = ratio_parts(ratio)
        if width * b != height * a:
            raise Problem("该画幅无法在所选画质下精确表示，请调整比例或使用指定像素。", 400, "selection_mismatch")
        body["_custom_selection"] = (level, ratio)
        for key in ("aspect_ratio", "ratio", "resolution"):
            body.pop(key, None)
            metadata.pop(key, None)
    elif ratio:
        body["aspect_ratio"] = ratio


def beef_video_roles(refs, modes, operation):
    if operation == "text_to_video" and refs:
        raise Problem("文生视频模式收到参考素材，请核对节点的参考模式。", 400, "selection_mismatch")
    if not refs:
        if operation in ("reference_to_video", "audio_to_video", "video_to_video", "image_to_video"):
            raise Problem("未收到参考素材，请核对视频节点连线和参考模式。")
        return
    roles = [r.role for r in refs]
    has_multi = any(m["name"] == "m2v" for m in modes)
    mixed = any(r.kind != "image" for r in refs)
    if operation == "audio_to_video" and not any(r.kind == "audio" for r in refs):
        raise Problem("音频生视频需要参考音频。")
    if operation == "video_to_video" and not any(r.kind == "video" for r in refs):
        raise Problem("视频参考模式需要参考视频。")
    if mixed or operation == "reference_to_video":
        if not has_multi:
            raise Problem("该视频模型仅支持首帧或首尾帧输入，请切换参考模式。")
        if any(role in ("first_frame", "last_frame") for role in roles):
            raise Problem("全能参考不能混用显式首尾帧，请核对参考模式。")
        for ref in refs:
            ref.role = "reference_" + ref.kind
        return
    if roles == ["last_frame", "first_frame"]:
        refs.reverse()
        return
    if any(role in ("first_frame", "last_frame") for role in roles):
        return
    # Older BeefTV requests filled empty roles with reference_image.
    has_frames = any(m["name"] == "first_last_frame" and
                     m["references"]["min"] <= len(refs) <= m["references"]["max"]
                     for m in modes)
    if has_frames and (not has_multi or operation == "image_to_video"):
        for ref, role in zip(refs, ("first_frame", "last_frame")):
            ref.role = role
    elif has_multi and not has_frames:
        for ref in refs:
            ref.role = "reference_image"


def beef_video_input(body, item, refs, resolution):
    modes = item["modes"]
    beef_video_roles(refs, modes, body.get("operation"))
    mode = choose_mode("video", refs or [])
    expected_mode = {"text_to_video":"t2v", "image_to_video":"first_last_frame",
                     "reference_to_video":"m2v", "video_to_video":"m2v", "audio_to_video":"m2v"}
    operation = body.get("operation")
    if operation and expected_mode.get(operation) != mode:
        raise Problem("画布指定的参考模式与收到的素材不一致，请核对首尾帧或全能参考。", 400, "selection_mismatch")
    selected = next((m for m in modes if m["name"] == mode and
                     m["references"]["min"] <= len(refs or []) <= m["references"]["max"]), None)
    if selected is None:
        raise Problem("请核对当前视频模型的参考模式和素材数量。")
    flags = {f["flag"]: f for f in selected["flags"]}
    allowed = flags["--ratio"]["values"]
    metadata = body.get("metadata") or {}
    body["duration"] = next((body[k] for k in ("seconds", "duration", "duration_seconds")
                             if body.get(k) not in (None, "", 0, "0")), 5)
    body.pop("seconds", None)
    # The installed CLI exposes no separate soundtrack or watermark controls.
    body.pop("generate_audio", None)
    size = str(body.get("size") or "").strip().lower().replace("×", "x")
    ratio = body.get("aspect_ratio") or body.get("ratio") or metadata.get("ratio")
    if ratio:
        ratio = canonical_ratio(ratio, allowed)
    if size and size not in ("auto", "adaptive"):
        if re.search(r"[:：x]", size):
            preset = canonical_ratio(size, allowed)
            if ratio and ratio != preset:
                raise Problem("视频尺寸与画幅不一致，请确认比例。")
            ratio = preset
            if not resolution and "x" in size and size not in BEEF_PIXEL_RATIOS:
                resolution = str(min(ratio_parts(size)))
        elif not resolution:
            resolution = size
    body.pop("size", None)
    if ratio:
        body["ratio"] = ratio
        body.pop("aspect_ratio", None)
    if resolution:
        if resolution.isdecimal():
            resolution += "p"
        body["resolution"] = {"1440p": "2K", "2160p": "4K"}.get(resolution, resolution)


def beef_input(body, kind, refs=None):
    body.pop("_custom_selection", None)
    metadata = body.get("metadata") or {}
    for container in (body, metadata):
        for key in ("aspect_ratio", "ratio", "resolution", "resolution_name"):
            if str(container.get(key, "")).strip().lower() in ("", "auto", "adaptive"):
                container.pop(key, None)
    resolution = str(body.get("resolution") or metadata.get("resolution")
                     or body.get("resolution_name") or metadata.get("resolution_name") or "").strip().lower()
    item = models().get(str(body.get("model", DEFAULTS[kind])))
    if not item or item["type"] != kind:
        raise Problem("请选择匹配的即梦图片或视频模型。")
    if kind == "video":
        beef_video_input(body, item, refs, resolution)
        return

    quality = str(body.pop("quality", "") or "").strip().lower()
    if quality in ("auto", "standard"):
        quality = ""
    if quality and quality not in ("low", "medium", "high", "1k", "1.5k", "2k", "3k", "4k", "8k"):
        raise Problem("请选择当前即梦模型支持的画质档位。")
    if resolution:
        body["resolution"] = resolution
    spec = next(mode for mode in item["modes"] if mode["name"] == "t2i")
    flags = {f["flag"]: f for f in spec["flags"]}
    beef_image_size(body, spec, flags, quality)


MEDIA_FIELDS = {
    "image": "image", "image[]": "image", "image_url": "image", "input_reference": "image",
    "images": "image", "reference_images": "image", "videos": "video", "reference_videos": "video",
    "audios": "audio", "reference_audios": "audio", "content": None,
}


def append_ref(refs, entry, field="content"):
    if len(refs) >= MAX_REFERENCES:
        raise Problem(f"每次最多接收 {MAX_REFERENCES} 份参考素材。")
    kind = MEDIA_FIELDS[field]
    info = entry if isinstance(entry, dict) else {}
    declared = info.get("type") or info.get("kind")
    if declared:
        if not isinstance(declared, str):
            raise Problem("参考素材类型无效。")
        declared = declared.removesuffix("_url")
        if declared not in MEDIA_LIMITS or (kind and kind != declared):
            raise Problem("参考素材类型与字段不一致。")
        kind = declared
    kind = kind or "image"
    url = info.get(kind + "_url", info.get("url", entry))
    if isinstance(url, dict):
        url = url.get("url")
    role = info.get("role") or ("reference_" + kind if field.startswith("reference_") else "")
    refs.append(Reference(url, role, kind, info.get("order"), info.get("durationMs")))


def order_refs(refs):
    # BeefTV numbers each media kind from zero. Other callers can send a global ordering.
    orders = [ref.order for ref in refs if ref.order is not None]
    if not orders:
        return
    if len(orders) == len(set(orders)):
        refs.sort(key=lambda ref: (ref.order is None, ref.order))
        return
    for kind in MEDIA_LIMITS:
        positions = [i for i, ref in enumerate(refs) if ref.kind == kind]
        group = sorted((refs[i] for i in positions), key=lambda ref: (ref.order is None, ref.order))
        for index, ref in zip(positions, group):
            refs[index] = ref


async def parse_input(request):
    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    length = request.headers.get("content-length", "")
    if length.isdecimal() and int(length) > MAX_BODY:
        raise Problem("请求总量含编码后参考素材超过 192 MiB，请压缩或减少素材。", 413)
    # Bound chunked bodies too, before handing multipart data to the parser.
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY:
            raise Problem("请求总量含编码后参考素材超过 192 MiB，请压缩或减少素材。", 413)
        data.extend(chunk)
    refs = []
    if mime == "application/json":
        try:
            body = json.loads(data)
        except (ValueError, RecursionError):
            raise Problem("请检查请求 JSON 格式。") from None
        data.clear()
        if not isinstance(body, dict):
            raise Problem("请求体应为 JSON 对象。")
    elif mime == "multipart/form-data":
        async def receive():
            return {"type": "http.request", "body": bytes(data), "more_body": False}
        body = {}
        async with Request(request.scope, receive).form(max_files=MAX_REFERENCES, max_fields=45) as form:
            for name, value in form.multi_items():
                if isinstance(value, UploadFile):
                    kind = MEDIA_FIELDS.get(name)
                    if not kind:
                        raise Problem("请使用 images、videos 或 audios 等参考素材字段。")
                    append_ref(refs, await value.read(MEDIA_LIMITS[kind] + 1), name)
                elif name in MEDIA_FIELDS:
                    append_ref(refs, value, name)
                else:
                    body[name] = value
        if "metadata" in body:
            try:
                body["metadata"] = json.loads(body["metadata"])
            except ValueError:
                raise Problem("metadata 应为 JSON 对象。") from None
    else:
        raise Problem("请选择 application/json 或 multipart/form-data。", 415)
    metadata = body.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise Problem("metadata 应为对象。")
    for key in MEDIA_FIELDS:
        entry = body.pop(key, None)
        if entry is not None:
            for item in (entry if isinstance(entry, list) else [entry]):
                append_ref(refs, item, key)
    contents = metadata.pop("content", [])
    if not isinstance(contents, list):
        raise Problem("metadata.content 应为数组。")
    for item in contents:
        append_ref(refs, item)
    order_refs(refs)
    return body, refs


def require_explicit_settings(body, kind):
    """Never replace a missing selection with a provider's default tier or duration."""
    metadata = body.get("metadata") or {}
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        raise Problem("画布未传入模型，请重新选择模型。", 400, "selection_mismatch")
    size = str(body.get("size") or "").lower().replace("×", "x")
    ratios = [str(value).replace("：", ":").replace(" ", "") for value in (
        body.get("ratio"), body.get("aspect_ratio"), metadata.get("ratio"), size if ":" in size else None
    ) if value]
    if len(set(ratios)) > 1:
        raise Problem("画幅参数互相冲突，请核对所选比例。", 400, "selection_mismatch")
    pixels = re.fullmatch(r"[1-9]\d{1,4}x[1-9]\d{1,4}", size)
    if not pixels and (not ratios or not re.fullmatch(r"[1-9]\d*:[1-9]\d*", ratios[0])):
        raise Problem("画布未传入明确的比例，请重新选择画幅。", 400, "selection_mismatch")
    levels = [str(value).strip().lower() for value in (
        body.get("resolution"), metadata.get("resolution"), body.get("resolution_name"),
        metadata.get("resolution_name"), body.get("quality") if kind == "image" else None
    ) if value and str(value).lower() not in ("auto", "adaptive", "standard")]
    if not levels and not (pixels and kind == "image"):
        raise Problem("画布未传入分辨率，已停止提交。", 400, "selection_mismatch")
    if len({level.removesuffix("p") for level in levels}) > 1:
        raise Problem("分辨率参数互相冲突，请核对画质。", 400, "selection_mismatch")
    if kind == "video":
        durations = {str(body[k]) for k in ("seconds", "duration", "duration_seconds") if k in body}
        if len(durations) != 1 or not re.fullmatch("[1-9][0-9]*", next(iter(durations))):
            raise Problem("画布没有传入唯一有效的视频时长。", 400, "selection_mismatch")
    if "n" in body and "count" in body and str(body["n"]) != str(body["count"]):
        raise Problem("生成数量互相冲突，请核对数量。", 400, "selection_mismatch")


async def submit(request, kind):
    body, refs = await parse_input(request)
    through_beef = request.url.path.startswith("/beeftv/")
    if through_beef:
        if body.get("dry_run", False) not in (True, "true"):
            require_explicit_settings(body, kind)
        await run_in_threadpool(beef_input, body, kind, refs)
    if request.url.path.endswith("/edits") and not refs:
        raise Problem("图片编辑需要参考图。")
    dry = body.get("dry_run", False)
    if type(dry) is not bool and dry not in ("true", "false"):
        raise Problem("dry_run 应为 true 或 false。")
    dry = dry in (True, "true")
    idem = request.headers.get("idempotency-key", "")
    job = await run_in_threadpool(session.submit, kind, body, refs, idem, dry, through_beef)
    if dry:
        return job
    if kind == "video" or request.url.path.endswith("/image/generations"):
        return beef_report(job) if through_beef else report(job)
    try:
        job = await run_in_threadpool(observe, job, True)
        if through_beef and job["status"] in ("queued", "in_progress"):
            job = await run_in_threadpool(observe, job, True)
        if job["status"] == "failed":
            failure = job.get("error") or {}
            raise Problem(failure.get("message") or "图片生成失败，请查看即梦画布。",
                          400, failure.get("code", "generation_failed"), serviceCode=failure.get("serviceCode"))
        if job["status"] != "completed":
            return JSONResponse(report(job), status_code=202)
        if body.get("response_format", "b64_json") == "url":
            return report(job)
        results = []
        for i in range(job["count"]):
            raw = await run_in_threadpool(image_bytes, job, i)
            results.append({"b64_json": base64.b64encode(raw).decode("ascii")})
        return {"created": job["created"], "id": job["id"], "data": results}
    except Problem as exc:
        exc.error.update(id=job["id"], task_id=job["id"], status_url=f"/v1/jobs/{job['id']}")
        raise


@v1.post("/images/generations")
@v1.post("/images/edits")
@beef.post("/image/generations")
@beef.post("/images/generations")
@beef.post("/images/edits")
async def images(request: Request):
    return await submit(request, "image")


@v1.post("/videos")
@beef.post("/video/generations")
async def videos(request: Request):
    return await submit(request, "video")


def signature(job_id, index, expiry):
    return hmac.digest(API_KEY.encode(), f"{job_id}/{index}/{expiry}".encode(), "sha256").hex()


def report(job):
    kind = job["kind"]
    result = {k: job[k] for k in ("id", "model", "status", "created", "error") if k in job}
    result["object"] = kind
    result["status_url"] = "/v1/jobs/" + job["id"]
    if job["status"] == "completed":
        expires = int(time.time()) + 3600
        urls = []
        for i in range(job["count"]):
            sig = signature(job["id"], i, expires)
            urls.append(f"{BASE}/assets/{job['id']}/{i}?expires={expires}&sig={sig}")
        if kind == "image":
            result["data"] = [{"url": url} for url in urls]
        else:
            result.update(video_url=urls[0], progress=100)
    if job["status"] == "unknown":
        result["message"] = "提交结果待核实，请继续查询原任务。"
    return result


@v1.get("/jobs/{job_id}")
@v1.get("/videos/{job_id}")
def status(job_id: UUID):
    return report(observe(read_job(job_id)))


def beef_report(job):
    result = report(job)
    result["task_id"] = job["id"]
    result["status"] = {"completed": "succeeded", "in_progress": "running",
                        "queued": "pending", "unknown": "pending"}.get(job["status"], job["status"])
    if "video_url" in result:
        result["data"] = [{"url": result["video_url"]}]
    result.setdefault("data", [])
    if result.get("error"):
        result["message"] = result["error"]["message"]
    return result


@beef.get("/{kind}/generations/{job_id}")
def beef_status(kind: str, job_id: UUID):
    job = read_job(job_id)
    if kind not in ("image", "video") or job["kind"] != kind:
        raise Problem("找不到此任务。", 404)
    result = observe(job)
    if result["status"] == "completed" and "delivery" in result and not result.get("saved"):
        # Only advertise a signed URL once the original media is safely on disk.
        retrieval.wake.set()
        return beef_report(dict(result, status="in_progress"))
    return beef_report(result)


def image_bytes(job, index):
    return artifacts.fetch(job, index)[0].read_bytes()


def serve_media(job, index):
    path, mime = artifacts.fetch(job, index)
    return FileResponse(path, media_type=mime, background=BackgroundTask(delivered, job["id"], index),
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@v1.get("/videos/{job_id}/content")
def video_content(job_id: UUID):
    job = read_job(job_id)
    if job["kind"] != "video":
        raise Problem("找不到此视频。", 404)
    return serve_media(observe(job), 0)


@app.get("/assets/{job_id}/{index}")
def asset(job_id: UUID, index: int, expires: int, sig: str):
    if time.time() >= expires or not hmac.compare_digest(
            sig.encode(), signature(job_id, index, expires).encode()):
        raise Problem("本机链接无效或已过期，请重新查询任务。", 403)
    return serve_media(read_job(job_id), index)


app.include_router(v1)
app.include_router(beef)
