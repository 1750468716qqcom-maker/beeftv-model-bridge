"""Map the installed Dreamina CLI's capabilities to BeefTV channel profiles."""
import json
from pathlib import Path

import dreamina


VIDEO_PROTOCOL = "custom-jimeng-member-video"
VIDEO_OPERATIONS = {
    "t2v": "text_to_video",
    "first_last_frame": "image_to_video",
    "m2v": "reference_to_video",
}


def image_limit(mode):
    refs = mode["references"]
    per_type = next((t["max"] for t in refs.get("types", []) if t["mediaType"] == "image"), 0)
    return min(per_type, refs["max"], dreamina.MAX_REFERENCES)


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
                "minImages": max(1, min(m["references"]["min"] for m in variants)),
                "maxImages": max(image_limit(m) for m in variants),
                "maxVideos": 0,
                "maxAudios": 0,
            }
    rule = flags["--duration"]
    default_seconds = 5 if 5 in range(rule["min"], rule["max"] + 1, rule.get("step", 1)) else rule["min"]
    references.update(
        minImages=0 if "text_to_video" in operations else by_operation[operations[0]]["minImages"],
        maxVideos=0, maxAudios=0, maxVideoBytes=0, maxAudioBytes=0,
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
        "maxImages": max((image_limit(m) for m in modes if m["name"] != primary), default=0),
        "maxImageBytes": dreamina.MAX_IMAGE_BYTES,
        "promptMaxChars": flags["--prompt"].get("maxLength", 10000),
    }
    if image:
        capability = image_capability(spec, flags, references)
    else:
        capability = video_capability(modes, flags, references)
    title = price.get("title") or model.get("displayName") or model["model"]
    hints = [price["note"]] if price.get("note") else []
    if capability.get("fixedOutputs"):
        hints.append(f"每次固定生成 {capability['fixedOutputs']} 张")
    if references.get("minImages"):
        hints.append("请添加首帧或参考图")
    if model["model"].endswith("_draft"):
        hints.append("样片转正片需另行询价")
    hints.append("实际积分以即梦提交前的报价为准")
    return {
        "model": model["model"],
        "capability": kind,
        "protocol": "openai-image" if image else VIDEO_PROTOCOL,
        "displayName": title,
        "description": "。".join(hints) + "。",
        "inputModalities": ["text", "image"] if references["maxImages"] else ["text"],
        "authType": "bearer",
        "referenceMediaTransport": {"image": "inline"},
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
