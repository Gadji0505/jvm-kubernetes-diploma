"""Immutable startup identity of the actual interpreter, packages and source tree."""
from __future__ import annotations

import hashlib
import platform
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import aiohttp
import jvm_load
import numpy as np

from . import __version__


@dataclass(frozen=True, slots=True)
class EngineRuntime:
    engine_version: str
    python: str
    system: str
    machine: str
    numpy: str
    aiohttp: str
    source_sha256: str

    @classmethod
    @lru_cache(maxsize=1)
    def discover(cls) -> EngineRuntime:
        """Snapshot once: in-memory code does not change when a workspace file changes.

        Production runs use the immutable container filesystem. Paths are not
        included, so equivalent package copies have the same source digest.
        """
        roots = (('jvm_optimizer', Path(__file__).resolve().parent),
                 ('jvm_load', Path(jvm_load.__file__).resolve().parent))
        digest = hashlib.sha256()
        for name, root in roots:
            files = sorted(root.rglob('*.py'), key=lambda p: p.relative_to(root).as_posix())
            if not files:
                raise RuntimeError("Cannot attest empty source package " + name)
            for path in files:
                digest.update((name + '/' + path.relative_to(root).as_posix()).encode('utf-8') + b'\0')
                content = path.read_bytes()
                digest.update(len(content).to_bytes(8, 'big'))
                digest.update(content)
        return cls(__version__, platform.python_version(), platform.system(), platform.machine(),
                   np.__version__, aiohttp.__version__, digest.hexdigest())
