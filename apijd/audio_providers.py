"""APIJD audio definitions for the BeefTV v3 protocol manifest."""

BASE_URL = "http://127.0.0.1:17892/audio/v1"
AUDIO_PATH = "/prompt-hubs-audio/v1"
SEED = "seed-audio-1.5"
SEED_LINE_8 = "seed-audio-1.5-线路八"
SEED_TTS = "seed-tts-3.0"
GEMINI = "gemini-3.8-flash-tts"
LYRICS = ("ace-step-v1.5", "mureka-v8")
MUSIC = (
    "suno-v5", "suno-v5.5", "suno-v6", "suno-v6-mini", "suno-v6-wild",
    "minimax-music-v2.5", "minimax-music-v2.6", "minimax-music-3",
    "lyria-3-pro", "lyria-3.5",
)
# Voice IDs are strings. Numeric conversion would lose precision in the canvas.
DEFAULT_VOICE = "7023305056589976095"
TTS_VOICE = "6954271730848240136"


def _ref(path):
    return {"$ref": path}


def _choose(condition, yes, no=None):
    return {"$if": {"condition": condition, "then": yes, "else": no}}


def _provider(kind, label, models):
    return {
        "id": "custom-apijd-" + kind,
        "label": "APIJD · " + label,
        "baseUrl": BASE_URL,
        "capabilities": ["audio"],
        "scopes": ["user.custom-channel", "canvas", "creation", "agent"],
        "auth": {"type": "bearer", "field": "apiKey"},
        "parameters": [
            {"name": "model", "type": "string", "required": True, "values": list(models)},
            {"name": "prompt", "type": "string", "required": True},
        ],
        "validations": [
            {"assert": {"$in": [_ref("request.model"), list(models)]}, "message": "请选用对应的 APIJD 音频模型。"},
            {"assert": {"$ne": [{"$trim": _ref("request.prompt")}, ""]}, "message": "请填写音频文本。"},
        ],
        "create": {
            "method": "POST",
            "path": AUDIO_PATH + "/generate",
            "contentType": "application/json",
            "body": {"model": _ref("request.model"), "prompt": _ref("request.prompt")},
        },
        "response": {
            "message": {"$coalesce": [
                _ref("response.error.message"), _ref("response.fail_reason"), _ref("response.message"),
            ]},
            "errorPaths": ["error.code", "error.message", "code"],
            "successCodes": [0, 200, "0", "200"],
            "resultEphemeral": True,
        },
    }


def _music():
    provider = _provider("music", "音乐生成", MUSIC)
    provider["create"]["body"]["instrumental"] = {
        "$omitEmpty": _ref("request.providerOptions.custom-apijd-music.instrumental")
    }
    # A single Suno request can return more than one track.
    provider["response"]["audios"] = _ref("response.audio")
    return provider


def _audio_source(quote):
    # APIJD Responses returns the track in an HTML audio tag, with either quote style.
    pieces = {"$split": [_ref("part.text"), "src=" + quote]}
    source = {"$first": {"$split": [{"$last": pieces}, quote]}}
    return _choose({"$gt": [{"$len": pieces}, 1]}, source)


def _lyrics():
    provider = _provider("lyrics", "歌词生成音乐", LYRICS)
    # The station's own canvas sends lyrics in metadata on the Responses endpoint.
    provider["create"]["path"] = "/responses"
    provider["create"]["body"] = {
        "model": _ref("request.model"),
        "input": _ref("request.prompt"),
        "stream": False,
        "metadata": {
            "lyrics": _ref("request.prompt"),
            "tags": {"$omitEmpty": _ref("request.extra.audioInstructions")},
        },
    }
    source = {"$coalesce": [_audio_source('"'), _audio_source("'")]}
    provider["response"]["audios"] = {"$flatMap": {
        "from": _ref("response.output"), "as": "entry",
        "in": {"$map": {
            "from": _ref("entry.content"), "as": "part",
            "in": {"$omitEmpty": source},
        }},
    }}
    return provider


def _gemini():
    provider = _provider("gemini-tts", "Gemini 朗读", [GEMINI])
    payload = _ref("response.audio.0.data_base64")
    provider["response"]["audios"] = _choose(payload, [
        {"dataUrl": {"$concat": ["data:audio/wav;base64,", payload]}, "mimeType": "audio/wav"}
    ])
    return provider


def _reference_urls(kind):
    return {"$omitEmpty": {"$map": {
        "from": {"$sortByOrder": _ref("request." + kind + "s")},
        "as": "media", "in": _ref("media.url"),
    }}}


