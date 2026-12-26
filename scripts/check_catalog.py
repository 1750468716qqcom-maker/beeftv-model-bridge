"""Compare known adapters to APIJD's public catalog. Never request account access."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apijd"))
from supported import SUPPORTED
from sync import _fetch, _select, config, menu


def check():
    _, definitions, tariffs, ratios = _fetch({})
    if not definitions or not tariffs:
        raise RuntimeError("Empty public APIJD catalog")
    candidates = {}
    for kind, group in config.GROUPS.items():
        announced = {key for key, item in tariffs.items() if group in item.get("enable_groups", [])}
        candidates[kind] = sorted(announced & SUPPORTED[kind])
        additions = announced - SUPPORTED[kind]
        print(kind, len(candidates[kind]), "known tariffs,", len(additions), "other entries")
        if not candidates[kind]:
            raise RuntimeError("No known tariffs available for " + kind)
    catalog, skipped = _select(candidates, definitions, tariffs, ratios)
    if skipped:
        raise RuntimeError("Review known models with changed API or pricing: " + ", ".join(sorted(skipped)))
    with config.preview(catalog):
        for channel in menu.channels():
            print(channel["id"], len(channel["models"]))
        menu.manifest()


if __name__ == "__main__":
    check()
