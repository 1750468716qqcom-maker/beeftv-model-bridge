"""Build a local BeefTV client plugin using only supplied public model data."""

import json
import math
import os
from datetime import date
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent
PACKAGE = "beeftv-plugin-canvas-costs"
MANIFEST = {
    "name": PACKAGE,
    "version": "1.8.0",
    "description": "连接即梦个人空间，同步积分与模型，在画布上估算即梦和 APIJD 费用。",
    "type": "module",
    "keywords": ["beeftv-plugin"],
    "beeftv": {
        "name": "即梦账号与画布费用",
        "client": "./client.js",
        "permissions": ["canvas.read", "ui.slot"],
        "surfaces": ["node"],
    },
}

# Only the fields consumed by the UI are included in the client bundle.
APIJD_FIELDS = {
    "kind", "channel", "name", "menu", "unit", "notes", "defaultResolution",
    "actualOutput", "alwaysReview", "block", "ceilSeconds", "chargeByLayer",
    "combineVideo", "extraImage", "extraImageCny", "freeImages", "maxCount",
    "minSeconds", "referenceOnly", "requiresImage", "requiresVideo",
    "reviewReference", "reviewResolution", "roundReference", "roundSeconds",
    "sourceSeconds", "uncertain", "videoMultiplier", "videoPerSecond",
}
TIER_FIELDS = {"resolution", "reference", "creativeRecast", "price", "combineVideo", "videoPerSecond"}


def _fields(obj, keys):
    return {key: value for key, value in obj.items()
            if key in keys and isinstance(value, (str, bool, int, float, type(None)))}


def _apijd(rule):
    data = _fields(rule, APIJD_FIELDS)
    if data.get("kind") not in ("image", "video", "audio") or not data.get("channel"):
        raise ValueError("APIJD rate needs a channel and model kind")
    data.update(supplier="APIJD", tiers=[])
    data["duration"] = _fields(rule.get("duration") or {}, {"default"})
    for tier in rule.get("tiers") or []:
        item = _fields(tier, TIER_FIELDS)
        if "durations" in tier:
            item["durations"] = [n for n in tier["durations"] if type(n) is int]
        data["tiers"].append(item)
    return data


def _modes(specs, max_images):
    modes = {}
    for spec in specs:
        mode = spec["name"]
        if mode in ("t2i", "t2v"):
            modes[mode] = {"minImages": 0, "maxImages": 0}
            continue
        if mode not in ("i2i", "first_last_frame", "m2v"):
            continue
        refs = spec["references"]
        if mode == "m2v":
            types = {t["mediaType"]: t for t in refs["types"]}
            required = refs.get("requireAnyOfTypes", [])
            limit = {"minTotal": max(1, refs["min"]), "maxTotal": min(70, refs["max"]),
                     "requireAnyOfTypes": [kind for kind in ("image", "video", "audio") if kind in required]}
            for kind in ("image", "video", "audio"):
                field = kind.capitalize() + "s"
                bounds = types.get(kind, {})
                limit["min" + field] = bounds.get("min", 0)
                limit["max" + field] = min(bounds.get("max", 0), limit["maxTotal"])
            limit["maxImages"] = min(limit["maxImages"], max_images)
            if required == ["image"] or not (limit["maxVideos"] or limit["maxAudios"]):
                limit["minImages"] = max(limit["minImages"], 1)
            modes[mode] = limit
            continue
        image = next((r for r in refs["types"] if r["mediaType"] == "image"), None)
        if not image:
            continue
        minimum = max(1, refs["min"], image.get("min", 0))
        maximum = min(max_images, refs["max"], image["max"])
        if minimum > maximum:
            continue
        # The CLI publishes separate entries for first-frame and paired-frame input.
        previous = modes.get(mode)
        if previous:
            minimum = min(minimum, previous["minImages"])
            maximum = max(maximum, previous["maxImages"])
        modes[mode] = {"minImages": minimum, "maxImages": maximum}
    return modes


