import importlib.util
from pathlib import Path
import tempfile
import unittest

TESTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("restore_jar", TESTS / "restore_historical_jar.py")
jar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jar)


class RestoreHistoricalJar(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "tests/historical/target-service-0.1.0.jar"
        self.source.parent.mkdir(parents=True)
        self.dest = self.root / "src/target-service/target" / self.source.name

    def test_exact_restore_and_refusal_to_overwrite_another_build(self):
        original = (TESTS / "historical" / self.source.name).read_bytes()
        self.source.write_bytes(original)
        jar.restore(self.root)
        self.assertEqual(self.dest.read_bytes(), original)
        jar.restore(self.root)
        self.dest.write_bytes(b"other build")
        with self.assertRaises(FileExistsError):
            jar.restore(self.root)
        self.assertEqual(self.dest.read_bytes(), b"other build")

    def test_reject_damaged_source_before_creating_output(self):
        self.source.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            jar.restore(self.root)
        self.assertFalse(self.dest.exists())
