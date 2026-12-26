"""Offline tests for the shipped ZIP and the update path."""
from hashlib import sha256
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from scripts.package import FILES, NAME, ROOT, package
from scripts.update import extract, version


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "测试 文件夹"
        self.folder.mkdir()
        self.tag = "v" + (ROOT / "VERSION").read_text().strip()
        version(self.tag)

    def test_download_and_side_by_side_extraction(self):
        data = package(self.folder).read_bytes()
        self.assertEqual(data, package(self.folder).read_bytes())
        digest = "sha256:" + sha256(data).hexdigest()
        with self.assertRaises(ValueError):
            extract(data, self.tag, "bad digest", self.folder)
        app = extract(data, self.tag, digest, self.folder)
        self.assertEqual(app.name, NAME + "-" + self.tag)
        files = {p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file()}
        self.assertEqual(files, set(FILES))
        self.assertFalse(any(name.endswith((".dpapi", ".bin", ".token", ".log")) for name in files))
        self.assertIn(bytes((13, 10)), (app / "start.cmd").read_bytes())
        with self.assertRaises(FileExistsError):
            extract(data, self.tag, digest, self.folder)

    def test_unexpected_layout_is_rejected(self):
        raw = io.BytesIO()
        with ZipFile(raw, "w") as archive:
            archive.writestr(NAME + "/../other", b"outside")
        data = raw.getvalue()
        with self.assertRaises(ValueError):
            extract(data, self.tag, "sha256:" + sha256(data).hexdigest(), self.folder)
        self.assertEqual(list(self.folder.iterdir()), [])