def _seed():
    provider = _provider("seed-tts", "Seed 配音", [SEED, SEED_LINE_8, SEED_TTS])
    model = _ref("request.model")
    is_seed_audio = {"$eq": [model, SEED]}
    counts = [{"$len": _ref("request." + name)} for name in ("images", "videos", "audios")]
    images, videos, audios = counts
    has_refs = {"$or": [{"$gt": [count, 0]} for count in counts]}
    provider["requiresPublicMediaUrls"] = True
    provider["mediaTransport"] = {"image": "url", "video": "url", "audio": "url"}
    provider["validations"].extend([
        {"assert": {"$or": [is_seed_audio, {"$not": has_refs}]},
         "message": "只有 Seed Audio 1.5 常规线路支持参考素材。"},
        {"assert": {"$and": [{"$lte": [images, 1]}, {"$lte": [videos, 1]}, {"$lte": [audios, 6]}]},
         "message": "配音最多支持一张图片、一段视频或六段参考音频。"},
        {"assert": {"$or": [{"$eq": [images, 0]}, {"$and": [{"$eq": [videos, 0]}, {"$eq": [audios, 0]}]}]},
         "message": "配音参考图片不能与参考视频或音频同时使用。"},
    ])
    voice = _ref("request.extra.audioVoice")
    valid_voice = {"$or": [
        {"$eq": [voice, DEFAULT_VOICE]},
        {"$and": [{"$eq": [model, SEED_TTS]}, {"$eq": [voice, TTS_VOICE]}]},
    ]}
    # As in APIJD's canvas, line 8 only sends model and prompt.
    provider["create"]["body"].update({
        "voice_id": _choose({"$ne": [model, SEED_LINE_8]}, _choose(valid_voice, voice, DEFAULT_VOICE)),
        "scenario": _choose(is_seed_audio, _choose(has_refs, "omni-dubbing", "text-reading")),
        "image_urls": _reference_urls("image"),
        "video_urls": _reference_urls("video"),
        "audio_urls": _reference_urls("audio"),
    })
    provider["poll"] = {
        "method": "GET", "path": AUDIO_PATH + "/tasks/{{taskId}}",
    }
    # A completed task uses the original channel's authenticated binary download.
    # Do not expose its private artifact URL as a public audio reference.
    provider["result"] = {
        "method": "GET",
        "path": "/tasks/{{taskId}}/artifacts/audio-1/content",
        "headers": {"Accept": "audio/*"},
    }
    status = {"$lower": {"$coalesce": [_ref("response.status"), "pending"]}}
    provider["response"].update({
        "resultKind": "audio",
        "taskId": {"$coalesce": [_ref("response.id"), _ref("response.task_id"), _ref("taskId")]},
        "status": {"$switch": {
            "cases": [
                {"when": {"$eq": [_ref("response.success"), False]}, "then": "failed"},
                {"when": {"$eq": [status, "not_start"]}, "then": "pending"},
            ],
            "default": status,
        }},
    })
    return provider


def providers(allowed=None) -> list[dict]:
    entries = []
    for provider in (_music(), _lyrics(), _gemini(), _seed()):
        models = provider['parameters'][0]['values']
        if allowed is not None:
            models = [m for m in models if m in allowed]
        if models:
            provider['parameters'][0]['values'] = models
            provider['validations'][0]['assert']['$in'][1] = models
            entries.append(provider)
    return entries


def profile(model_id: str) -> dict:
    if model_id in MUSIC:
        kind = "music"
    elif model_id in LYRICS:
        kind = "lyrics"
    elif model_id == GEMINI:
        kind = "gemini-tts"
    elif model_id in (SEED, SEED_TTS, SEED_LINE_8):
        kind = "seed-tts"
    else:
        raise ValueError(f"未知 APIJD 音频模型 {model_id!r}")

    voices = {SEED: [DEFAULT_VOICE], SEED_TTS: [DEFAULT_VOICE, TTS_VOICE]}.get(model_id, [])
    operation = "generate" if kind in ("music", "lyrics") else "synthesize"
    audio_format = "wav" if model_id == GEMINI else "mp3"
    references = ["image", "video", "audio"] if model_id == SEED else []
    audio = {
        "operations": [operation], "voices": voices, "defaultVoice": voices[0] if voices else "",
        "formats": [audio_format], "defaultFormat": audio_format,
        "speedMin": 1, "speedMax": 1, "supportsPitch": False, "supportsVolume": False,
        "supportsInstructions": kind == "lyrics",
    }
    media = {
        "operations": [operation], "referenceKinds": references,
        "maxOutputs": 2 if model_id.startswith("suno-") else 1,
        "outputFormats": [audio_format], "controls": {},
    }
    if voices:
        media["controls"]["voice"] = {"type": "string", "enum": voices, "default": voices[0]}
    if model_id == SEED:
        media["controls"]["audio_urls"] = {"max": 6}
    if kind == "lyrics":
        media["controls"]["instructions"] = {"type": "string", "max_chars": 200}
    if model_id != GEMINI:
        media["promptMaxChars"] = 10000 if kind == "seed-tts" else 3000
    return {
        "capability": "audio", "protocol": "custom-apijd-" + kind,
        "capabilityConfig": {"version": 1, "audio": audio}, "capabilitySource": "user",
        "inputModalities": ["text", *references],
        "mediaCapabilities": {"audio": media}, "mediaCapabilitiesVersion": "apijd-audio-v1",
    }
