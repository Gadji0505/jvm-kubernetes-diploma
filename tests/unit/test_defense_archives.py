import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from research.verify_defense_archives import verify


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "sample.tar.gz"
        self.meta = {"session": "trial", "raw_bytes": 3, "files": [
            {"path": "log", "bytes": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}]}

    def write(self, *logs, session="trial"):
        with tarfile.open(self.path, "w:gz") as archive:
            for data in logs:
                info = tarfile.TarInfo("log")
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            data = json.dumps(dict(self.meta, session=session)).encode()
            info = tarfile.TarInfo("__export_receipt__.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

    def test_exact_export(self):
        self.write(b"abc")
        self.assertEqual(verify(self.path, self.meta), 1)

    def test_missing_duplicate_and_changed_payload(self):
        for logs in ((), (b"abc", b"abc"), (b"xyz",)):
            with self.subTest(logs=logs), self.assertRaises(ValueError):
                self.write(*logs)
                verify(self.path, self.meta)

    def test_foreign_receipt(self):
        self.write(b"abc", session="other")
        with self.assertRaisesRegex(ValueError, "Receipt"):
            verify(self.path, self.meta)

