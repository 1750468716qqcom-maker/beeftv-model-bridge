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
                 "seedance_2.5", "seedance_2.6_flash", "seedance_pro_fast",
                 "dreamina_vidu_q3", "dreamina_vidu_q4", "dreamina_happywan",
                 "dreamina_unpriced", "unpriced"):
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
            if name == "seedance_pro_fast":
                cap["resolutions"] = ["720P", "1080P"]
                cap["duration"]["min"] = 5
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
        if video and name != "dreamina_vidu_q3":
            mixed = modes[-1]["references"]
            counts = {"image": 30, "video": 10, "audio": 10}
            if name == "dreamina_vidu_q4":
                counts = {"image": 12, "audio": 3}
                mixed.update(max=15, requireAnyOfTypes=["image"])
            elif name == "dreamina_happywan":
                cap["references"]["maxImages"] = 50
                counts["image"] = 50
                mixed.update(max=70, requireAnyOfTypes=["image", "video"])
            else:
                mixed.update(requireAnyOfTypes=["image", "video", "audio"])
            mixed["types"] = [{"mediaType": kind, "min": 0, "max": count} for kind, count in counts.items()]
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
            expected = ["canvas.read", "ui.slot"]
            if saved:
                expected.append("canvas.write")
            self.assertEqual(manifest["beeftv"]["permissions"], expected)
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

    def test_mixed_limits_come_from_model_and_bridge(self):
        profiles, specs = example_models()
        specs["dreamina_happywan"]["modes"][-1]["references"]["max"] = 90
        specs["seedance_2.5"]["modes"][-1]["references"]["types"][1]["min"] = 2
        package = build(self.target, profiles, specs, {})
        source = (package / "client.js").read_text(encoding="utf8")
        rates, _ = json.JSONDecoder().raw_decode(source.removeprefix("const rates = "))
        mixed = rates["dreamina_happywan"]["modes"]["m2v"]
        self.assertEqual(mixed["maxTotal"], 70)
        self.assertEqual(mixed["maxImages"], 50)
        self.assertEqual(mixed["minImages"], 0)
        self.assertEqual(mixed["requireAnyOfTypes"], ["image", "video"])
        self.assertEqual(rates["seedance_2.5"]["modes"]["m2v"]["minVideos"], 2)
        self.assertEqual(rates["dreamina_vidu_q4"]["modes"]["m2v"]["maxVideos"], 0)

    @unittest.skipUnless(shutil.which("node"), "Node.js is optional")
    def test_client(self):
        package = build(self.target, *example_models(), station_rates())
        subprocess.run(["node", str(Path(__file__).with_name("pricing.mjs")),
                        str(package / "client.js")], check=True, timeout=20)
