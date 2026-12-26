"""Recover existing Jimeng outputs into their original BeefTV task or empty node."""
from hashlib import sha256
import json
import os
import re
import subprocess
from uuid import UUID


def _invoke(cli, env, *args, params, operation=None):
    command = [cli, *args, "--params", json.dumps(params, ensure_ascii=False)]
    if operation:
        command.extend(["--operation-id", operation])
    if args[0] == "ops":
        command.append("--json")
    runtime = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "USERPROFILE", "LOCALAPPDATA",
                                          "PROGRAMDATA", "APPDATA", "BEEFTV_DATA_DIR") if k in os.environ}
    runtime.update(env)
    reply = subprocess.run(command, env=runtime, stdin=subprocess.DEVNULL, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           timeout=90 if operation else 12)
    if reply.returncode:
        raise OSError("BeefTV operation unavailable")
    data = json.loads(reply.stdout)
    return data["result"] if args[0] == "ops" else data


def _matches(job, task):
    node = (task.get("clientContext") or {}).get("nodeId")
    canvas = task.get("projectId")
    for name, value in (("nodeKey", node), ("canvasKey", canvas)):
        if not isinstance(value, str) or not value:
            return False
        if name in job and sha256(value.encode()).hexdigest() != job[name]:
            return False
    return (task.get("providerRequestId") == job["id"] and task.get("id") and task.get("clientOperationId")
            and task.get("model") == "jimeng-local::" + job["model"]
            and task.get("type") == "canvas_" + job["kind"])


def _node(call, task):
    canvas = task["projectId"]
    node_id = task["clientContext"]["nodeId"]
    doc = call("ops", "call", "canvas.nodes.get", params={"canvasId": canvas, "nodeIds": [node_id]})
    if doc["canvasId"] != canvas or len(doc["nodes"]) != 1:
        return None
    node = doc["nodes"][0]
    meta = node.get("metadata") or {}
    if (node["id"] != node_id or "canvas_" + node["type"] != task["type"]
            or meta.get("taskId") != task["id"]
            or meta.get("taskClientOperationId") != task["clientOperationId"]):
        return None
    return doc["revision"], meta


def find_video(cli, env, body):
    """Resolve a displayed asset to a successful original task, independent of draft settings."""
    try:
        canvas, node, task_id, asset = (body[k] for k in ("canvasId", "nodeId", "taskId", "assetId"))
        if not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_:.~-]{1,256}", v)
                   for v in (canvas, node, task_id, asset)):
            return None

        def call(*args, **kwargs):
            return _invoke(cli, env, *args, **kwargs)

        rows = call("business", "call", "--tool", "business_get_tasks",
                    params={"query": {"projectId": canvas, "ids": task_id}})
        if len(rows) != 1:
            return None
        task = rows[0]
        provider = task["providerRequestId"]
        model = task["model"].removeprefix("jimeng-local::")
        if (task["id"] != task_id or task["projectId"] != canvas or task["clientContext"]["nodeId"] != node
                or task["status"] != "succeeded" or task.get("resultState") != "READY"
                or not model or str(UUID(provider)) != provider
                or not _matches({"id": provider, "model": model, "kind": "video"}, task)):
            return None
        matches = [item for item in task["outputs"] if item.get("materializedAssetId") == asset]
        if (len(matches) != 1 or matches[0].get("mediaType") != "video"
                or (matches[0].get("targetBinding") or {}).get("nodeId") != node):
            return None
        current = _node(call, task)
        if not current or current[1].get("assetId") != asset:
            return None
        return {"id": provider, "model": model}
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError, KeyError, IndexError):
        return None


def _has_media(meta):
    # A previously imported version may remain visible on an errored node.
    return any(meta.get(k) for k in ("assetId", "storageKey", "content", "resourceId", "mimeType",
                                     "image", "video", "url", "previewUrl", "generationEffectKeys"))


def _empty_failure(meta):
    return meta.get("status") in ("error", "failed") and meta.get("taskStatus") == "failed" and not _has_media(meta)


def _attach_file(call, task, file, original, operation):
    revision, meta = original
    if not _empty_failure(meta) or type(revision) is not int or revision < 0:
        return "detached"
    kind = task["type"].removeprefix("canvas_")
    uploaded = call("business", "upload", "--target", "resource", "--file", str(file.resolve()),
                    params={"body": {"kind": kind}}, operation=operation + "-upload")
    resource = uploaded.get("resource", uploaded)
    resource_id = resource.get("id") or resource.get("resourceId")
    if not resource_id or resource.get("kind", kind) != kind:
        return "failed"
    # Do not adopt a newer revision on conflict. An intervening edit wins.
    if _node(call, task) != original:
        return "detached"
    call("ops", "call", "canvas.node.bind_asset", params={
        "canvasId": task["projectId"], "nodeId": task["clientContext"]["nodeId"],
        "resourceId": resource_id, "expectedRevision": revision,
    }, operation=operation + "-bind")
    return "bound"


