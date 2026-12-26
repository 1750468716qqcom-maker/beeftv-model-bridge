"""Exercise the local cache using empty temporary profiles and synthetic downloads only."""
from concurrent.futures import ThreadPoolExecutor
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib


MODULE_DIR = Path(__file__).resolve().parents[1] / "jimeng"


def chunk(kind, data):
    return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")


def box(kind, data):
    return (8 + len(data)).to_bytes(4, "big") + kind + data


PNG = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\0\0\0\1\0\0\0\1\x08\x02\0\0\0")
       + chunk(b"IDAT", zlib.compress(b"\0\xff\xff\xff")) + chunk(b"IEND", b""))
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
WEBP = b"RIFF\x12\0\0\0WEBPVP8L\x06\0\0\0\x2f\0\0\0\0\0"
VIDEO = box(b"ftyp", b"isom\0\0\0\1") + box(b"mdat", b"sample") + box(b"moov", box(b"mvhd", b"data"))


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, BTV_BRIDGE_HOME=root,
                                     DREAMINA_CLI=str(Path(root) / "missing-cli.exe")))
        self.enterContext(patch.object(sys, "path", [str(MODULE_DIR), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        for name in ("dreamina", "artifacts"):
            sys.modules.pop(name, None)
        self.cli = importlib.import_module("dreamina")
        self.owner = self.cli.digest(b"example-owner")
        self.profile = self.cli.DATA / "member.json"
        self.pin(self.owner)
        self.job = {"id": self.cli.uid(), "project": "example-project", "owner": self.owner,
                    "status": "completed", "kind": "image", "count": 1, "resources": ["result-a"]}
        self.payload = PNG
        self.mock = self.enterContext(patch.object(self.cli, "call", side_effect=self.download))
        self.artifacts = importlib.import_module("artifacts")
        self.sleep = self.enterContext(patch.object(self.artifacts.time, "sleep"))

    def test_audio_uses_actual_track_handlers_only(self):
        def track(handler):
            return box(b"trak", box(b"mdia", box(b"hdlr", bytes(8) + handler)))

        path = self.cli.DATA / "track.mp4"
        with patch.object(self.artifacts, "cached", return_value=(path, "video/mp4")):
            for extra, expected in ((b"", False), (track(b"soun"), True), (box(b"trak", b"no"), None)):
                path.write_bytes(box(b"mdat", b"soun") + box(b"moov", track(b"vide") + extra))
                self.assertIs(self.artifacts.audio_track(self.job), expected)

    def pin(self, owner):
        self.profile.write_text(json.dumps({"profile": "test", "owner": owner}), encoding="utf-8")

    def download(self, *args, profile, timeout):
        self.assertEqual(args[:2], ("resource", "download"))
        self.assertEqual(args[3:6], ("--project-id", self.job["project"], "--output"))
        self.assertEqual(profile, "test")
        self.assertTrue(0 < timeout <= 110)
        path = Path(args[6])
        self.assertFalse(path.exists())
        self.assertTrue(path.is_relative_to(self.cli.DATA / "artifacts" / self.owner / self.job["id"]))
        path.write_bytes(self.payload)
        return {"sizeBytes": len(self.payload)}

    def test_multiple_results_repair_after_restart_and_resource_change(self):
        self.job.update(count=2, resources=["result-a", "result-b"])
        first = self.artifacts.fetch(self.job, 0)
        second = self.artifacts.fetch(self.job, 1)
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(first[0].parent, self.artifacts.folder(self.job))
        self.assertEqual(first[1], "image/png")
        sys.modules.pop("artifacts")
        self.artifacts = importlib.import_module("artifacts")
        self.assertEqual(self.artifacts.fetch(self.job, 0), first)
        self.assertEqual(self.mock.call_count, 2)
        for corruption in (PNG[:-1], PNG.replace(b"IDAT", b"abcd")):
            first[0].write_bytes(corruption)
            self.assertIsNone(self.artifacts.cached(self.job, 0))
            self.assertEqual(self.artifacts.fetch(self.job, 0)[0].read_bytes(), PNG)
            self.assertEqual(self.artifacts.cached(self.job, 1), second)
        self.assertEqual(self.mock.call_count, 4)
        self.job["resources"][0] = "result-c"
        replacement = self.artifacts.fetch(self.job, 0)
        self.assertNotEqual(first[0], replacement[0])
        self.assertTrue(first[0].exists())

    def test_simultaneous_readers_share_one_atomic_download(self):
        started, release = threading.Event(), threading.Event()

        def delayed(*args, **kwargs):
            metadata = self.download(*args, **kwargs)
            started.set()
            self.assertTrue(release.wait(5))
            return metadata

        self.mock.side_effect = delayed
        with ThreadPoolExecutor(max_workers=5) as pool:
            pending = [pool.submit(self.artifacts.fetch, self.job, 0) for _ in range(5)]
            try:
                self.assertTrue(started.wait(5))
                self.assertIsNone(self.artifacts.cached(self.job, 0))
                self.assertFalse(list(self.artifacts.folder(self.job).glob("*.png")))
            finally:
                release.set()
            self.assertEqual(len({item.result() for item in pending}), 1)
        self.mock.assert_called_once()

    def test_supported_types_and_invalid_transfers(self):
        for payload, mime in [(PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp"),
                              (VIDEO, "video/mp4")]:
            with self.subTest(mime=mime):
                self.job.update(id=self.cli.uid(), kind=mime.split("/")[0])
                self.payload = payload[:-1]
                with self.assertRaises(self.cli.Problem):
                    self.artifacts.fetch(self.job, 0)
                self.assertIsNone(self.artifacts.cached(self.job, 0))
                self.assertEqual(list(self.artifacts.folder(self.job).iterdir()), [])
                self.payload = payload
                path, actual = self.artifacts.fetch(self.job, 0)
                self.assertEqual(actual, mime)
                self.assertEqual(path.read_bytes(), payload)

    def test_retry_only_temporary_download_failures_with_same_resource(self):
        def interrupted(*args, **kwargs):
            metadata = self.download(*args, **kwargs)
            if self.mock.call_count == 1:
                raise self.cli.Problem("temporary", 502, "cli_interrupted")
            if self.mock.call_count == 2:
                return {"sizeBytes": len(PNG) + 1}
            return metadata

        self.mock.side_effect = interrupted
        self.artifacts.fetch(self.job, 0)
        self.assertEqual(self.mock.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)
        self.assertTrue(all(row.args[2] == "result-a" for row in self.mock.call_args_list))
        self.mock.reset_mock()
        self.job["id"] = self.cli.uid()
        self.mock.side_effect = self.cli.Problem("denied", 403, "account_changed")
        with self.assertRaises(self.cli.Problem):
            self.artifacts.fetch(self.job, 0)
        self.mock.assert_called_once()

    def test_legacy_owner_and_switch_during_download(self):
        del self.job["owner"]
        saved = self.artifacts.fetch(self.job, 0)
        self.assertEqual(saved[0].parent.parent.name, self.owner)
        self.job["id"] = self.cli.uid()
        root = self.artifacts.folder(self.job)

        def switch(*args, **kwargs):
            metadata = self.download(*args, **kwargs)
            self.pin(self.cli.digest(b"another-owner"))
            return metadata

        self.mock.side_effect = switch
        with self.assertRaises(self.cli.Problem) as failure:
            self.artifacts.fetch(self.job, 0)
        self.assertEqual(failure.exception.error["code"], "account_changed")
        self.assertEqual(list(root.iterdir()), [])
        self.job["owner"] = self.owner
        with self.assertRaises(self.cli.Problem):
            self.artifacts.cached(self.job, 0)

    def test_no_download_for_unready_or_unsafe_targets(self):
        for data in ({"status": "queued"}, {"id": "../escape"}, {"owner": "other"},
                     {"resources": ["--profile"]}, {"resources": []}):
            with self.subTest(data=data), self.assertRaises(self.cli.Problem):
                self.artifacts.fetch({**self.job, **data}, 0)
        for index in (-1, 1, True):
            with self.assertRaises(self.cli.Problem):
                self.artifacts.fetch(self.job, index)
        self.mock.assert_not_called()

    def test_cache_refuses_hard_linked_results(self):
        path, _ = self.artifacts.fetch(self.job, 0)
        link = self.cli.DATA / "outside.png"
        link.hardlink_to(path)
        with self.assertRaises(self.cli.Problem):
            self.artifacts.fetch(self.job, 0)
        self.mock.assert_called_once()
        self.assertEqual(link.read_bytes(), PNG)
