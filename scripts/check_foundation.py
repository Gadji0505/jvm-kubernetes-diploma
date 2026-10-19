"""Read-only verification of the project skeleton and Obsidian navigation."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = (
    "src/target-service", "src/optimizer-engine", "src/load-generator",
    "infra/k8s", "infra/monitoring", "tests/unit", "tests/integration", "thesis",
    "obsidian_vault/00_MOC", "obsidian_vault/01_JVM_Internals",
    "obsidian_vault/02_Kubernetes_Resource_Model", "obsidian_vault/03_Optimization_Math",
    "obsidian_vault/04_Code_Walkthrough", "obsidian_vault/05_Defense_Prep",
    "obsidian_vault/99_Attachments",
)


def inspect(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for directory in DIRECTORIES:
        if not (root / directory).is_dir():
            errors.append(f"Missing directory: {directory}")
    for filename in ("STATE.md", "ROADMAP.md", "README.md", "docs/assignment.txt", "docs/requirements.md"):
        if not (root / filename).is_file():
            errors.append(f"Missing file: {filename}")
    notes = list((root / "obsidian_vault").rglob("*.md"))
    names = {p.stem for p in notes}
    for path in notes:
        text = path.read_text(encoding="utf-8")
        parts = text.split("---", 2)
        if not text.startswith("---\n") or len(parts) != 3:
            errors.append(f"Missing YAML frontmatter: {path.name}")
            continue
        for key in ("tags", "aliases", "status", "created"):
            if not re.search(rf"^{key}:\s*\S", parts[1], re.MULTILINE):
                errors.append(f"Missing {key}: {path.name}")
        for link in re.findall(r"\[\[([^\]]+)\]\]", text):
            target = link.split("|", 1)[0].split("#", 1)[0].removesuffix(".md")
            if target and Path(target).name not in names:
                errors.append(f"Broken wiki link {link}: {path.name}")
    if not notes:
        errors.append("No knowledge notes")
    return errors


if __name__ == "__main__":
    failures = inspect()
    for failure in failures:
        print(failure)
    print(f"Foundation: {'FAIL' if failures else 'PASS'}; {len(failures)} errors")
    raise SystemExit(bool(failures))
