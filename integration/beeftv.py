"""BeefTV workspace configuration over its local stdio MCP transport."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import psutil

JIMENG_URL = "http://127.0.0.1:17891/beeftv/v1"
VIDEO = "custom-jimeng-member-video"
IMAGE = "custom-jimeng-member-image"
PACKAGE = "beeftv-plugin-canvas-costs"


class SetupError(Exception):
    """Brief action-oriented messages safe for the console."""


def find_cli(configured=None):
    candidates = [configured, os.environ.get("BEEFTV_CLI"), shutil.which("beeftv")]
    for process in psutil.process_iter(["name", "exe"]):
        if (process.info["name"] or "").lower() == "beeftv.exe" and process.info["exe"]:
            candidates.append(Path(process.info["exe"]).parent / "cli" / "beeftv.exe")
    for key in ("PROGRAMFILES", "LOCALAPPDATA"):
        if key in os.environ:
            base = Path(os.environ[key])
            candidates.extend(root / "BeefTV" / "cli" / "beeftv.exe" for root in (base, base / "Programs"))
    for item in candidates:
        if item and Path(item).is_file():
            return str(Path(item).resolve())
    raise SetupError("请先打开 BeefTV 桌面端，或用 BEEFTV_CLI 指定安装目录下的 cli\\beeftv.exe。")


def operation_id(label, payload, revision):
    payload = json.dumps([revision, payload], sort_keys=True, ensure_ascii=False).encode()
    return "btv-models-" + label + "-" + sha256(payload).hexdigest()[:24]


@asynccontextmanager
async def workspace(cli, credentials):
    # Bind to the user's local desktop runtime. Never pass a key on the command line.
    environment = {k: os.environ[k] for k in ("BEEFTV_DATA_DIR", "USERPROFILE", "LOCALAPPDATA",
                                              "PROGRAMDATA", "APPDATA", "SYSTEMROOT", "TEMP", "PATH")
                   if k in os.environ}
    environment.update(credentials)
    server = StdioServerParameters(command=cli, args=["mcp", "serve", "--all-ops"], env=environment)
    failure = None
    with open(os.devnull, "w") as quiet:
        async with stdio_client(server, errlog=quiet) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                try:
                    await client.initialize()

                    async def call(operation, **args):
                        reply = await asyncio.wait_for(client.call_tool(operation, arguments=args), timeout=180)
                        if reply.isError or not reply.content:
                            raise SetupError("BeefTV 未完成 " + operation + "。请检查桌面连接的读写权限和版本。")
                        data = json.loads(reply.content[0].text)
                        return data.get("result", data)

                    yield call
                except Exception as exc:
                    # Raise outside AnyIO's task groups so the user gets one readable error.
                    failure = exc
    if failure:
        raise failure


async def video_manifest(call):
    inspected = await call("plugin_protocol_inspect", id="video-generations-json")
    template = inspected["manifest"]
    provider = deepcopy(next(p for p in template["contributes"]["providers"]
                             if p["id"] == "video-generations-json"))
    provider.update(id=VIDEO, label="即梦会员 · 视频", baseUrl=JIMENG_URL,
                    scopes=["user.custom-channel", "canvas", "creation", "agent"],
                    mediaTransport={"image": "inline", "video": "inline", "audio": "inline"})
    if not any(p["name"] == "operation" for p in provider["parameters"]):
        provider["parameters"].append({"name": "operation", "type": "string", "mapping": "operation"})
    provider["create"]["path"] = "/video/generations"
    provider["poll"]["path"] = "/video/generations/{{taskId}}"
    body = provider["create"]["body"]
    body["operation"] = {"$omitEmpty": {"$ref": "request.operation"}}
    for field in ("images", "videos", "audios"):
        body[field]["$omitEmpty"]["$map"]["in"] = {
            "url": {"$ref": "media.value"},
            "role": {"$omitEmpty": {"$ref": "media.role"}},
            "order": {"$ref": "media.order"},
            "durationMs": {"$omitEmpty": {"$ref": "media.metadata.durationMs"}},
        }
    # The standard image provider always declares success on POST. Track each
    # generation by its local task ID so pending jobs and failures stay visible.
    image = {
        "id": IMAGE, "label": "即梦会员 · 图片", "capabilities": ["image"],
        "baseUrl": JIMENG_URL, "scopes": provider["scopes"], "auth": provider["auth"],
        "mediaTransport": {"image": "inline"},
        "parameters": [
            {"name": "model", "type": "string", "required": True},
            {"name": "prompt", "type": "string", "required": True},
            {"name": "images", "type": "media[]"},
            {"name": "aspectRatio", "type": "string"},
            {"name": "quality", "type": "string"},
            {"name": "imageCount", "type": "integer"},
        ],
        "create": {
            "method": "POST", "path": "/image/generations", "contentType": "application/json",
            "body": {
                "model": {"$ref": "request.model"}, "prompt": {"$ref": "request.prompt"},
                "size": {"$omitEmpty": {"$ref": "request.aspectRatio"}},
                "quality": {"$omitEmpty": {"$ref": "request.quality"}},
                "n": {"$if": {"condition": {"$gt": [{"$ref": "request.imageCount"}, 0]},
                              "then": {"$ref": "request.imageCount"}, "else": 1}},
                "background": {"$omitEmpty": {"$if": {
                    "condition": {"$eq": [{"$ref": "request.extra.transparentBackground"}, "true"]},
                    "then": "transparent", "else": None,
                }}},
                "images": {"$omitEmpty": {"$map": {
                    "from": {"$sortByOrder": {"$ref": "request.images"}},
                    "as": "media", "in": {"$ref": "media.value"},
                }}},
            },
        },
        "poll": {"method": "GET", "path": "/image/generations/{{taskId}}"},
        "response": {
            "status": {"$ref": "response.status"},
            "taskId": {"$coalesce": [{"$ref": "response.id"}, {"$ref": "taskId"}]},
            "errorPaths": ["error.code"], "messagePaths": ["error.message", "message"],
            "message": {"$coalesce": [{"$ref": "response.error.message"}, {"$ref": "response.message"}]},
            "resultEphemeral": True,
            "images": {"$map": {"from": {"$ref": "response.data"}, "as": "item",
                                 "in": {"url": {"$ref": "item.url"}}}},
        },
    }
    return dict(apiVersion="beeftv.plugin/v3", id=VIDEO, name="即梦会员 · 图片与视频", version="1.2.0",
                description="通过任务号查询图片和视频结果，保留首尾帧和全能参考模式。",
                permissions=["generation.run"], configuration=template["configuration"],
                contributes={"providers": [provider, image]})


def jimeng_channel(profiles):
    return dict(id="jimeng-local", name="即梦会员", baseUrl=JIMENG_URL, enabled=True,
                apiFormat="openai", models=list(profiles), modelProfiles=list(profiles.values()))


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


async def validate(call, specs):
    for spec in specs:
        result = await call("plugin_protocol_validate", manifest=json.dumps(spec, ensure_ascii=False))
        ids = {p["id"] for p in spec["contributes"]["providers"]}
        if not result.get("valid", True) or {p["id"] for p in result["interfaces"]} != ids:
            raise SetupError(spec["name"] + " 协议校验失败。")


async def probe(call, channel, token):
    result = await call("workspace_channel_probe", apiFormat="openai", baseUrl=channel["baseUrl"],
                        apiKey=token, fetchModels=True)
    items = {m["id"] for m in result.get("models", [])}
    if result.get("probeError") or items != set(channel["models"]):
        raise SetupError(channel["name"] + " 本机模型列表核对失败。")


def check_ownership(channels, existing, managed):
    for c in channels:
        previous = existing.get(c["id"])
        if previous and (managed.get(c["id"]) != previous["baseUrl"] or c["baseUrl"] != previous["baseUrl"]):
            raise SetupError(c["name"] + " 和原有渠道 ID 冲突。请核对数据目录及已有安装。")


def matches(stored, proposed):
    keys = ("baseUrl", "apiFormat", "enabled", "name", "models")
    if any(stored.get(k) != proposed.get(k) for k in keys):
        return False
    saved = {p["model"]: p for p in stored.get("modelProfiles", [])}
    return all(all(saved.get(p["model"], {}).get(k) == v for k, v in p.items())
               for p in proposed["modelProfiles"])


async def install(call, channels, tokens, manifests, package, state, persist):
    """Plan and validate all changes first. Each successful write can be resumed."""
    before = await call("workspace_channel_list")
    existing = {c["id"]: c for c in before["channels"]}
    revision = before.get("revision")
    managed = state.setdefault("managed", {})
    plugins = {p["id"]: p for p in (await call("plugin_catalog"))["plugins"]}
    check_ownership(channels, existing, managed)
    versions = state.setdefault("plugins", {})
    for key in [PACKAGE, *(s["id"] for s in manifests)]:
        if key in plugins and key not in versions:
            raise SetupError("插件 " + key + " 已由其他安装管理。请核对本机数据目录。")
    await validate(call, manifests)
    for channel in channels:
        await probe(call, channel, tokens[channel["id"]])

    for spec in manifests:
        key = spec["id"]
        fingerprint = digest(spec)
        if key in plugins and versions.get(key) == fingerprint and plugins[key].get("enabled"):
            continue
        versions[key] = "pending"
        persist()
        await call("plugin_protocol_install", manifest=json.dumps(spec, ensure_ascii=False),
                   operationId=operation_id("protocol", spec, revision))
        versions[key] = fingerprint
        persist()

    fingerprints = state.setdefault("channelTokens", {})
    for channel in channels:
        key = channel["id"]
        expected = digest(tokens[key])
        if (fingerprints.get(key) == expected and key in existing and existing[key].get("hasApiKey")
                and matches(existing[key], channel)):
            continue
        managed[key] = channel["baseUrl"]
        persist()
        await call("workspace_channel_upsert", **channel, apiKey=tokens[key],
                   operationId=operation_id("channel", [channel, expected], revision))
        fingerprints[key] = expected
        persist()

    # Hide only groups previously created by this installation and no longer authorized.
    for key in set(managed) - set(tokens):
        previous = existing.get(key)
        if not previous or not previous.get("enabled") or previous["baseUrl"] != managed[key]:
            continue
        data = {k: previous[k] for k in ("id", "baseUrl", "apiFormat", "name", "models", "modelProfiles")}
        data["enabled"] = False
        await call("workspace_channel_upsert", **data, operationId=operation_id("hide", data, revision))

    fingerprint = digest([(package / name).read_text(encoding="utf8") for name in ("package.json", "client.js")])
    if PACKAGE not in plugins or versions.get(PACKAGE) != fingerprint or not plugins[PACKAGE].get("enabled"):
        versions[PACKAGE] = "pending"
        persist()
        await call("plugin_install", source=str(package.resolve()),
                   operationId=operation_id("prices", fingerprint, revision))
        versions[PACKAGE] = fingerprint
        persist()

    saved = {c["id"]: c for c in (await call("workspace_channel_list"))["channels"]}
    for channel in channels:
        row = saved.get(channel["id"], {})
        if not row.get("hasApiKey") or not matches(row, channel):
            raise SetupError(channel["name"] + " 保存后的配置与预期不符，请重新同步。")
    enabled = {p["id"] for p in (await call("plugin_catalog"))["plugins"] if p.get("enabled")}
    if not {PACKAGE, *(s["id"] for s in manifests)} <= enabled:
        raise SetupError("请在 BeefTV 插件列表检查费用或协议插件是否已启用。")
    for kind in {p["capability"] for ch in channels for p in ch["modelProfiles"]}:
        listing = await call("model_catalog", capability=kind)
        found = {(c["id"], m["id"]) for c in listing["channels"] for m in c.get("models", [])
                 if m.get("available")}
        expected = {(c["id"], p["model"]) for c in channels for p in c["modelProfiles"]
                    if p["capability"] == kind}
        if expected - found:
            raise SetupError("模型目录尚有不可用项，请检查 BeefTV 的 " + kind + " 渠道。")
