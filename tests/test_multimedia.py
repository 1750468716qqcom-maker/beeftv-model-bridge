"""Exercise inline reference parsing and typed CLI uploads entirely offline."""
import base64
import importlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient


MODULE_DIR = Path(__file__).resolve().parents[1] / "jimeng"
PNG = b"\x89PNG\r\n\x1a\n"
MP4 = b"\x00\x00\x00\x18ftypisom"
WAV = b"RIFF\x24\x00\x00\x00WAVE"


def inline(mime, data):
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def video_model():
    limits = [{"mediaType": kind, "min": 0, "max": 2} for kind in ("image", "video", "audio")]
    refs = {"min": 1, "max": 3, "types": limits, "requireAnyOfTypes": ["image", "video"]}
    flags = [{"flag": "--prompt", "maxLength": 1000},
             {"flag": "--ratio", "values": ["16:9"], "defaultValue": "16:9"},
             {"flag": "--resolution", "values": ["720P"], "defaultValue": "720P"},
             {"flag": "--duration", "min": 4, "max": 10}]
    return {"type": "video", "model": "sample", "modes": [{"name": "m2v", "flags": flags, "references": refs}]}


class MultimediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.enterClassContext(patch.dict(os.environ, BTV_BRIDGE_HOME=root))
        cls.enterClassContext(patch.object(sys, "path", [str(MODULE_DIR), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        for name in ("dreamina", "api", "catalog", "jobs"):
            sys.modules.pop(name, None)
        cls.dreamina = importlib.import_module("dreamina")
        cls.api = importlib.import_module("api")
        cls.jobs = importlib.import_module("jobs")

    def setUp(self):
        self.model = video_model()
        self.rules = self.model["modes"][0]["references"]
        self.enterContext(patch.object(self.dreamina, "_catalog_until", float("inf")))
        self.enterContext(patch.object(self.dreamina, "_catalog", {"sample": self.model}))
        self.enterContext(patch.object(self.dreamina, "call", side_effect=AssertionError("Unexpected CLI call")))
        self.enterContext(patch.object(self.jobs, "call", side_effect=AssertionError("Unexpected generation")))
        self.client = self.enterContext(TestClient(self.api.app, base_url=self.api.BASE))
        self.client.headers["Authorization"] = "Bearer " + self.api.API_KEY

    def send(self, **params):
        body = {"model": "sample", "prompt": "云层移动", "dry_run": True, **params}
        return self.client.post("/beeftv/v1/video/generations", json=body)

    def test_mixed_reference_order_and_typed_roles(self):
        plan = {"model": "sample", "mode": "m2v", "outputCount": 1, "durationSeconds": 5,
                "ratio": "16:9", "resolution": "720P"}
        dry = {"dryRun": True, "sideEffects": [], "plan": {"generation": plan}}
        with patch.object(self.jobs, "call", return_value=dry) as cli, \
             patch.object(self.api.session, "submit", wraps=self.api.session.submit) as submit:
            reply = self.send(operation="reference_to_video",
                              images=[{"url": inline("image/png", PNG), "order": 1}],
                              reference_videos=[{"url": inline("video/mp4", MP4), "order": 0, "durationMs": 1800}],
                              audios=[{"url": inline("audio/wav", WAV), "order": 2, "role": "reference_audio"}])
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertEqual(reply.json()["mode"], "m2v")
            refs = submit.call_args.args[2]
            self.assertEqual([r.role for r in refs], ["reference_video", "reference_image", "reference_audio"])
            self.assertEqual([r.data for r in refs], [MP4, PNG, WAV])
            self.assertEqual(refs[0].duration_ms, 1800)
            cli.assert_called_once()
            self.assertIn("--dry-run", cli.call_args.args)

    def test_video_and_audio_only_use_declared_requirements(self):
        video = self.dreamina.Reference(MP4, kind="video")
        audio = self.dreamina.Reference(WAV, kind="audio")
        body = {"model": "sample", "prompt": "云层移动"}
        self.assertEqual(self.dreamina.prepare("video", body, [video])[1], "m2v")
        self.assertEqual(self.dreamina.prepare("video", body, [video, audio])[1], "m2v")
        with self.assertRaisesRegex(self.dreamina.Problem, "图片或视频"):
            self.dreamina.prepare("video", body, [audio])
        self.rules["requireAnyOfTypes"].append("audio")
        self.api.beef_video_roles([audio], self.model["modes"], "audio_to_video")
        self.assertEqual(self.dreamina.prepare("video", body, [audio])[1], "m2v")

    def test_invalid_combinations_stop_before_submission(self):
        image = inline("image/png", PNG)
        video = inline("video/mp4", MP4)
        audio = inline("audio/wav", WAV)
        for params in ({"reference_audios": [audio]}, {"videos": [video] * 3},
                       {"videos": [video] * 2, "images": [image], "audios": [audio]},
                       {"images": [{"url": image, "role": "first_frame"}], "videos": [video]},
                       {"videos": ["https://example.org/clip.mp4"]}, {"videos": [audio]},
                       {"audios": [inline("audio/mpeg", PNG)]}, {"videos": [{"url": video, "order": -1}]}):
            with self.subTest(keys=list(params)):
                self.assertEqual(self.send(**params).status_code, 400)
        self.rules["types"][0]["min"] = 1
        self.assertEqual(self.send(videos=[video]).status_code, 400)
        self.rules["types"].pop()
        self.assertEqual(self.send(images=[image], audios=[audio]).status_code, 400)

    def test_local_upload_type_file_cleanup_and_source_checks(self):
        for kind, blob, extension in (("image", PNG, ".png"), ("video", MP4, ".mp4"), ("audio", WAV, ".wav")):
            paths = []

            def upload(*args, **kwargs):
                self.assertEqual(args[:2], ("resource", "upload"))
                self.assertEqual(args[args.index("--type") + 1], kind)
                path = Path(args[args.index("--file") + 1])
                self.assertEqual(path.suffix, extension)
                self.assertEqual(path.read_bytes(), blob)
                paths.append(path)
                return {"sourceProjectId": "project", "mediaType": kind, "resourceId": "resource"}

            ref = self.dreamina.Reference(blob, kind=kind)
            with patch.object(self.dreamina, "call", side_effect=upload):
                self.assertEqual(ref.upload("project", "resource"), "resource")
            self.assertFalse(paths[0].exists())
            with patch.object(self.dreamina, "call", return_value={"mediaType": kind, "resourceId": "resource",
                                                                  "sourceProjectId": "different"}):
                with self.assertRaises(self.dreamina.Problem):
                    ref.upload("project", "resource")