def _jimeng(model, profile, spec, prices):
    kind = profile["capability"]
    if kind not in ("video", "image") or spec.get("type", kind) != kind:
        raise ValueError("Jimeng model kind mismatch")
    if profile.get("model", model) != model or spec.get("model", model) != model:
        raise ValueError("Jimeng model ID mismatch")
    cap = profile["capabilityConfig"][kind]
    video = kind == "video"
    options = spec.get("modes", [])
    modes = _modes(options, cap["references"]["maxImages"])
    levels = cap["resolutions"] if video else cap["quality"]["values"]
    default = cap["defaultResolution"] if video else cap["quality"]["default"]
    custom = next((m.get("imageSize", {}).get("custom") for m in options if m["name"] == "t2i"), None)
    # Use only the official name. A workspace label may include a personal offer.
    name = spec.get("displayName") or model
    menu = profile.get("displayName", name)
    if not (menu.startswith("≈") or menu.startswith("待询价 · ")):
        menu = name
    units = {}
    for key, value in prices["units"].get(model, {}).items():
        if type(value) in (int, float) and math.isfinite(value) and value > 0:
            units[key.lower()] = value
    return {
        "kind": kind, "channel": "jimeng-local", "supplier": "即梦",
        "name": name, "menu": menu, "asOf": prices["asOf"], "units": units,
        "resolutions": [s for s in levels if isinstance(s, str)],
        "defaultResolution": default,
        "ratios": [s for s in (cap["ratios"] if video else cap["size"]["values"]) if isinstance(s, str)],
        "customSize": _fields(custom, {"max_aspect_ratio"}) if custom else None,
        "duration": _fields(cap.get("duration", {}), {"min", "max", "step", "default"}),
        "maxCount": 15 if video else cap["maxOutputs"],
        "groupCount": cap.get("fixedOutputs") or 1,
        "referenceRequired": bool(modes) and "t2v" not in modes and "t2i" not in modes,
        "modes": modes,
    }


def build(target: Path, jimeng_profiles: dict, jimeng_specs: dict, apijd_rates: dict, *, member=False) -> Path:
    """Return a plugin.install package directory. Each source can be empty."""
    prices = json.loads((ROOT / "jimeng-rates.json").read_text(encoding="utf-8"))
    rates = {model: _apijd(rule) for model, rule in apijd_rates.items()}
    for model, profile in jimeng_profiles.items():
        if model in rates:
            raise ValueError("Ambiguous model ID shared by both providers")
        rates[model] = _jimeng(model, profile, jimeng_specs.get(model, {}), prices)
    if any(not isinstance(k, str) or not k.strip() or "::" in k or k == "__proto__" for k in rates):
        raise ValueError("Invalid model ID")

    # Escape HTML delimiters even if the client is later embedded in a script element.
    data = json.dumps(rates, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
    data = data.replace("<", "\\u003c").replace(">", "\\u003e")
    parts = [f"const rates = {data};", f'const rateDate = "{date.today().isoformat()}";']
    parts.append("const memberEnabled = " + json.dumps(bool(member or jimeng_profiles)) + ";")
    parts.extend((ROOT / f).read_text(encoding="utf-8") for f in (
        "prices.js", "account.js", "retry.js", "video-result.js", "replan.js", "ledger.js", "display.js"))
    manifest = deepcopy(MANIFEST)
    if any(row["capability"] == "video" for row in jimeng_profiles.values()):
        manifest["beeftv"]["permissions"].append("canvas.write")
    files = {
        "client.js": "\n\n".join(parts),
        "package.json": json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
    }
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    package = target / PACKAGE
    if package.is_symlink() or package.resolve() != target.resolve() / PACKAGE:
        raise ValueError("Refusing a redirected plugin output directory")
    if package.exists() and any(p.name not in files for p in package.iterdir()):
        raise ValueError("Output directory contains unrelated files")
    with TemporaryDirectory(dir=target) as temporary:
        staging = Path(temporary)
        for name, text in files.items():
            (staging / name).write_text(text, encoding="utf-8", newline="\n")
        package.mkdir(exist_ok=True)
        for name in files:
            os.replace(staging / name, package / name)
    return package
