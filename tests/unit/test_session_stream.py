"""Transport fixtures use recorded startup files, never fabricated JVM observations."""
from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from session_archive_stream import CHUNK, RECEIPT, DigestReader, receive, relative_name
from test_online import scratch_directory

INITIAL = ROOT / 'docs/evidence/phase-7-direct-hybrid-initial-failure'


def fixture(path: Path, fault: str = '') -> None:
    rows = []
    with tarfile.open(path, 'w:gz') as archive:
        for file in sorted(INITIAL.iterdir()):
            if file.name == 'export-manifest.json':
                continue
            data = file.read_bytes()
            member = tarfile.TarInfo(file.name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
            rows.append({'path': file.name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        if fault in ('traversal', 'symlink', 'duplicate'):
            name = '../escape' if fault == 'traversal' else rows[0]['path'] if fault == 'duplicate' else 'unsafe-link'
            member = tarfile.TarInfo(name)
            if fault == 'symlink':
                member.type, member.linkname = tarfile.SYMTYPE, '../outside'
            archive.addfile(member, io.BytesIO(b''))
        if fault == 'missing-receipt':
            return
        if fault == 'checksum':
            rows[0]['sha256'] = '0' * 64
        receipt = {'schema': 2, 'session': 'recorded-startup', 'files': rows, 'raw_bytes': sum(r['bytes'] for r in rows)}
        data = json.dumps(receipt).encode('utf-8')
        member = tarfile.TarInfo(RECEIPT)
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
        if fault == 'after-receipt':
            archive.addfile(tarfile.TarInfo('unexpected'), io.BytesIO(b''))


class SessionStreamTests(unittest.TestCase):
    def test_recorded_bytes_round_trip_and_compatible_manifest(self):
        with scratch_directory() as directory:
            root = Path(directory)
            fixture(root / 'fixture.gz')
            report = receive(root / 'fixture.gz', root / 'staging', 'recorded-startup', 1024**2, 100)
            self.assertEqual('PASS', report['status'])
            self.assertEqual(7, len(report['files']))
            for row in report['files']:
                self.assertEqual((INITIAL / row['path']).read_bytes(), (root / 'staging' / row['path']).read_bytes())
            with self.assertRaisesRegex(ValueError, 'must be new'):
                receive(root / 'fixture.gz', root / 'staging', 'recorded-startup', 1024**2, 100)

    def test_corruption_and_unsafe_archives_do_not_get_a_pass_report(self):
        for fault in ('traversal', 'symlink', 'duplicate', 'missing-receipt', 'checksum', 'after-receipt'):
            with self.subTest(fault=fault), scratch_directory() as directory:
                root = Path(directory)
                fixture(root / 'bad.gz', fault)
                with self.assertRaises(ValueError):
                    receive(root / 'bad.gz', root / 'partial', 'recorded-startup', 1024**2, 100)
                self.assertFalse((root / 'escape').exists())
                self.assertFalse((root / 'partial' / 'export-manifest.json').exists())

    def test_gzip_truncation_and_crc_are_checked_after_tar_end(self):
        for fault in ('truncated', 'crc'):
            with self.subTest(fault=fault), scratch_directory() as directory:
                root = Path(directory)
                path = root / 'bad.gz'
                fixture(path)
                data = bytearray(path.read_bytes())
                if fault == 'truncated':
                    del data[-8:]
                else:
                    data[-8] ^= 1
                path.write_bytes(data)
                with self.assertRaises((EOFError, OSError)):
                    receive(path, root / 'partial', 'recorded-startup', 1024**2, 100)

    def test_raw_file_count_and_session_limits(self):
        for raw_limit, file_limit, session in ((1, 100, 'recorded-startup'), (1024**2, 4, 'recorded-startup'), (1024**2, 100, 'foreign')):
            with self.subTest(limits=(raw_limit, file_limit, session)), scratch_directory() as directory:
                root = Path(directory)
                fixture(root / 'archive.gz')
                with self.assertRaises(ValueError):
                    receive(root / 'archive.gz', root / 'partial', session, raw_limit, file_limit)

    def test_cross_platform_paths_and_unbounded_reads_are_rejected(self):
        for name in ('../x', '/absolute', 'C:/x', 'a\\b', 'a//b', 'CON.txt', 'a.', 'a/../b', 'a\x00b'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                relative_name(name)
        reader = DigestReader(io.BytesIO(b'abc'))
        for size in (-1, CHUNK + 1):
            with self.assertRaises(ValueError):
                reader.read(size)
        self.assertEqual(b'abc', reader.read(3))
        self.assertEqual(hashlib.sha256(b'abc').hexdigest(), reader.digest.hexdigest())


if __name__ == '__main__':
    unittest.main()
