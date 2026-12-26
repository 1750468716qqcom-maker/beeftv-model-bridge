"""Map the installed Dreamina CLI's capabilities to BeefTV channel profiles."""
import json
from pathlib import Path

import dreamina


VIDEO_PROTOCOL = "custom-jimeng-member-video"
IMAGE_PROTOCOL = "custom-jimeng-member-image"
VIDEO_OPERATIONS = {
    "t2v": "text_to_video",
    "first_last_frame": "image_to_video",
    "m2v": "reference_to_video",
}


def media_limit(mode, kind):
    refs = mode["references"]
    per_type = next((t["max"] for t in refs.get("types", []) if t["mediaType"] == kind), 0)
    return min(per_type, refs["max"], dreamina.MAX_REFERENCES)


def required_images(mode):
    refs = mode["references"]
    image_min = next((t.get("min", 0) for t in refs.get("types", []) if t["mediaType"] == "image"), 0)
    required = set(refs.get("requireAnyOfTypes", []))
    if not media_limit(mode, "video") and not media_limit(mode, "audio"):
        return max(image_min, refs["min"])
    return max(image_min, int(required == {"image"}))


def image_capability(spec, flags, references):
    counts = flags["--count"]
    ratio, quality = flags["--ratio"], flags["--resolution"]
    capability = {
        "references": {**references, "maskSupported": False},
        "size": {
            "parameter": "aspect_ratio",
            "values": ratio["values"],
            "default": ratio["defaultValue"],
            "allowCustom": bool(spec.get("imageSize", {}).get("custom")),
        },
        "quality": {
            "supported": True,
            "values": quality["values"],
            "default": dreamina.default_resolution("image", quality),
        },
        "transparentBackground": {
            "supported": "transparent" in flags.get("--background", {}).get("values", []),
            "default": False,
        },
        "responseFormat": {"supported": False},
        "outputFormat": {"supported": False},
        "maxOutputs": counts["max"],
    }
    if counts.get("min", 1) > 1:
        capability["fixedOutputs"] = counts["min"]
        capability["generationOutputs"] = [counts["min"]]
    return capability


def video_capability(modes, flags, references):
    operations = []
    by_operation = {}
    for name, operation in VIDEO_OPERATIONS.items():
        variants = [m for m in modes if m["name"] == name]
        if not variants:
            continue
        operations.append(operation)
        if name != "t2v":
            # The CLI lists one- and two-frame variants as separate entries.
            by_operation[operation] = {
                "minImages": min(required_images(m) for m in variants),
                "maxImages": max(media_limit(m, "image") for m in variants),
                "maxVideos": max(media_limit(m, "video") for m in variants),
                "maxAudios": max(media_limit(m, "audio") for m in variants),
            }
    # BeefTV selects audio_to_video for a prompt with only audio attached.
    # Only advertise it if the CLI explicitly allows audio as the sole input.
    audio_only = [m for m in modes if m["name"] == "m2v"
                  and "audio" in m["references"].get("requireAnyOfTypes", [])
                  and not any(t.get("min", 0) for t in m["references"]["types"] if t["mediaType"] != "audio")]
    if audio_only:
        operations.append("audio_to_video")
        by_operation["audio_to_video"] = {
            "minImages": 0, "maxImages": 0, "maxVideos": 0,
            "maxAudios": max(media_limit(m, "audio") for m in audio_only),
        }
    mixed = by_operation.get("reference_to_video", {})
    rule = flags["--duration"]
    default_seconds = 5 if 5 in range(rule["min"], rule["max"] + 1, rule.get("step", 1)) else rule["min"]
    references.update(
        minImages=0 if "text_to_video" in operations else by_operation[operations[0]]["minImages"],
        maxVideos=mixed.get("maxVideos", 0), maxAudios=mixed.get("maxAudios", 0),
        maxVideoBytes=dreamina.MAX_VIDEO_BYTES if mixed.get("maxVideos") else 0,
        maxAudioBytes=dreamina.MAX_AUDIO_BYTES if mixed.get("maxAudios") else 0,
        maxVideoDurationSeconds=0, maxAudioDurationSeconds=0,
    )
    capability = {
        "references": references,
        "duration": {
            "selection": "range", "min": rule["min"], "max": rule["max"],
            "step": rule.get("step", 1), "default": default_seconds,
        },
        "ratios": flags["--ratio"]["values"],
        "defaultRatio": flags["--ratio"]["defaultValue"],
        "resolutions": flags["--resolution"]["values"],
        "defaultResolution": dreamina.default_resolution("video", flags["--resolution"]),
        "operations": operations,
        "defaultOperation": operations[0],
        "operationReferences": by_operation,
    }
    for name in ("generateAudio", "watermark", "draft", "returnLastFrame", "webSearch"):
        capability[name] = {"supported": False, "default": False}
    return capability


