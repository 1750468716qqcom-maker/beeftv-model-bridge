"""Make the public Windows ZIP from an explicit list of runtime files."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
NAME = "beeftv-model-bridge"
FILES = (
    "README.md", "VERSION", "requirements.txt", "main.py", "start.cmd", "configure.cmd", "update.cmd",
    "scripts/bootstrap.py", "scripts/update.py", "integration/beeftv.py", "integration/local.py",
    "integration/recovery.py", "integration/ledger.py", "integration/assistant.py", "pricing/ledger.js",
    "jimeng/artifacts.py", "jimeng/retrieval.py", "jimeng/specs.py",
    "jimeng/api.py", "jimeng/bridge.py", "jimeng/catalog.py", "jimeng/dreamina.py", "jimeng/jobs.py",
    "jimeng/panel.html", "jimeng/member.py", "apijd/apijd_config.py", "apijd/audio_providers.py", "apijd/image_wire.py",
    "apijd/jd_quote.py", "apijd/menu.py", "apijd/mj.py", "apijd/rates.py", "apijd/station.py",
    "apijd/supported.py", "apijd/sync.py", "apijd/video_caps.py", "apijd/video_wire.py",
    "pricing/__init__.py", "pricing/build.py", "pricing/display.js", "pricing/jimeng-rates.json",
    "pricing/prices.js", "pricing/account.js", "pricing/retry.js", "pricing/video-result.js",
    "pricing/replan.js", "assistant/AGENTS.md", "assistant/prompts/fangpai.md", "assistant/prompts/replan.md",
)


def package(folder):
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / (NAME + ".zip")
    with TemporaryDirectory(dir=folder) as tmp:
        staging = Path(tmp) / output.name
        with ZipFile(staging, "x") as archive:
            for relative in sorted(FILES):
                path = ROOT / relative
                if path.resolve() != path or not path.is_file():
                    raise ValueError("Missing or redirected file " + relative)
                content = path.read_text(encoding="utf-8")
                if relative.endswith(".cmd"):
                    content = content.replace(chr(10), chr(13) + chr(10))
                entry = ZipInfo(NAME + "/" + relative, date_time=(2026, 1, 1, 0, 0, 0))
                entry.create_system = 0
                archive.writestr(entry, content.encode("utf-8"), compress_type=ZIP_DEFLATED)
        staging.replace(output)
    return output


if __name__ == "__main__":
    print(package(ROOT / "dist"))
