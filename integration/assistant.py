"""Install scoped BeefTV assistant preferences without overwriting personal prompts."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import psutil


SOURCE = Path(__file__).resolve().parents[1] / "assistant"
START = b"<!-- beeftv-model-bridge "
END = b"<!-- /beeftv-model-bridge -->"


def workspace_folder(client):
    supplied = client.get("BEEFTV_DATA_DIR") or os.getenv("BEEFTV_DATA_DIR")
    candidates = set()
    if supplied:
        candidates.add(Path(supplied).resolve())
    else:
        for process in psutil.process_iter(["name"]):
            if str(process.info["name"]).lower() != "beeftv.exe":
                continue
            try:
                args = process.cmdline()
                for index, arg in enumerate(args):
                    if arg.startswith("--data-dir="):
                        candidates.add(Path(arg.split("=", 1)[1]).resolve())
                    if arg == "--data-dir" and index + 1 < len(args):
                        candidates.add(Path(args[index + 1]).resolve())
            except (OSError, psutil.Error):
                continue
    if len(candidates) == 1:
        folder = candidates.pop()
        if (folder / "open_ai_canvas.db").is_file():
            return folder


def managed(previous, content, prompt):
    """Return None for an unrelated slash command or a customized block."""
    if previous == content:
        previous = b""
    if START in previous or END in previous:
        before, _, rest = previous.partition(START)
        header, sep, rest = rest.partition(b" -->\n")
        body, close, after = rest.partition(END)
        if (not sep or not close or START in after or END in after
                or header != sha256(body).hexdigest().encode()):
            return None
    elif prompt and previous:
        return None
    else:
        before = previous + (b"\n\n" if previous else b"")
        after = b"\n"
    # Slash command YAML needs to remain at byte zero.
    if prompt:
        return content
    body = content.rstrip() + b"\n"
    return before + START + sha256(body).hexdigest().encode() + b" -->\n" + body + END + after


def install_assistant(folder):
    root = folder.resolve() / "assistant"
    complete = True
    for name in ("AGENTS.md", "prompts/fangpai.md", "prompts/replan.md"):
        target = root / name
        if target.resolve() != target:
            return False
        previous = target.read_bytes() if target.exists() else b""
        data = managed(previous, (SOURCE / name).read_bytes(), name.startswith("prompts/"))
        if data is None or len(data) > 16384:
            complete = False
            continue
        if previous == data:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(data)
        try:
            if (target.read_bytes() if target.exists() else b"") != previous:
                complete = False
                continue
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    return complete
