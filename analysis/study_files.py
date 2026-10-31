"""Small durable artifact writer without importing executable legacy scripts."""
from __future__ import annotations

import os
from pathlib import Path

from analysis.warmup_statistics import ROOT, require


def exact_file(path: Path, content: bytes) -> None:
    require(path.resolve().is_relative_to(ROOT) and not path.is_symlink(), 'Real workspace artifact path required')
    if path.exists():
        require(path.read_bytes() == content, 'Existing artifact differs: ' + path.name)
        return
    with path.open('xb') as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())
