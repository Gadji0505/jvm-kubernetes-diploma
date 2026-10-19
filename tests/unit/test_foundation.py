from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("check_foundation", ROOT / "scripts/check_foundation.py")
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load project verifier")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FoundationTests(unittest.TestCase):
    def test_required_structure_and_links(self) -> None:
        self.assertEqual([], MODULE.inspect(ROOT))

    def test_original_assignment_preserved(self) -> None:
        import hashlib
        manifest = (ROOT / "docs/assignment.sha256").read_text(encoding="ascii").split()[0]
        self.assertEqual(manifest, hashlib.sha256((ROOT / "docs/assignment.txt").read_bytes()).hexdigest())

    def test_ignore_does_not_hide_research_outputs(self) -> None:
        patterns = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertFalse(any(p.strip().strip("/") in {"thesis", "obsidian_vault"} for p in patterns))


if __name__ == "__main__":
    unittest.main()
