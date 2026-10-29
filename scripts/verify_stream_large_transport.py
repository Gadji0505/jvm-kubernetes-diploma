"""Real Linux transport stress test, explicitly not a JVM performance dataset."""
from __future__ import annotations

import hashlib
import argparse
import json
import os
import shutil
import subprocess
import tracemalloc
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
from session_archive_stream import CHUNK, receive


@contextmanager
def transport_scratch() -> Iterator[Path]:
    base = ROOT / 'artifacts/test-runs'
    directory = base / uuid.uuid4().hex
    directory.mkdir(parents=True)
    try:
        yield directory
    finally:
        if not directory.resolve().is_relative_to(base.resolve()):
            raise RuntimeError('Transport scratch escaped workspace')
        shutil.rmtree(directory)


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open('rb') as file:
        while data := file.read(CHUNK):
            result.update(data)
    return result.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/evidence/phase-7-stream-large-proof.json')
    args = parser.parse_args()
    if args.report.exists() or not args.report.resolve().is_relative_to(ROOT):
        raise ValueError('New report inside workspace required')
    imported = json.loads((ROOT / 'docs/evidence/phase-7-direct-runner-import.json').read_bytes())
    image = imported['cluster_reference']
    assert imported['status'] == 'PASS' and '@sha256:' in image
    spool = ROOT / 'artifacts/runtime/large-stream-transport' / uuid.uuid4().hex
    spool.mkdir(parents=True, exist_ok=False)
    with transport_scratch() as directory:
        root = Path(directory)
        source = root / 'transport-test-only'
        source.mkdir()
        original = ROOT / 'docs/evidence/phase-7-direct-hybrid-initial-failure'
        for file in original.iterdir():
            if file.name != 'export-manifest.json':
                shutil.copyfile(file, source / file.name)
        # Entropy defeats compression; these bytes are only a transport corpus.
        with (source / 'transport-test-only.bin').open('xb') as file:
            for _ in range(80):
                file.write(os.urandom(CHUNK))
        expected = {file.name: {'bytes': file.stat().st_size, 'sha256': digest(file)} for file in source.iterdir()}
        linux_root = '/workspace/' + root.relative_to(ROOT).as_posix()
        wrapper = """import sys,runpy,resource,json
from pathlib import Path
sys.argv=['session_archive_stream.py','--root',sys.argv[1],'--session','transport-test-only']
runpy.run_path('/workspace/scripts/session_archive_stream.py',run_name='__main__')
print(json.dumps({'sender_maxrss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
 'cgroup_memory_max':Path('/sys/fs/cgroup/memory.max').read_text().strip()}),file=sys.stderr)
"""
        command = ['docker', 'run', '--rm', '--network', 'none', '--read-only', '--user', '10001:10001',
            '--memory', '128m', '--cpus', '1', '--mount', 'type=bind,source=' + str(ROOT) + ',target=/workspace,readonly',
            '--entrypoint', 'python', image, '-c', wrapper, linux_root]
        archive = spool / 'large.tar.gz'
        with archive.open('xb') as stdout, (spool / 'linux-stderr.txt').open('xb') as stderr:
            result = subprocess.run(command, stdout=stdout, stderr=stderr, timeout=240)
        if result.returncode:
            raise RuntimeError('Linux sender failed; inspect ' + str(spool))
        linux = json.loads((spool / 'linux-stderr.txt').read_text(encoding='utf-8').strip())
        assert int(linux['cgroup_memory_max']) == 128 * 1024**2
        assert linux['sender_maxrss_kib'] < 64 * 1024
        tracemalloc.start()
        report = receive(archive, root / 'received', 'transport-test-only', 128 * 1024**2, 100)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert peak < 32 * 1024**2
        raw_bytes = report['raw_bytes']
        assert isinstance(raw_bytes, int)
        assert archive.stat().st_size > 6 * 1024**2 and raw_bytes > 64 * 1024**2
        received = {file.name: {'bytes': file.stat().st_size, 'sha256': digest(file)} for file in (root / 'received').iterdir()}
        assert expected == received
        assert expected == {file.name: {'bytes': file.stat().st_size, 'sha256': digest(file)} for file in source.iterdir()}
        report.update({'scope': '80MiB entropy payload plus recorded startup files; transport stress only, no JVM performance observations',
            'linux': linux, 'receiver_tracemalloc_peak_bytes': peak, 'source_unchanged': True,
            'receiver_files_match': True, 'image': image,
            'sender_sha256': digest(ROOT / 'scripts/session_archive_stream.py')})
        args.report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS large transport:', report['raw_bytes'], 'raw /', report['archive_bytes'],
        'compressed bytes; sender RSS KiB', linux['sender_maxrss_kib'], '; receiver Python peak', peak)


if __name__ == '__main__':
    main()
