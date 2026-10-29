"""Bounded-memory gzip/tar transport; footer attests bytes read under shared locks.

Standalone standard library source is sent to the pinned Linux helper over stdin.
Importing it on Windows permits receiver tests; sending requires Linux flock.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import stat
import sys
import tarfile
from contextlib import ExitStack
from pathlib import Path, PurePosixPath
from typing import BinaryIO, cast

CHUNK = 1024 * 1024
RECEIPT = '__export_receipt__.json'
REQUIRED = {'configuration.json', 'operations.jsonl', 'model.jsonl', 'trials.jsonl'}
LOCKS = ('operations.jsonl.lock', 'model.jsonl.lock', 'trials.jsonl.lock')


def relative_name(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or str(path) != name or '..' in path.parts
            or any(ord(c) < 32 for c in name) or '\\' in name or ':' in name):
        raise ValueError('Unsafe archive path')
    for component in path.parts:
        stem = component.split('.')[0].upper()
        if (component.endswith((' ', '.')) or stem in {'CON', 'PRN', 'AUX', 'NUL'}
                or re.fullmatch('(COM|LPT)[1-9]', stem)):
            raise ValueError('Unsafe Windows archive path')
    return path


class DigestReader:
    def __init__(self, file: BinaryIO) -> None:
        self.file = file
        self.digest = hashlib.sha256()
        self.count = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0 or size > CHUNK:
            raise ValueError('Unbounded transport read')
        data = self.file.read(size)
        self.digest.update(data)
        self.count += len(data)
        return data


def send(root: Path, output: BinaryIO, session: str, max_bytes: int, max_files: int) -> None:
    if sys.platform != 'linux':
        raise RuntimeError('Sending requires Linux flock and O_NOFOLLOW')
    import fcntl

    if root.is_symlink() or not root.is_dir():
        raise ValueError('Missing real session directory')
    rows: list[dict[str, object]] = []
    total = 0
    with ExitStack() as locks:
        for name in LOCKS:
            descriptor = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            file = locks.enter_context(os.fdopen(descriptor, 'rb'))
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ValueError('Journal lock is not a regular file')
            fcntl.flock(file.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        entries: list[Path] = []
        for entry in root.rglob('*'):
            if len(entries) >= max_files * 2:
                raise ValueError('Too many session entries')
            entries.append(entry)
        with gzip.GzipFile(fileobj=output, mode='wb', mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode='w|') as archive:
                for path in sorted(entries):
                    if path.is_symlink():
                        raise ValueError('Symlink in session')
                    if path.is_dir():
                        continue
                    name = path.relative_to(root).as_posix()
                    relative_name(name)
                    if name == RECEIPT or len(rows) >= max_files:
                        raise ValueError('Reserved name or file count exceeded')
                    if not stat.S_ISREG(path.lstat().st_mode):
                        raise ValueError('Nonregular session member')
                    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
                        before = os.fstat(file.fileno())
                        if not stat.S_ISREG(before.st_mode):
                            raise ValueError('Nonregular session member')
                        total += before.st_size
                        if total > max_bytes:
                            raise ValueError('Raw export byte budget exceeded')
                        reader = DigestReader(file)
                        member = tarfile.TarInfo(name)
                        member.size, member.mode = before.st_size, 0o640
                        archive.addfile(member, cast(BinaryIO, reader))
                        after = os.fstat(file.fileno())
                        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                                or reader.count != before.st_size):
                            raise ValueError('Source changed while streaming')
                        rows.append({'path': name, 'bytes': reader.count, 'sha256': reader.digest.hexdigest()})
                if not REQUIRED.issubset({str(row['path']) for row in rows}):
                    raise ValueError('Session journals/configuration missing')
                footer = json.dumps({'schema': 2, 'session': session, 'files': rows,
                    'raw_bytes': total}, separators=(',', ':')).encode('utf-8')
                if len(footer) > 4 * CHUNK:
                    raise ValueError('Receipt exceeds metadata budget')
                member = tarfile.TarInfo(RECEIPT)
                member.size = len(footer)
                archive.addfile(member, io.BytesIO(footer))


def receive(archive_path: Path, staging: Path, session: str, max_bytes: int,
            max_files: int) -> dict[str, object]:
    if staging.exists():
        raise ValueError('Staging directory must be new')
    staging.mkdir(parents=True)
    rows: list[dict[str, object]] = []
    names: set[str] = set()
    total = 0
    receipt: dict[str, object] | None = None
    with archive_path.open('rb') as source, gzip.GzipFile(fileobj=source, mode='rb') as compressed:
        with tarfile.open(fileobj=compressed, mode='r|') as archive:
            for member in archive:
                relative = relative_name(member.name)
                if receipt is not None or not member.isfile() or member.name in names:
                    raise ValueError('Duplicate/nonregular member or data after receipt')
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError('Missing member stream')
                if member.name == RECEIPT:
                    if member.size > 4 * CHUNK:
                        raise ValueError('Receipt exceeds metadata budget')
                    decoded: object = json.loads(stream.read(4 * CHUNK + 1))
                    if not isinstance(decoded, dict):
                        raise ValueError('Receipt must be an object')
                    receipt = cast(dict[str, object], decoded)
                    continue
                total += member.size
                if len(rows) >= max_files or total > max_bytes:
                    raise ValueError('Export extraction budget exceeded')
                target = staging / relative
                if not target.resolve().is_relative_to(staging.resolve()):
                    raise ValueError('Extraction escaped staging directory')
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                copied = 0
                with target.open('xb') as file:
                    while data := stream.read(CHUNK):
                        file.write(data)
                        digest.update(data)
                        copied += len(data)
                if copied != member.size:
                    raise ValueError('Truncated member')
                rows.append({'path': member.name, 'bytes': copied, 'sha256': digest.hexdigest()})
                names.add(member.name)
        # Tar end markers can precede the gzip trailer: drain to check CRC/ISIZE.
        while trailing := compressed.read(CHUNK):
            if any(trailing):
                raise ValueError('Unexpected decompressed trailer')
    if (receipt is None or receipt.get('schema') != 2 or receipt.get('session') != session
            or receipt.get('files') != rows or receipt.get('raw_bytes') != total
            or not REQUIRED.issubset(names)):
        raise ValueError('Missing/inconsistent transport receipt')
    digest = hashlib.sha256()
    with archive_path.open('rb') as source:
        while data := source.read(CHUNK):
            digest.update(data)
    return {'status': 'PASS', 'session': session, 'files': rows, 'raw_bytes': total,
        'archive_sha256': digest.hexdigest(), 'archive_bytes': archive_path.stat().st_size,
        'transport': 'exec-stdout-gzip-tar-v2', 'chunk_bytes': CHUNK}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True)
    parser.add_argument('--root', type=Path, default=Path('/data'))
    parser.add_argument('--max-bytes', type=int, default=4 * 1024**3)
    parser.add_argument('--max-files', type=int, default=10000)
    args = parser.parse_args()
    if re.fullmatch('[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?', args.session) is None:
        raise ValueError('DNS-label session required')
    if args.max_bytes < 1 or not 4 <= args.max_files <= 10000:
        raise ValueError('Invalid export limits')
    send(args.root / args.session, sys.stdout.buffer, args.session, args.max_bytes, args.max_files)


if __name__ == '__main__':
    main()
