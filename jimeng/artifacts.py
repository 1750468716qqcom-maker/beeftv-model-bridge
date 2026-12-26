"""Keep verified personal canvas results across restarts. Only download existing resources."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import uuid

from dreamina import DATA, Problem, binding, call, digest


MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "mp4": "video/mp4"}
# The bridge has one serving process. Fixed stripes bound lock storage as the library grows.
_LOCKS = [threading.Lock() for _ in range(64)]
_TRANSIENT = {"cli_interrupted", "network_timeout", "jimeng_7", "jimeng_8",
              "jimeng_40008", "jimeng_408", "jimeng_429", "jimeng_500", "jimeng_502",
              "jimeng_503", "jimeng_504", "download_incomplete"}


def _check_path(path, directory=False):
    """Never follow a redirected directory, hard-linked media or a Windows junction."""
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    reparse = getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    expected = stat.S_ISDIR(entry.st_mode) if directory else stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1
    if reparse or not expected:
        raise Problem("成品目录或文件已被重定向，请检查本机存储。", 403, "unsafe_artifact_path")
    return entry


def folder(job) -> Path:
    owner = binding().get("owner")
    if (not isinstance(owner, str) or not re.fullmatch("[a-f0-9]{64}", owner)
            or job.get("owner", owner) != owner):
        raise Problem("请切换到生成该成品的即梦账号。", 403, "account_changed")
    job_id = job.get("id")
    try:
        if not isinstance(job_id, str) or str(uuid.UUID(job_id)) != job_id:
            raise ValueError
    except ValueError:
        raise Problem("成品任务编号无效。", 400, "invalid_job") from None
    path = DATA
    _check_path(path, directory=True)
    for component in ("artifacts", owner, job_id):
        path = path / component
        _check_path(path, directory=True)
    return path


def _target(job, index):
    resources = job.get("resources")
    if (job.get("status") != "completed" or job.get("kind") not in ("image", "video")
            or not isinstance(resources, list) or job.get("count") != len(resources)
            or type(index) is not int or not 0 <= index < len(resources)):
        raise Problem("产物尚未就绪。", 409, "not_ready")
    resource = resources[index]
    for value in (resource, job.get("project")):
        if not isinstance(value, str) or not value.strip() or value.startswith("-") or "\0" in value:
            raise Problem("成品资源编号无效。", 400, "invalid_resource")
    return folder(job) / f"{index + 1:02d}-{digest(resource.encode())[:24]}"


def _boxes(stream, offset, end):
    """Read box boundaries without scanning the encoded movie data."""
    while offset < end:
        stream.seek(offset)
        header = stream.read(8)
        if len(header) != 8 or end - offset < 8:
            raise ValueError("Missing box header")
        length = int.from_bytes(header[:4], "big")
        box = header[4:]
        header_size = 8
        if length == 1:
            length = int.from_bytes(stream.read(8), "big")
            header_size = 16
        elif length == 0:
            length = end - offset
        if length < header_size or length > end - offset:
            raise ValueError("Invalid box length")
        yield box, offset + header_size, offset + length
        offset += length


def _complete_mp4(stream, size):
    required = {b"ftyp", b"moov", b"mdat"}
    try:
        for box, start, end in _boxes(stream, 0, size):
            if end > start:
                required.discard(box)
    except ValueError:
        return False
    return not required


def audio_track(job, index=0):
    """Only report absence when each track has a readable media handler."""
    try:
        found = cached(job, index)
        if not found or found[1] != "video/mp4":
            return None
        path = found[0]
        with path.open("rb") as stream:
            def children(parents, name):
                return [(a, b) for start, end in parents
                        for box, a, b in _boxes(stream, start, end) if box == name]

            movies = children([(0, path.stat().st_size)], b"moov")
            tracks = children(movies, b"trak")
            handlers = set()
            for track in tracks:
                offsets = children(children([track], b"mdia"), b"hdlr")
                if len(offsets) != 1 or offsets[0][1] - offsets[0][0] < 12:
                    return None
                stream.seek(offsets[0][0] + 8)
                handlers.add(stream.read(4))
            if b"vide" in handlers:
                return b"soun" in handlers
    except (Problem, OSError, ValueError, KeyError):
        return None


def sound_check(job, index=0):
    """Check the original download, including audio samples when FFmpeg is installed."""
    present = audio_track(job, index)
    if present is not True:
        return "missing" if present is False else "unknown"
    executable = shutil.which("ffmpeg")
    if not executable:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
            executable = get_ffmpeg_exe()
        except (ImportError, RuntimeError, OSError):
            return "track"
    path = _target(job, index).with_suffix(".mp4")
    try:
        result = subprocess.run(
            [executable, "-nostdin", "-hide_banner", "-v", "info", "-protocol_whitelist", "file",
             "-f", "mov", "-i", str(path), "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        match = re.search(rb"max_volume:\s*(-?\d+(?:\.\d+)?) dB", result.stderr)
        if result.returncode or not match:
            return "unknown"
        return "audible" if float(match[1]) > -55 else "quiet"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _format(stream, size, kind):
    start = stream.read(32)
    if kind == "video":
        if _complete_mp4(stream, size):
            return "mp4"
    elif start.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and size >= 57:
        stream.seek(-12, os.SEEK_END)
        if stream.read(12) == b"\0\0\0\0IEND\xaeB\x60\x82":
            return "png"
    elif start.startswith(b"\xff\xd8\xff") and size >= 16:
        stream.seek(-2, os.SEEK_END)
        if stream.read(2) == b"\xff\xd9":
            return "jpg"
    elif start[:4] == b"RIFF" and start[8:12] == b"WEBP" and size >= 20:
        if (int.from_bytes(start[4:8], "little") == size - 8 and start[12:16] in (b"VP8 ", b"VP8L", b"VP8X")
                and 0 < int.from_bytes(start[16:20], "little") <= size - 20):
            return "webp"
    raise Problem("即梦成品文件不完整，请重新取回原任务。", 502, "download_incomplete")


def _inspect(path, kind, expected_size=None):
    info = _check_path(path)
    if not info or not info.st_size or (expected_size is not None and info.st_size != expected_size):
        raise Problem("即梦成品大小不匹配，请重新取回原任务。", 502, "download_incomplete")
    with path.open("rb") as stream:
        extension = _format(stream, info.st_size, kind)
        stream.seek(0)
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"ext": extension, "size": info.st_size, "sha256": checksum}


def cached(job, index) -> tuple[Path, str] | None:
    """Only inspect local files. Missing or damaged results can be fetched by the original ID."""
    if job.get("status") != "completed":
        return None
    target = _target(job, index)
    stamp = target.with_suffix(".json")
    try:
        info = _check_path(stamp)
        if not info or info.st_size > 1024:
            return None
        saved = json.loads(stamp.read_bytes())
        if not isinstance(saved, dict) or not isinstance(saved.get("ext"), str) or saved["ext"] not in MIME:
            return None
        path = target.with_suffix("." + saved["ext"])
        if _inspect(path, job["kind"], saved.get("size")) == saved:
            return path, MIME[saved["ext"]]
    except Problem as exc:
        if exc.error["code"] != "download_incomplete":
            raise
    except (ValueError, FileNotFoundError):
        pass
    return None


def _download(job, index, target, profile, timeout):
    with TemporaryDirectory(dir=target.parent) as temporary:
        path = Path(temporary) / ("result.mp4" if job["kind"] == "video" else "result.png")
        result = call("resource", "download", job["resources"][index], "--project-id", job["project"],
                      "--output", path, timeout=timeout, profile=profile)
        expected = result.get("sizeBytes")
        metadata = _inspect(path, job["kind"], int(expected) if str(expected).isdecimal() else None)
        if folder(job) != target.parent:
            raise Problem("取回期间即梦账号已切换。", 403, "account_changed")
        final = target.with_suffix("." + metadata["ext"])
        stamp = target.with_suffix(".json")
        _check_path(final)
        _check_path(stamp)
        pending = Path(temporary) / "verified.json"
        pending.write_text(json.dumps(metadata), encoding="ascii")
        # Publish the checksum first. Readers only accept the matching file, even after a crash.
        pending.replace(stamp)
        path.replace(final)
        return final, MIME[metadata["ext"]]


def fetch(job, index) -> tuple[Path, str]:
    """Retrieve a completed result without submitting, confirming or polling a generation."""
    target = _target(job, index)
    with _LOCKS[hash(target) % len(_LOCKS)]:
        hit = cached(job, index)
        if hit:
            return hit
        account = binding()
        if account.get("owner") != target.parent.parent.name:
            raise Problem("请核对当前即梦账号。", 403, "account_changed")
        target.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + 110
        for delay in (0.5, 1.5, None):
            if folder(job) != target.parent:
                raise Problem("取回期间即梦账号已切换。", 403, "account_changed")
            try:
                return _download(job, index, target, account["profile"], max(1, deadline - time.monotonic()))
            except Problem as exc:
                if (delay is None or exc.error.get("requires_login") or exc.error["code"] not in _TRANSIENT
                        or time.monotonic() + delay >= deadline):
                    raise
                time.sleep(delay)
