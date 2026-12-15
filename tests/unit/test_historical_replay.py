"""Replay sealed experiments in disposable checkouts of their original sources."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class HistoricalReplay(unittest.TestCase):
    def replay(self, revision: str, expected: int, *modules: str) -> None:
        with tempfile.TemporaryDirectory(prefix="jvm-") as directory:
            base = Path(directory)
            # Stream one tree at a time. Never modify a live Git checkout.
            with subprocess.Popen(["git", "archive", "--format=tar", revision],
                                  cwd=ROOT, stdout=subprocess.PIPE) as archive:
                with tarfile.open(fileobj=archive.stdout, mode="r|") as files:
                    for member in files:
                        if not (member.isdir() or member.isfile()):
                            self.fail(member.name)
                        files.extract(member, base, filter="data")
                archive.stdout.read()
                self.assertEqual(archive.wait(), 0)
            if modules[0] in ("test_utc_suffix_plan", "test_utc_restart"):
                plan = base / "docs/evidence/phase-7-cpu-followup-utc-suffix-plan.json"
                hashes = json.loads(plan.read_bytes())["inputs_sha256"]
                # Git normalized these four Windows receipts. Only restore bytes
                # that reproduce the original plan's exact digest.
                for name in ("intent.json", "proof.json", "runtime-check.json", "supplementary/audit.json"):
                    key = "docs/evidence/utc-projection-live-probe/" + name
                    path = base / key
                    raw = path.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != hashes[key]:
                        crlf = raw.replace(b"\n", b"\r\n")
                        self.assertEqual(hashlib.sha256(crlf).hexdigest(), hashes[key], key)
                        path.write_bytes(crlf)
            for module in modules:
                # The reviewable test bodies must match the pinned tests exactly.
                filename = module + ".py"
                self.assertEqual((ROOT / "tests/historical" / filename).read_bytes(),
                                 (base / "tests/unit" / filename).read_bytes())
            env = os.environ.copy()
            env.update(PYTHONPATH=os.pathsep.join(str(base / name) for name in
                       (".", "tests/unit", "src/optimizer-engine", "src/load-generator"))
                       + os.pathsep + str(ROOT / ".tools/python"),
                       PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1")
            result = subprocess.run([sys.executable, "-m", "unittest", "-v", *modules],
                                    cwd=base, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn(f"Ran {expected} tests in ", result.stdout)
            self.assertTrue(result.stdout.strip().endswith("\nOK"), result.stdout)

    def test_warmup(self):
        self.replay("4642f34e7611332774b351dcb0e6a791be63c5bc", 5, "test_warmup_executor")

    def test_study(self):
        self.replay("05e08dfce8e30cad7228d4d8b946c6c17252167a", 10,
                    "test_study_executor", "test_study_first_live")

    def test_timing(self):
        self.replay("8c5ad620aed82632b575486459741030896a042d", 3,
                    "test_timing_suffix_plan", "test_timing_suffix")

    def test_utc_plan(self):
        self.replay("4af9e843001e40c8c1495c3864f37689595ca4fe", 2, "test_utc_suffix_plan")

    def test_restart(self):
        self.replay("b427b0d224db0cadafa6fca68c2f4bd9517eb31b", 2, "test_utc_restart")
