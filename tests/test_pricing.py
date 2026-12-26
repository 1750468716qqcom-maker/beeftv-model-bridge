"""Exercise the generated package with synthetic profiles and no services."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from pricing.build import build


def example_models():
    profiles = {}
    specs = {}
    for name in ("seedream_5.5", "seedream_5.0_pro", "jm_image_model_yc_mj82",
                 "seedance_2.5", "dreamina_vidu_q3", "dreamina_vidu_q4", "unpriced"):
        video = name.startswith(("seedance", "dreamina"))
        kind = "video" if video else "image"
        modes = []
        if video:
            cap = {
                "resolutions": ["480P", "720P", "1080P", "4K"],
                "defaultResolution": "720P",
                "ratios": ["16:9", "9:16"],
                "duration": {"min": 4, "max": 30, "step": 1, "default": 5},
            }
            if name != "dreamina_vidu_q4":
                modes.append({"name": "t2v"})
            references = [("first_last_frame", 2, 2), ("first_last_frame", 1, 1), ("m2v", 1, 50)]
        else:
            cap = {
                "quality": {"values": ["1.5K", "2K", "3K", "4K"], "default": "2K"},
                "size": {"values": ["1:1", "9:16"]},
                "maxOutputs": 8,
            }
            if name.startswith("jm_image_model"):
                cap.update(fixedOutputs=4, maxOutputs=4)
            modes.append({"name": "t2i", "imageSize": {"custom": {"max_aspect_ratio": 3}}})
            references = [("i2i", 1, 10)]
        cap["references"] = {"maxImages": 30}
        for mode, minimum, maximum in references:
            modes.append({"name": mode, "references": {
                "min": minimum, "max": maximum,
                "types": [{"mediaType": "image", "min": minimum, "max": maximum}],
            }})
        profiles[name] = {"model": name, "capability": kind, "capabilityConfig": {kind: cap},
                          "description": "excluded-field", "displayName": "excluded-field"}
        specs[name] = {"type": kind, "modes": modes, "displayName": name}
    return profiles, specs


def station_rates():
    return {
        "clip": {"kind": "video", "channel": "station", "unit": "秒",
                 "extra": "excluded-field", "tiers": [
                     {"resolution": "720p", "price": 0.50, "combineVideo": True},
                     {"resolution": "1080p", "price": 1.25, "unused": "excluded-field"},
                 ]},
        "image": {"kind": "image", "channel": "station", "unit": "张",
                  "freeImages": 1, "extraImageCny": 0.1, "tiers": [{"price": 0.2}]},
        "unspecified": {"kind": "image", "channel": "station", "unit": "次", "tiers": []},
    }


class PricingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.target = Path(self.directory.name) / "pricing"

    def test_standalone_and_combined_builds(self):
        profiles, specs = example_models()
        for saved, official, api in [
            ({}, {}, {}), ({}, {}, station_rates()), (profiles, {}, {}),
            (profiles, specs, {}), (profiles, specs, station_rates()),
        ]:
            package = build(self.target, saved, official, api)
            self.assertEqual(package, self.target / "beeftv-plugin-canvas-costs")
            self.assertEqual({p.name for p in package.iterdir()}, {"package.json", "client.js"})
            manifest = json.loads((package / "package.json").read_text("utf8"))
            self.assertEqual(manifest["beeftv"]["permissions"], ["canvas.read", "ui.slot"])
            client = (package / manifest["beeftv"]["client"]).read_text("utf8")
            self.assertNotIn("excluded-field", client)
            self.assertNotIn(str(self.target), client)
            rates, _ = json.JSONDecoder().raw_decode(client.removeprefix("const rates = "))
            self.assertEqual(set(rates), saved.keys() | api.keys())
            if saved:
                self.assertEqual(rates["unpriced"]["units"], {})
                self.assertNotIn("t2i/2k", rates["seedream_5.0_pro"]["units"])

    def test_rejected_build_preserves_previous_client(self):
        pkg = build(self.target, {}, {}, station_rates())
        previous = (pkg / "client.js").read_bytes()
        profiles, specs = example_models()
        with self.assertRaises(ValueError):
            build(self.target, profiles, specs, {"seedance_2.5": station_rates()["clip"]})
        self.assertEqual((pkg / "client.js").read_bytes(), previous)

    @unittest.skipUnless(shutil.which("node"), "Node.js is optional")
    def test_client(self):
        package = build(self.target, *example_models(), station_rates())
        subprocess.run(["node", str(Path(__file__).with_name("pricing.mjs")),
                        str(package / "client.js")], check=True, timeout=20)