def profile(model, price):
    kind = model["type"]
    image = kind == "image"
    modes = model["modes"]
    primary = "t2i" if image else "t2v"
    spec = next((mode for mode in modes if mode["name"] == primary), modes[0])
    flags = {f["flag"]: f for f in spec["flags"]}
    references = {
        "maxImages": max((media_limit(m, "image") for m in modes if m["name"] != primary), default=0),
        "maxImageBytes": dreamina.MAX_IMAGE_BYTES,
        "promptMaxChars": flags["--prompt"].get("maxLength", 10000),
    }
    if image:
        capability = image_capability(spec, flags, references)
    else:
        capability = video_capability(modes, flags, references)
    title = price.get("title") or model.get("displayName") or model["model"]
    hints = [price["note"]] if price.get("note") else []
    if model["model"] == "seedance_pro_fast":
        hints.append("按无声模型处理，默认在扣费前拦截，请为有声镜头选择其他型号")
    if not image and "reference_to_video" in capability["operations"]:
        mixed = capability["operationReferences"]["reference_to_video"]
        limits = [("图片", mixed["maxImages"]), ("视频", mixed["maxVideos"]), ("音频", mixed["maxAudios"])]
        total = max(m["references"]["max"] for m in modes if m["name"] == "m2v")
        hints.append("全能参考上限为" + "、".join(f"{name} {n}" for name, n in limits if n))
        if total < sum(n for _, n in limits):
            hints.append(f"参考素材合计最多 {total} 份")
        if mixed["maxAudios"] and "audio_to_video" not in capability["operations"]:
            hints.append("音频需搭配图片或视频" if mixed["maxVideos"] else "音频需搭配图片")
    if capability.get("fixedOutputs"):
        hints.append(f"每次固定生成 {capability['fixedOutputs']} 张")
    if references.get("minImages"):
        hints.append("请添加首帧或参考图")
    if model["model"].endswith("_draft"):
        hints.append("样片转正片需另行询价")
    hints.append("实际积分以即梦提交前的报价为准")
    media = [name for name in ("image", "video", "audio") if references.get("max" + name.title() + "s")]
    return {
        "model": model["model"],
        "capability": kind,
        "protocol": IMAGE_PROTOCOL if image else VIDEO_PROTOCOL,
        "displayName": title,
        "description": "。".join(hints) + "。",
        "inputModalities": ["text", *media],
        "authType": "bearer",
        "referenceMediaTransport": {"image": "inline"} if image else {name: "inline" for name in media},
        "capabilityConfig": {"version": 1, kind: capability},
        "capabilitySource": "user",
    }


def menu_rates(specs):
    path = Path(__file__).resolve().parents[1] / "pricing" / "jimeng-rates.json"
    table = json.loads(path.read_text(encoding="utf-8"))
    prices = dreamina.local_prices()
    for model, item in specs.items():
        if model in prices or model not in table["units"]:
            continue
        video = item["type"] == "video"
        primary = "t2v" if video else "t2i"
        mode = next((m for m in item["modes"] if m["name"] == primary), item["modes"][0])
        flags = {f["flag"]: f for f in mode["flags"]}
        level = dreamina.default_resolution(item["type"], flags["--resolution"])
        units = {k.lower(): v for k, v in table["units"][model].items()}
        price = units.get(mode["name"] + "/" + level.lower())
        title = item.get("displayName") or model
        if not price:
            prices[model] = {"title": "待询价 · " + title}
            continue
        unit = "秒" if video else "组" if flags["--count"].get("min", 1) > 1 else "张"
        prices[model] = {"title": f"≈{price:g}分/{unit} · {title}", "base": price,
                         "note": f"{level} · {table['asOf']} 历史参考价"}
    return prices


def discover():
    """Return both application profiles and their source definitions, keyed by model ID."""
    specs = dreamina.models()
    prices = menu_rates(specs)

    def sort_key(key):
        amount = prices.get(key, {}).get("base")
        if type(amount) not in (int, float) or amount < 0:
            amount = float("inf")
        return specs[key]["type"], amount, specs[key].get("displayName") or key

    profiles = {key: profile(specs[key], prices.get(key, {})) for key in sorted(specs, key=sort_key)}
    return profiles, specs