def _recover(call, job, files, manual):
    rows = call("business", "call", "--tool", "business_get_tasks", params={"query": {"pageSize": "200"}})
    matches = [t for t in rows if t.get("providerRequestId") == job["id"]]
    if not matches:
        return "saved"
    if len(matches) != 1 or not _matches(job, matches[0]):
        return "detached"
    task = matches[0]
    target = {"canvasId": task["projectId"], "nodeId": task["clientContext"]["nodeId"], "taskId": task["id"]}
    original = _node(call, task)
    if not original:
        return "detached"
    # Selecting the next model can change the composer without replacing the
    # currently displayed result. Only accept a read-only match to its asset.
    meta = original[1]
    if meta.get("model") != task["model"]:
        existing = meta.get("assetId")
        outputs = task.get("outputs") or []
        if (not existing or meta.get("status") != "success" or task.get("status") != "succeeded"
                or not any(item.get("materializedAssetId") == existing
                           and (item.get("targetBinding") or {}).get("nodeId") == target["nodeId"]
                           for item in outputs)):
            return "detached"
    wait = call("ops", "call", "task.wait", params={**target, "timeoutMs": 0})
    if (wait.get("taskIds") != [task["id"]] or wait.get("canvasId") != target["canvasId"]
            or wait.get("nodeId") != target["nodeId"]):
        return "detached"
    if wait.get("bound") is True:
        return "bound"
    if meta.get("model") != task["model"]:
        return "detached"
    if wait.get("bound") is not False or wait.get("cancelled"):
        return "saved"
    # task.wait also sets pending for a failed task with a retrievable result.
    if task["status"] in ("running", "queued") or task.get("resultState") in (
            "PENDING_MATERIALIZATION", "MATERIALIZING"):
        return "running"
    if _has_media(original[1]):
        return "detached"
    if any((output.get("targetBinding") or {}).get("nodeId", target["nodeId"]) != target["nodeId"]
           for output in task.get("outputs") or []):
        return "detached"
    # A task can be retried with the same BeefTV ID. Recheck its provider ID
    # and operation after querying delivery, before touching a terminal task.
    current = call("business", "call", "--tool", "business_get_tasks_id", params={"path": {"id": task["id"]}})
    if any(current.get(k) != task.get(k) for k in
           ("id", "providerRequestId", "projectId", "clientOperationId", "model", "type")):
        return "detached"
    if current.get("status") != task["status"] or current.get("resultState") != task.get("resultState"):
        return "running"
    operation = "jm-restore-" + sha256((task["id"] + "/" + job["id"]).encode()).hexdigest()[:32]
    status = current["status"]
    state = current.get("resultState")
    outcome = current.get("outcome") or {}
    reason = outcome.get("reason")
    if status == "succeeded" and state == "READY":
        outputs = current.get("outputs") or []
        if len(outputs) != 1 or job["count"] != 1 or not _empty_failure(original[1]):
            return "saved"
        output = outputs[0]
        if (output.get("mediaType") != job["kind"] or output.get("outputIndex") != 0
                or not output.get("materializedAssetId")
                or (output.get("targetBinding") or {}).get("nodeId") != target["nodeId"]):
            return "detached"
        call("ops", "call", "canvas.task.bind", params={**target, "outputIndex": 0}, operation=operation + "-task")
        return "bound"
    if (state == "FAILED_RETRYABLE" and outcome.get("phase") == "retrievable"
            and ((status == "succeeded" and reason == "delivery_pending")
                 or (status == "failed" and reason in ("provider_result_pending", "image_recovery_pending")))):
        # Only resume delivery of a known upstream ID. Never replay a submission.
        if job.get("restored") == "requested" and not manual:
            return "saved"
        call("business", "call", "--tool", "business_post_tasks_id_recover",
             params={"path": {"id": task["id"]}}, operation=operation + "-recover")
        return "requested"
    if (manual and status == "failed" and state == "FAILED_PERMANENT" and not current.get("outputs")
            and job["count"] == 1 and reason in ("result_unrecoverable", "charged_result_unrecoverable")):
        return _attach_file(call, task, files[0], original, operation)
    return "saved"


def recover(cli, env, job, files, *, manual=False) -> str:
    """The caller checks the active owner and verifies every cached file before entry."""
    try:
        if (job.get("status", "completed") != "completed" or job["kind"] not in ("image", "video")
                or str(UUID(job["id"])) != job["id"] or not files or job["count"] != len(files)
                or any(not p.is_file() or not p.stat().st_size for p in files)):
            return "failed"

        def call(*args, **kwargs):
            return _invoke(cli, env, *args, **kwargs)

        return _recover(call, job, files, manual)
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    except (KeyError, TypeError, ValueError, AttributeError):
        return "failed"
