"""Read-only upstream reconciliation and restart-safe delivery to BeefTV."""
from contextlib import asynccontextmanager
import threading
import time

import artifacts
from dreamina import DATA, Problem, binding
from jobs import ACTIVE, load, poll, read_job, record, record_lock


def outputs(job):
    if job["status"] == "completed":
        return job
    partial = job.get("partial") or []
    if partial:
        return dict(job, status="completed", count=len(partial), resources=partial)
    return None


def update(job, **changes):
    with record_lock:
        current = read_job(job["id"])
        record(current, **changes)
        return current


def delivered(job_id, index):
    with record_lock:
        job = read_job(job_id)
        if "delivery" in job and index not in job["delivery"]:
            record(job, delivery=sorted([*job["delivery"], index]))


def observe(job, wait=False):
    """Poll one original submission. A transport error cannot decide its outcome."""
    if job["status"] not in ACTIVE:
        return job
    try:
        result = poll(dict(job), wait)
    except Problem as exc:
        if exc.error.get("code") in ("account_changed", "space_mismatch") or exc.error.get("requires_login"):
            raise
        return job
    with record_lock:
        current = read_job(job["id"])
        if current["status"] not in ACTIVE:
            return current
        if result["status"] in ("failed", "completed"):
            record(current, **result, finishedAt=int(time.time()))
            return current
        if result["status"] == "in_progress" and current["status"] != "in_progress":
            record(current, status="in_progress")
        return current


class Retrieval:
    """Resume accepted work after restarts. The worker has no submit or charge path."""

    def __init__(self):
        self.reconnect = None
        self.wake = threading.Event()
        self.scanning = threading.Lock()
        self.due = {}
        self.requested = set()
        self.lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(self, app):
        stop = threading.Event()
        worker = threading.Thread(target=self.run, args=(stop,), daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            self.wake.set()
            worker.join(timeout=1)

    def request(self, job_id):
        with self.lock:
            self.requested.add(job_id)
        self.wake.set()

    def run(self, stop):
        while not stop.is_set():
            self.wake.wait(15)
            self.wake.clear()
            if stop.is_set():
                return
            try:
                self.scan(stop)
            except (OSError, ValueError, Problem):
                # A temporarily inaccessible state directory is retried on the next pass.
                continue

    def scan(self, stop):
        if not binding().get("owner"):
            return
        with self.scanning:
            with self.lock:
                manual = self.requested
                self.requested = set()
            paths = sorted((DATA / "tasks").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            paths.sort(key=lambda p: p.stem not in manual)
            for path in paths:
                if stop.is_set():
                    return
                job_id = path.stem
                force = job_id in manual
                now = time.monotonic()
                try:
                    brief = load(path)
                    if not force and now < self.due.get(job_id, 0):
                        # A foreground poll may have completed the job since the last scan.
                        if not outputs(brief) or brief.get("saved") or brief.get("downloadPending"):
                            continue
                    if not force and brief.get("status") not in ACTIVE:
                        if not outputs(brief) or (not brief.get("downloadPending")
                                                  and brief.get("restored") in ("bound", "detached", "saved")):
                            continue
                    job = read_job(job_id)
                    delay = self.process(job, force)
                except (Problem, ValueError, KeyError, TypeError, OSError, AttributeError):
                    delay = 60
                self.due[job_id] = time.monotonic() + delay

    def process(self, job, manual=False):
        job = observe(job)
        if job["status"] in ACTIVE:
            age = time.time() - job["created"]
            return 15 if age < 1800 else 180 if age < 86400 else 1800
        ready = outputs(job)
        if not ready:
            return 300
        try:
            files = [artifacts.fetch(ready, index)[0] for index in range(ready["count"])]
        except (Problem, OSError):
            if not job.get("downloadPending"):
                update(job, downloadPending=True)
            return 60
        if not job.get("saved") or job.get("downloadPending"):
            job = update(job, saved=len(files), downloadPending=False)
        restored = "saved"
        if self.reconnect and job["status"] == "completed":
            job = read_job(job["id"])
            try:
                restored = self.reconnect(job, files, manual=manual)
            except Exception:
                # BeefTV may still be starting. The local output is already safe.
                restored = "unavailable"
        if job.get("restored") != restored:
            update(job, restored=restored)
        if restored in ("running", "requested"):
            return 20
        return 120 if time.time() - job["created"] < 86400 else 1800
