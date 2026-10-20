"""Immutable startup identity of the actual interpreter, packages and source tree."""
from __future__ import annotations

import hashlib
import csv
import io
import os
import platform
from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import Distribution, distribution
from pathlib import Path
from typing import Sequence

import aiohttp
import jvm_load
import numpy as np

from . import __version__

DEPENDENCIES = ('aiohappyeyeballs', 'aiohttp', 'aiosignal', 'attrs', 'frozenlist', 'idna',
                'multidict', 'numpy', 'propcache', 'typing_extensions', 'yarl')
BUILD_PROVENANCE = Path('/opt/jvm-optimizer/build-provenance.json')


def distribution_digest(packages: Sequence[Distribution]) -> str:
    """Hash installed Python/native bytes, including vendored BLAS, without pyc.

    RECORD is installer bookkeeping. Generated pyc and console scripts outside
    the package installation root are excluded: the engine imports libraries,
    never invokes their CLI scripts. All in-root recorded files must exist.
    """
    digest = hashlib.sha256()
    for package in sorted(packages, key=lambda item: item.metadata['Name']):
        name = package.metadata['Name']
        record = package.read_text('RECORD')
        if not record:
            raise RuntimeError('Cannot attest distribution without installed file list: ' + name)
        digest.update((name + '==' + package.version).encode('utf-8') + b'\0')
        # Distribution.files filters missing entries on Python 3.12. Read the
        # actual RECORD so deleted native/source bytes cannot silently disappear.
        rows = list(csv.reader(io.StringIO(record)))
        if any(len(row) != 3 or not row[0] for row in rows):
            raise RuntimeError('Malformed installed RECORD: ' + name)
        for relative in sorted((Path(row[0]) for row in rows), key=str):
            if relative.is_absolute():
                raise RuntimeError('Absolute installed RECORD path: ' + name)
            if '..' in relative.parts:
                continue
            if relative.suffix == '.pyc' or relative.name == 'RECORD':
                continue
            content = Path(str(package.locate_file(relative))).read_bytes()
            digest.update(str(relative).replace('\\', '/').encode('utf-8') + b'\0')
            digest.update(len(content).to_bytes(8, 'big'))
            digest.update(content)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class EngineRuntime:
    engine_version: str
    python: str
    system: str
    machine: str
    numpy: str
    aiohttp: str
    source_sha256: str
    dependencies_sha256: str
    build_provenance_sha256: str | None
    blas_num_threads: str | None
    libc: tuple[str, str]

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
        provenance = hashlib.sha256(BUILD_PROVENANCE.read_bytes()).hexdigest() if BUILD_PROVENANCE.is_file() else None
        return cls(__version__, platform.python_version(), platform.system(), platform.machine(),
                   np.__version__, aiohttp.__version__, digest.hexdigest(),
                   distribution_digest([distribution(name) for name in DEPENDENCIES]),
                   provenance, os.environ.get('OPENBLAS_NUM_THREADS'), platform.libc_ver())
