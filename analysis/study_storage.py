"""Bounded byte-exact local archival and conservative host/PV admission budget.

Never delete the source or rehydrated copy. PVC requested storage is recorded,
not substituted for measured filesystem availability or promised future space.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, cast

from analysis.prepare_cpu_followup import schedule
from analysis.study_files import exact_file
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import canonical
from jvm_optimizer.kubernetes import quantity
from scripts.session_archive_stream import CHUNK, RECEIPT, REQUIRED, DigestReader, receive, relative_name
from scripts.smoke_kubernetes_writes import kubectl


def inventory_tree(source: Path, *, max_bytes: int = 4 * 1024**3, max_files: int = 10000) -> list[dict[str, Any]]:
    root = source.resolve()
    require(root.is_relative_to(ROOT) and source.is_dir() and not source.is_symlink() and not source.is_junction(), 'Real workspace source directory required')
    rows: list[dict[str, Any]] = []
    count, total = 0, 0
    for path in sorted(source.rglob('*')):
        count += 1
        require(count <= max_files * 2 and not path.is_symlink() and not path.is_junction()
                and path.resolve().is_relative_to(root), 'Unsafe/oversized source tree')
        if path.is_dir():
            continue
        require(stat.S_ISREG(path.stat().st_mode), 'Nonregular source file')
        name = path.relative_to(source).as_posix()
        relative_name(name)
        total += path.stat().st_size
        require(name != RECEIPT and len(rows) < max_files and total <= max_bytes, 'Archive source budget exceeded')
        rows.append(dict(path=name, bytes=path.stat().st_size, sha256=sha(path)))
    require(REQUIRED.issubset({row['path'] for row in rows}), 'Session journals/configuration missing')
    return rows


def archive_session(source: Path, output: Path, session: str, *, max_bytes: int = 4 * 1024**3) -> dict[str, Any]:
    """Independent local compression/rehydration after terminal source verification."""
    require(re.fullmatch('[a-z0-9][a-z0-9-]{0,62}', session) is not None, 'Explicit safe session identifier required')
    require(output.resolve().is_relative_to(ROOT) and not output.exists()
            and not output.resolve().is_relative_to(source.resolve()), 'New separate workspace archive directory required')
    before = inventory_tree(source, max_bytes=max_bytes)
    output.mkdir(parents=True, exist_ok=False)
    archive_path = output / 'session.tar.gz'
    try:
        with archive_path.open('xb') as sink:
            with gzip.GzipFile(fileobj=sink, mode='wb', mtime=0, filename='') as compressed:
                with tarfile.open(fileobj=compressed, mode='w|') as archive:
                    for row in before:
                        path = source / row['path']
                        with path.open('rb') as file:
                            initial = os.fstat(file.fileno())
                            reader = DigestReader(file)
                            member = tarfile.TarInfo(row['path'])
                            member.size, member.mode = row['bytes'], 0o640
                            archive.addfile(member, cast(BinaryIO, reader))
                            final = os.fstat(file.fileno())
                            require((initial.st_dev, initial.st_ino, initial.st_size, initial.st_mtime_ns)
                                    == (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns)
                                    and reader.count == row['bytes'] and reader.digest.hexdigest() == row['sha256'], 'Source changed during compression')
                    footer = canonical(dict(schema=2, session=session, files=before, raw_bytes=sum(row['bytes'] for row in before)))
                    require(len(footer) <= 4 * CHUNK, 'Archive receipt too large')
                    member = tarfile.TarInfo(RECEIPT)
                    member.size = len(footer)
                    archive.addfile(member, io.BytesIO(footer))
            sink.flush()
            os.fsync(sink.fileno())
        restored = output / 'rehydrated'
        received = receive(archive_path, restored, session, max_bytes, 10000)
        require(received['files'] == before and inventory_tree(restored, max_bytes=max_bytes) == before
                and inventory_tree(source, max_bytes=max_bytes) == before, 'Roundtrip/source file hashes differ')
        proof = dict(status='PASS_LOCAL_ARCHIVE_ROUNDTRIP', session=session, at=time.time(),
            source=source.resolve().relative_to(ROOT).as_posix(), source_files=before,
            archive_sha256=sha(archive_path), archive_bytes=archive_path.stat().st_size,
            raw_bytes=sum(row['bytes'] for row in before), rehydrated_files=len(before),
            producer_sha256=sha(Path(__file__)), receiver_sha256=sha(ROOT / 'scripts/session_archive_stream.py'),
            source_retained=True, rehydrated_copy_retained=True,
            scope='All local source bytes compressed, CRC/footer checked, rehydrated and SHA-compared. No source deletion or semantic measurement claim.')
        exact_file(output / 'roundtrip.json', canonical(proof) + b'\n')
        return proof
    except BaseException as error:
        exact_file(output / 'failure.json', canonical(dict(status='ARCHIVE_FAILED', error_type=type(error).__name__, error=str(error))) + b'\n')
        raise


def verify_archive(source: Path, output: Path, session: str, *, max_bytes: int = 4 * 1024**3) -> dict[str, Any]:
    """Verify a retained archive; recreate only a missing redundant restored copy."""
    require(output.resolve().is_relative_to(ROOT) and output.is_dir(), 'Workspace archive directory required')
    proof = json.loads((output / 'roundtrip.json').read_bytes())
    require(proof['status'] == 'PASS_LOCAL_ARCHIVE_ROUNDTRIP' and proof['session'] == session
            and proof['producer_sha256'] == sha(Path(__file__))
            and proof['receiver_sha256'] == sha(ROOT / 'scripts/session_archive_stream.py'), 'Changed archive recipe/session')
    before = inventory_tree(source, max_bytes=max_bytes)
    archive = output / 'session.tar.gz'
    require(proof['source_files'] == before and proof['archive_sha256'] == sha(archive)
            and proof['archive_bytes'] == archive.stat().st_size
            and proof['raw_bytes'] == sum(row['bytes'] for row in before)
            and proof['rehydrated_files'] == len(before)
            and proof['source'] == source.resolve().relative_to(ROOT).as_posix()
            and proof['source_retained'] is True and proof['rehydrated_copy_retained'] is True, 'Changed archive/source bytes')
    restored = output / 'rehydrated'
    if not restored.exists():
        received = receive(archive, restored, session, max_bytes, 10000)
        require(received['files'] == before, 'Rehydration receipt differs')
    require(inventory_tree(restored, max_bytes=max_bytes) == before, 'Restored files differ')
    return proof


def budget(next_ordinal: int, *, observed_bytes_per_arrival: int = 300) -> dict[str, int]:
    require(type(next_ordinal) is int and 1 <= next_ordinal <= 21, 'Explicit next slot1..21 required')
    require(type(observed_bytes_per_arrival) is int and observed_bytes_per_arrival >= 300, 'Conservative byte rate>=300 required')
    suffix = schedule()[next_ordinal-1:]
    arrivals = sum((run.warmup_s + 120) * 400 for run in suffix)
    raw = arrivals * observed_bytes_per_arrival
    # Explicitly budget metadata, VM/PV + host export + staging + Git/archive copies.
    overhead = len(suffix) * 32 * 1024**2
    host = ((raw + overhead) * 5 * 6 + 3) // 4 + 6 * 1024**3
    guest = (raw * 5 + 3) // 4 + 256 * 1024**2
    return dict(remaining_runs=len(suffix), remaining_arrivals=arrivals, request_raw_projection_bytes=raw,
        metadata_projection_bytes=overhead, copy_factor=6, margin_percent=25,
        host_required_bytes=host, guest_required_bytes=guest, reserved_host_headroom_bytes=6 * 1024**3)


def capacity(output: Path, docker_storage: Path, next_ordinal: int, *, observed_bytes_per_arrival: int = 300) -> dict[str, Any]:
    """Current measured free-space gate, not a physical-quota or future-space guarantee."""
    require(output.resolve().is_relative_to(ROOT) and not output.exists(), 'New workspace capacity receipt required')
    require(docker_storage.is_file() and docker_storage.suffix.lower() == '.vhdx', 'Explicit existing Docker data VHD required')
    projection = budget(next_ordinal, observed_bytes_per_arrival=observed_bytes_per_arrival)
    pvc = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pvc', 'jvm-optimizer-state', '-o', 'json'))
    require(pvc['status']['phase'] == 'Bound', 'State PVC not Bound')
    pv = json.loads(kubectl('get', 'pv', pvc['spec']['volumeName'], '-o', 'json'))
    require(pv['spec']['claimRef']['uid'] == pvc['metadata']['uid'], 'PV/PVC UID binding differs')
    path = pv['spec']['hostPath']['path']
    pure = PurePosixPath(path)
    require(str(pure) == path and pure.is_relative_to('/var/local-path-provisioner')
            and len(pure.parts) == 4 and '..' not in pure.parts, 'Unsupported/unsafe PV hostPath')
    terms = pv['spec']['nodeAffinity']['required']['nodeSelectorTerms']
    require(len(terms) == 1 and terms[0]['matchExpressions'] == [dict(key='kubernetes.io/hostname', operator='In', values=['jvm-opt-worker'])], 'Unexpected PV node affinity')
    command = ['docker', 'exec', 'jvm-opt-worker', 'df', '-B1', '--output=avail', path]
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=25,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    require(result.returncode == 0, 'Cannot inspect actual PV filesystem')
    lines = result.stdout.splitlines()
    require(len(lines) == 2 and lines[1].strip().isdigit(), 'Unexpected filesystem availability output')
    guest = int(lines[1].strip())
    workspace_free, docker_free = shutil.disk_usage(ROOT).free, shutil.disk_usage(docker_storage.parent).free
    enough = min(workspace_free, docker_free) >= projection['host_required_bytes'] and guest >= projection['guest_required_bytes']
    proof = dict(status='PASS_CURRENT_FREE_SPACE' if enough else 'FAIL_CAPACITY', at=time.time(), projection=projection,
        workspace_free_bytes=workspace_free, docker_storage_free_bytes=docker_free, guest_pv_free_bytes=guest,
        docker_data_vhd=str(docker_storage.resolve()), docker_data_vhd_bytes=docker_storage.stat().st_size,
        pvc_uid=pvc['metadata']['uid'], pv_uid=pv['metadata']['uid'], pv_host_path=path,
        requested_storage_bytes=quantity(pvc['spec']['resources']['requests']['storage'], cpu=False),
        producer_sha256=sha(Path(__file__)),
        scope='Current host and PV filesystem availability with suffix/copy/metadata margin; PVC request is not treated as a physical quota. Future external consumption and undiscovered filesystem quotas are not guaranteed.')
    exact_file(output, canonical(proof) + b'\n')
    require(enough, 'Host/PV free-space budget failed; receipt retained')
    return proof
