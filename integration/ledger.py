"""Per-canvas generation history. Retain only billing fields, never media or prompt text."""
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time

import httpx

from .recovery import _invoke


def timestamp(text):
    try:
        return datetime.fromisoformat(text).timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0


def number(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
        if math.isfinite(n) and n >= 0:
            return n
    except (ValueError, TypeError):
        pass
    return None


def identity(text):
    return sha256(str(text).encode()).hexdigest()


def task_list(cli, env, canvas):
    def read(**extra):
        data = _invoke(cli, env, "business", "call", "--tool", "business_get_tasks",
                       params={"query": {"projectId": canvas, "pageSize": "100", **extra}})
        if not isinstance(data, list):
            raise ValueError("Task list unavailable")
        return [t for t in data if t.get("projectId") == canvas]

    items = read()
    limited = len(items) >= 100
    # The desktop list ignores offsets. On large projects only look up missing
    # IDs in the local read-only index. Fetch their records via the normal API.
    if limited and env.get("BEEFTV_DATA_DIR"):
        path = Path(env["BEEFTV_DATA_DIR"]).resolve() / "open_ai_canvas.db"
        try:
            seen = {t["id"] for t in items}
            db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
            try:
                ids = [row[0] for row in db.execute(
                    "SELECT id FROM tasks WHERE project_id=? AND type IN ('canvas_image','canvas_video')",
                    (canvas,)) if row[0] not in seen]
            finally:
                db.close()
            for offset in range(0, len(ids), 40):
                items.extend(read(ids=",".join(ids[offset:offset + 40])))
            limited = bool(set(ids).difference(t["id"] for t in items))
        except (sqlite3.Error, OSError, ValueError, subprocess.SubprocessError):
            limited = True
    return [t for t in items if t.get("type") in ("canvas_image", "canvas_video")], limited


def task_row(task, jobs):
    detail = task.get("failureDiagnostics") or {}
    params = detail.get("input") or {}
    route = task.get("model") or ""
    model = route.split("::")[-1] or params.get("model") or ""
    kind = task["type"].removeprefix("canvas_")
    request = task.get("providerRequestId") or ""
    job = jobs.get(request)
    if route.startswith("jimeng-local::") or job:
        supplier = "即梦"
    elif route.startswith("apijd-") or str(params.get("protocol", "")).startswith("custom-apijd-"):
        supplier = "APIJD"
    else:
        supplier = "其他"
    status = task.get("status")
    if status == "succeeded" and (task.get("outcome") or {}).get("phase") == "retrievable":
        status = "retrievable"
    outputs = task.get("outputs") or []
    count = len({x.get("materializedAssetId") or x.get("resourceId") or x.get("outputIndex", i)
                 for i, x in enumerate(outputs)})
    identity_key = request if request and supplier != "其他" else task["id"]
    row = {"id": identity(supplier + "/" + kind + "/" + identity_key),
           "time": task.get("createdAt"), "kind": kind, "status": status, "model": model,
           "supplier": supplier, "qty": count if status == "succeeded" else 0,
           "count": int(number(params.get("count")) or count or 1),
           "resolution": params.get("quality") or params.get("resolution"),
           "seconds": number(params.get("durationSeconds") or params.get("duration")),
           "images": int(number(params.get("imageCount")) or 0),
           "videos": int(number(params.get("videoCount")) or 0),
           "audios": int(number(params.get("audioCount")) or 0),
           "attempts": int(number(task.get("attempts")) or 1), "source": "unknown"}
    if supplier == "即梦" and job and model == job["model"]:
        row.update(seconds=job.get("seconds"), resolution=job.get("size"))
        if job.get("status") == "completed" and number(job.get("quoted")) is not None:
            row.update(amount=job["quoted"], source=job.get("evidence","quote"))
        elif job.get("status") == "blocked":
            row.update(amount=0, source="stopped")
        elif job.get("quoted") is not None:
            row["held"] = job["quoted"]
    if (task.get("outcome") or {}).get("reason") == "not_charged" and row["source"]=="unknown":
        row.update(amount=0, source="stopped")
    return row


def jimeng_jobs(folder, owner, balance):
    if not owner:
        return {}
    tasks = []
    for file in (folder / "tasks").glob("*.json"):
        try:
            job = json.loads(file.read_bytes())
            if job.get("owner") == owner and job.get("id") and job.get("model") and job.get("created"):
                tasks.append(job)
        except (OSError, ValueError, AttributeError):
            continue
    tasks.sort(key=lambda j: j["created"])
    blocked = [job for job in tasks if job.get("status") in ("blocked", "preparing")]
    tasks = [job for job in tasks if job.get("status") not in ("blocked", "preparing")]
    for pos, job in enumerate(tasks):
        after = tasks[pos+1].get("before") if pos+1 < len(tasks) else balance
        before = job.get("before")
        if (job.get("status") == "completed" and type(before) is int and type(after) is int
                and after <= before and before - after == job.get("quoted")):
            job["evidence"] = "balance"
    return {job["id"]:job for job in tasks + blocked}


def token_logs(keys, kinds):
    entries = []
    with httpx.Client(base_url="https://ai.njdcn.com", timeout=10, follow_redirects=False) as client:
        response = client.get("/api/status").raise_for_status().json()
        site = response["data"]
        unit = number(site.get("quota_per_unit"))
        if not unit or site.get("quota_display_type")!="USD":
            return [],False
        ok = True
        seen = set()
        for kind in kinds:
            key = keys.get(kind)
            if not key:
                ok = False
                continue
            if key in seen:
                continue
            seen.add(key)
            try:
                reply = client.get("/api/log/token",headers={"Authorization":"Bearer "+key})
                payload = reply.raise_for_status().json()
                if not payload.get("success") or not isinstance(payload.get("data"),list):
                    ok = False
                    continue
                for item in payload["data"]:
                    if item.get("type") != 2 or number(item.get("quota")) is None:
                        continue
                    try:
                        details=json.loads(item.get("other") or "{}")
                        if not isinstance(details,dict):
                            details={}
                    except (ValueError,TypeError):
                        details={}
                    request_id = item.get("request_id") or ""
                    if not request_id:
                        continue
                    entries.append({"key":identity(request_id),"model":item.get("model_name"),
                                    "time":number(item.get("created_at")) or 0,
                                    "amount":round(number(item["quota"])/unit,8),
                                    "qty":number(details.get("image_count")),
                                    "refs":{v for v in (request_id, item.get("upstream_request_id"),
                                              details.get("task_id"),details.get("taskId")) if isinstance(v,str) and v}})
            except (httpx.HTTPError,ValueError,KeyError,TypeError):
                ok=False
    return entries,ok


def reconcile_api(row, task, logs, used):
    """Match by request ID first. Legacy synchronous image calls lack it.
    Report their timestamp correlation explicitly and consume each log only once.
    """
    request = task.get("providerRequestId")
    possible = [entry for entry in logs if entry["model"] == row["model"] and entry["key"] not in used]
    direct = [entry for entry in possible if request and request in entry["refs"]]
    if len(direct)==1:
        hit = direct[0]
        source = "receipt"
    else:
        if row["kind"]!="image" or row["status"]!="succeeded" or not row["qty"]:
            return
        calls = [r for r in (task.get("failureDiagnostics") or {}).get("requests",[])
                 if r.get("method")=="POST" and r.get("httpStatus")==200]
        if len(calls)!=1:
            return
        end = timestamp(calls[0].get("startedAt")) + (number(calls[0].get("durationMs")) or 0)/1000
        close = [entry for entry in possible if entry["qty"] == row["qty"] and abs(entry["time"]-end)<=0.8]
        if not close or len({item["amount"] for item in close})>1:
            return
        hit = min(close,key=lambda item:abs(item["time"]-end))
        source = "correlated"
    used.add(hit["key"])
    row.update(amount=hit["amount"],source=source,receipt=hit["key"])


class CanvasLedger:
    def __init__(self, cli, env, folder, apijd_keys=None, member=None):
        self.cli, self.env, self.folder = cli,env,folder
        self.apijd_keys = apijd_keys
        self.member = member
        self.lock = threading.Lock()
        self.cache = {}

    def report(self, canvas, force=False):
        if not isinstance(canvas,str) or not re.fullmatch(r"[a-zA-Z0-9_.:~-]{1,168}",canvas):
            raise ValueError("Invalid canvas")
        with self.lock:
            now = time.monotonic()
            saved = self.cache.get(canvas)
            if not force and saved and now-saved[0]<18:
                return saved[1]
            tasks, limited = task_list(self.cli,self.env,canvas)
            jobs = {}
            if self.member:
                try:
                    folder,owner,balance = self.member()
                    jobs = jimeng_jobs(folder,owner,balance)
                except Exception:
                    # Offline login must not hide the other provider's fees.
                    jobs = {}
            rows = {}
            for task in tasks:
                row = task_row(task,jobs)
                old=rows.get(row["id"])
                if not old or (row["status"]=="succeeded" and old[0]["status"]!="succeeded"):
                    rows[row["id"]]=(row,task)
            kinds = {row["kind"] for row,_ in rows.values() if row["supplier"]=="APIJD"}
            logs, ok = [], not kinds
            if self.apijd_keys and kinds:
                try:
                    logs,ok=token_logs(self.apijd_keys(),kinds)
                except (OSError,ValueError,KeyError,TypeError,httpx.HTTPError):
                    ok=False
            data = self.save(canvas,rows,logs)
            result = {"rows":data,"limited":limited,"logsAvailable":ok,"updated":int(time.time())}
            self.cache[canvas]=(now,result)
            return result

    def save(self,canvas,rows,logs):
        self.folder.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.folder/"canvas-costs.db",timeout=8)
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS fees (canvas TEXT, job TEXT, receipt TEXT UNIQUE, data TEXT, PRIMARY KEY(canvas,job))")
                previous = {job:json.loads(data) for job,data in db.execute(
                    "SELECT job,data FROM fees WHERE canvas=?",(canvas,))}
                used={r[0] for r in db.execute("SELECT receipt FROM fees WHERE receipt IS NOT NULL")}
                for key,(row,task) in rows.items():
                    old=previous.get(key,{})
                    if old.get("receipt") and row["supplier"]=="APIJD":
                        row.update({k:old[k] for k in ("receipt","amount","source")})
                    elif row["supplier"]=="APIJD":
                        reconcile_api(row,task,logs,used)
                    elif row["supplier"]=="即梦" and old.get("source")=="balance" and row["source"] in ("quote","unknown"):
                        row.update(source="balance",amount=old["amount"])
                    elif row["supplier"]=="即梦" and old.get("source")=="quote" and row["source"]=="unknown":
                        row.update(source="quote",amount=old["amount"])
                    db.execute("INSERT INTO fees VALUES (?,?,?,?) ON CONFLICT(canvas,job) DO UPDATE SET receipt=excluded.receipt,data=excluded.data",
                               (canvas,key,row.get("receipt"),json.dumps(row,ensure_ascii=False)))
                    previous[key]=row
                return sorted(previous.values(),key=lambda row:row.get("time") or "",reverse=True)
        finally:
            db.close()
