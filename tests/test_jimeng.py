"""Offline tests for the Jimeng bridge. No CLI command or generation runs here."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient


MODULE_DIR = Path(__file__).resolve().parents[1] / "jimeng"


def mode(name, minimum=0, maximum=0):
    video = name in {"t2v", "first_last_frame", "m2v"}
    levels = ["720p", "1080p", "2K", "4K"] if video else ["1.5K", "2K", "3K"]
    flags = [
        {"flag": "--ratio", "values": ["1:1", "16:9", "21:9"], "defaultValue": "1:1"},
        {"flag": "--resolution", "values": levels, "defaultValue": levels[0]},
        {"flag": "--prompt", "maxLength": 500},
        {"flag": "--count", "min": 1, "max": 1 if video else 4},
    ]
    if video:
        flags.append({"flag": "--duration", "min": 4, "max": 15, "step": 1})
    types = [{"mediaType": "image", "min": minimum, "max": maximum}] if maximum else []
    return {"name": name, "flags": flags,
            "references": {"min": minimum, "max": maximum, "types": types}}


def example_models(command, action, option, kind):
    if (command, action, option) != ("model", "ls", "--type"):
        raise AssertionError("Only model discovery is expected")
    if kind == "image":
        return {"items": [{"type": kind, "model": "sample_image", "displayName": "图片示例",
                           "modes": [mode("i2i", 1, 6), mode("t2i")]}]}
    return {"items": [
        {"type": kind, "model": "sample_video", "displayName": "视频示例", "modes": [
            mode("first_last_frame", 2, 2), mode("first_last_frame", 1, 1),
            mode("m2v", 1, 50), mode("t2v")]},
        {"type": kind, "model": "frame_only", "modes": [mode("first_last_frame", 1, 1)]},
        {"type": kind, "model": "unsupported", "modes": [mode("recreate")]},
        {"type": kind, "model": "incomplete", "modes": [{"name": "t2v", "flags": []}]},
    ]}


class JimengTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = cls.enterClassContext(tempfile.TemporaryDirectory())
        # Windows runners may spell the temporary folder with its 8.3 alias.
        cls.root = Path(directory).resolve()
        cls.enterClassContext(patch.dict(os.environ, BTV_BRIDGE_HOME=directory,
                                         DREAMINA_CLI=str(cls.root / "missing-cli.exe")))
        cls.enterClassContext(patch.object(sys, "path", [str(MODULE_DIR), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        for key in ("catalog", "dreamina", "jobs", "api", "bridge"):
            sys.modules.pop(key, None)
        cls.dreamina = importlib.import_module("dreamina")
        cls.catalog = importlib.import_module("catalog")
        cls.jobs = importlib.import_module("jobs")
        cls.api = importlib.import_module("api")
        cls.bridge = importlib.import_module("bridge")

    def setUp(self):
        self.enterContext(patch.object(self.dreamina, "_catalog_until", 0))
        self.enterContext(patch.object(self.dreamina, "call", side_effect=example_models))
        self.enterContext(patch.object(self.jobs, "call", side_effect=AssertionError("Unexpected CLI call")))
        self.enterContext(patch.object(self.jobs, "personal_space", side_effect=AssertionError("Unexpected account lookup")))

    def prepare(self, name, body, roles=()):
        kind = self.dreamina.models()[name]["type"]
        request = dict(model=name, prompt="白云", **body)
        refs = [self.dreamina.Reference(b"\x89PNG\r\n\x1a\n", role) for role in roles]
        self.api.beef_input(request, kind, refs)
        _, actual, _, args = self.dreamina.prepare(kind, request, refs)
        return actual, dict(zip(args[::2], args[1::2]))

    def test_catalog_uses_installed_models_without_prices(self):
        self.assertEqual(self.dreamina.DATA, self.root / "jimeng")
        self.assertEqual(Path(self.dreamina.CLI).parent, self.root)
        profiles, specs = self.catalog.discover()
        self.assertEqual(set(profiles), {"sample_image", "sample_video", "frame_only"})
        self.assertEqual(set(profiles), set(specs))
        self.assertEqual(profiles["sample_image"]["displayName"], "图片示例")
        self.assertEqual(profiles["sample_image"]["protocol"], "custom-jimeng-member-image")
        self.assertEqual(profiles["sample_video"]["protocol"], "custom-jimeng-member-video")
        image = profiles["sample_image"]["capabilityConfig"]["image"]
        self.assertEqual(image["size"]["parameter"], "aspect_ratio")
        self.assertEqual(image["references"]["maxImages"], 6)
        video = profiles["sample_video"]["capabilityConfig"]["video"]
        refs = video["operationReferences"]
        self.assertEqual(refs["image_to_video"]["maxImages"], 2)
        self.assertEqual(refs["reference_to_video"]["maxImages"], 50)
        self.assertEqual(refs["reference_to_video"]["minImages"], 1)
        self.assertEqual(profiles["frame_only"]["capabilityConfig"]["video"]["references"]["minImages"], 1)

    def test_video_profiles_distinguish_mixed_references_from_audio_alone(self):
        mixed = mode("m2v", 1, 12)
        refs = mixed["references"]
        refs["types"] = [{"mediaType": kind, "min": 0, "max": count}
                         for kind, count in [("image", 9), ("video", 3), ("audio", 3)]]
        model = {"type": "video", "model": "mixed", "modes": [mode("first_last_frame", 1, 1),
                                                              mode("t2v"), mixed]}
        refs["requireAnyOfTypes"] = ["image", "video"]
        profile = self.catalog.profile(model, {})
        self.assertEqual(profile["inputModalities"], ["text", "image", "video", "audio"])
        self.assertEqual(profile["referenceMediaTransport"], {k: "inline" for k in ("image", "video", "audio")})
        video = profile["capabilityConfig"]["video"]
        self.assertNotIn("audio_to_video", video["operations"])
        self.assertEqual(video["references"]["maxVideoBytes"], self.dreamina.MAX_VIDEO_BYTES)
        self.assertEqual(video["references"]["maxAudioBytes"], self.dreamina.MAX_AUDIO_BYTES)
        self.assertEqual(video["operationReferences"]["image_to_video"]["maxAudios"], 0)
        self.assertEqual(video["operationReferences"]["reference_to_video"],
                         {"minImages": 0, "maxImages": 9, "maxVideos": 3, "maxAudios": 3})
        self.assertIn("合计最多 12", profile["description"])

        refs["requireAnyOfTypes"].append("audio")
        video = self.catalog.profile(model, {})["capabilityConfig"]["video"]
        self.assertIn("audio_to_video", video["operations"])
        self.assertEqual(video["operationReferences"]["audio_to_video"],
                         {"minImages": 0, "maxImages": 0, "maxVideos": 0, "maxAudios": 3})
        refs["requireAnyOfTypes"] = ["image"]
        refs["types"].pop(1)
        profile = self.catalog.profile(model, {})
        self.assertNotIn("video", profile["inputModalities"])
        video = profile["capabilityConfig"]["video"]
        self.assertEqual(video["operationReferences"]["reference_to_video"]["minImages"], 1)

    def test_local_estimates_never_limit_available_models(self):
        path = self.dreamina.DATA / "prices.json"
        self.addCleanup(path.unlink, missing_ok=True)
        path.write_text(json.dumps({"items": {"sample_image": {"title": "本机估算"}}}), encoding="utf8")
        profiles, _ = self.catalog.discover()
        self.assertEqual(profiles["sample_image"]["displayName"], "本机估算")
        self.assertEqual(profiles["sample_video"]["displayName"], "视频示例")
        path.write_text("{", encoding="utf8")
        self.assertEqual(len(self.api.beef_models()["data"]), 3)

    def test_legacy_image_presets_and_edit(self):
        for size, ratio, quality, resolution in [
            ("1824x1024", "16:9", "medium", "2K"), ("2352×1008", "21:9", "1.5K", "1.5K"),
            ("16:9", "16:9", "3k", "3K"),
        ]:
            with self.subTest(size=size):
                actual, args = self.prepare("sample_image", dict(size=size, quality=quality, n=2), [""])
                self.assertEqual(actual, "i2i")
                self.assertEqual((args["--ratio"], args["--resolution"], args["--count"]),
                                 (ratio, resolution, 2))
        with self.assertRaises(self.dreamina.Problem):
            self.prepare("sample_image", {"size": "1824x1024", "aspect_ratio": "1:1"})

    def test_custom_ratio_keeps_price_band(self):
        bounds = {"custom": {"min_length": 480, "max_length": 3840, "max_aspect_ratio": 3,
                             "length_multiple": 16, "min_pixel_num": 655360, "max_pixel_num": 8294400},
                  "resolution_pixel_ranges": [
                      {"resolution": "2K", "min_pixel_num": 1849601, "max_pixel_num": 4194304}]}
        for row in self.dreamina.models()["sample_image"]["modes"]:
            row["imageSize"] = bounds
        _, args = self.prepare("sample_image", {"size": "7:5", "quality": "medium"})
        width, height = args["--width"], args["--height"]
        self.assertEqual(width * 5, height * 7)
        self.assertEqual((width % 16, height % 16), (0, 0))
        self.assertTrue(1849601 <= width * height <= 4194304)
        self.assertNotIn("--resolution", args)
        with self.assertRaises(self.dreamina.Problem):
            self.prepare("sample_image", {"size": "4:1", "quality": "medium"})

    def test_video_reference_modes_and_limits(self):
        expected = ("first_last_frame", "2K", 8)
        actual, args = self.prepare("sample_video", {"resolution": "1440P", "duration_seconds": 8},
                                    ["last_frame", "first_frame"])
        self.assertEqual((actual, args["--resolution"], args["--duration"]), expected)
        actual, args = self.prepare("sample_video", {"operation": "reference_to_video", "resolution": "2160p"}, [""])
        self.assertEqual((actual, args["--resolution"]), ("m2v", "4K"))
        actual, _ = self.prepare("frame_only", {}, ["reference_image"])
        self.assertEqual(actual, "first_last_frame")
        with self.assertRaises(self.dreamina.Problem):
            self.prepare("frame_only", {})
        with self.assertRaises(self.dreamina.Problem):
            self.prepare("sample_video", {"operation": "reference_to_video"}, ["first_frame"])
        with self.assertRaises(self.dreamina.Problem):
            self.prepare("sample_video", {"duration": 100})

    def test_dry_run_uses_temporary_home_and_checks_exact_plan(self):
        request = {"model": "sample_image", "size": "1824x1024", "quality": "medium",
                   "prompt": "白云", "n": 1, "dry_run": True}
        plan = {"model": "sample_image", "mode": "t2i", "outputCount": 1, "ratio": "16:9", "resolution": "2K"}
        response = {"dryRun": True, "sideEffects": [], "plan": {"generation": plan}}
        with TestClient(self.bridge.app, base_url=self.api.BASE) as client:
            self.assertEqual(client.get("/beeftv/v1/models").status_code, 401)
            client.headers["Authorization"] = "Bearer " + self.api.API_KEY
            self.assertEqual(len(client.get("/beeftv/v1/models").json()["data"]), 3)
            with patch.object(self.jobs, "call", return_value=response) as cli:
                reply = client.post("/beeftv/v1/images/generations", json=request)
                self.assertTrue(reply.json()["dry_run"])
                self.assertIn("--dry-run", cli.call_args.args)
                plan["ratio"] = "1:1"
                reply = client.post("/beeftv/v1/images/generations", json=request)
                self.assertEqual(reply.json()["error"]["code"], "plan_mismatch")
        self.assertFalse(list((self.dreamina.DATA / "tasks").iterdir()))
        self.assertFalse((self.dreamina.DATA / "canvas.json").exists())

    def test_accepted_moderation_failure_keeps_code_and_stops_polling(self):
        job = {"id": self.dreamina.uid(), "project": "sample-project", "kind": "image",
               "model": "sample_image", "mode": "t2i", "ratio": "16:9", "count": 1,
               "size": "2K", "uploads": [], "status": "queued"}
        self.jobs.record(job)
        self.addCleanup(self.jobs.job_path(job["id"]).unlink, missing_ok=True)
        text = self.jobs.confirmation_text(job, "白云", 1)
        self.assertIn("16:9 · 2K · 1 张 · 无参考图", text)
        receipt = {"state": "failed", "resources": [{"state": "failed", "serviceCode": 20102,
                   "message": "private user content", "creditsAmount": 1}]}
        with patch.object(self.jobs, "call", return_value=receipt) as cli:
            self.jobs.poll(job)
            self.jobs.poll(job)
            cli.assert_called_once()
            self.assertEqual(cli.call_args.args[:2], ("operation", "status"))
        self.assertEqual(job["error"]["code"], "content_moderation")
        self.assertNotIn("private user content", str(job["error"]))
        self.assertIn("20102", job["error"]["message"])
        self.assertIn("积分明细", job["error"]["message"])
        with TestClient(self.bridge.app, base_url=self.api.BASE) as client, \
             patch.object(self.api.session, "submit", return_value=job):
            client.headers["Authorization"] = "Bearer " + self.api.API_KEY
            reply = client.post("/beeftv/v1/images/generations", json={"model": "sample_image", "prompt": "白云"})
            self.assertEqual(reply.status_code, 400)
            self.assertIn("20102", reply.json()["error"]["message"])
        self.assertEqual(self.api.beef_report(dict(job, kind="video"))["message"], job["error"]["message"])

    def test_recover_outcome_from_original_node_without_resubmitting(self):
        for kind in ("image", "video"):
            job = {"id": self.dreamina.uid(), "project": "project", "node": "node", "kind": kind,
                   "model": "sample_" + kind, "count": 1, "status": "queued"}
            self.jobs.record(job)
            self.addCleanup(self.jobs.job_path(job["id"]).unlink, missing_ok=True)
            rows = [{"resourceId": "old", "submitId": "other", "status": "success", "type": kind},
                    {"resourceId": "current", "submitId": job["id"], "status": "success", "type": kind}]
            view = {"projectId": "project", "nodes": [{"node": {"projectId": "project", "nodeId": "node",
                    "type": kind, "resources": rows}}]}
            unconfirmed = self.dreamina.Problem("unknown", 400, "jimeng_40012")
            endpoint = "/beeftv/v1/" + kind + "/generations"
            with (TestClient(self.bridge.app, base_url=self.api.BASE) as client,
                  patch.object(self.api.session, "submit", return_value=job) as submit,
                  patch.object(self.jobs, "call", side_effect=[unconfirmed, view]) as cli):
                client.headers["Authorization"] = "Bearer " + self.api.API_KEY
                reply = client.post(endpoint, json={"model": job["model"], "prompt": "蓝天"}).json()
                self.assertEqual((reply["status"], reply["id"]), ("pending", job["id"]))
                for attempt in range(2):
                    result = client.get(endpoint + "/" + job["id"]).json()
                    self.assertEqual(result["status"], "succeeded")
                    self.assertIn("/assets/" + job["id"], result["data"][0]["url"])
                self.assertEqual(self.jobs.read_job(job["id"])["resources"], ["current"])
                self.assertEqual([c.args[:2] for c in cli.call_args_list], [("operation", "status"), ("node", "show")])
                submit.assert_called_once()

    def test_decline_stops_before_credit_confirmation(self):
        session = self.jobs.Session()
        self.assertTrue(session.ask_each)
        session.owner = self.dreamina.digest(b"test-owner")
        job = {"project": "sample-project", "node": "sample-node", "kind": "image",
               "model": "sample_image", "mode": "t2i", "count": 1, "size": "2K", "uploads": []}
        quote = {"totalMaxCredits": 1, "items": [{"nodeId": job["node"], "maxCredits": 1}],
                 "consumptionSubject": {"kind": "personal", "userId": "test-owner"}}
        with patch.object(self.jobs, "call", return_value=quote) as cli, \
             patch.object(self.jobs, "confirm_one", return_value=False) as confirm:
            with self.assertRaises(self.dreamina.Problem) as failure:
                session.run_saved(job, "白云")
            self.assertEqual(failure.exception.error["code"], "declined")
            confirm.assert_called_once()
            self.assertEqual(cli.call_count, 1)
            self.assertEqual(cli.call_args.args[:2], ("node", "quote"))
            self.assertEqual(session.reserved, 0)


if __name__ == "__main__":
    unittest.main()
