"""Verify that a later readonly export extends an earlier campaign verbatim."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
from jvm_optimizer.journal import Journal, mapping


def document(path: Path) -> dict[str, object]:
    return mapping(json.loads(path.read_bytes()), 'export document')


def validate_export(directory: Path) -> dict[str, object]:
    manifest = document(directory / 'export-manifest.json')
    assert manifest['status'] == 'PASS'
    files = manifest['files']
    assert isinstance(files, list)
    seen: set[str] = set()
    for entry in cast(list[object], files):
        row = mapping(entry, 'export file')
        name = row['path']
        assert isinstance(name, str) and name not in seen
        path = (directory / name).resolve()
        assert path.is_relative_to(directory.resolve()) and path.is_file()
        data = path.read_bytes()
        assert len(data) == row['bytes'] and hashlib.sha256(data).hexdigest() == row['sha256']
        seen.add(name)
    assert {'configuration.json', 'model.jsonl', 'trials.jsonl', 'operations.jsonl'}.issubset(seen)
    return manifest


def verify(before: Path, after: Path) -> dict[str, object]:
    old, new = validate_export(before), validate_export(after)
    audit = document(after / 'verification.json')
    assert old['session'] == new['session'] == audit['session']
    assert audit['status'] == 'PASS'
    assert (before / 'configuration.json').read_bytes() == (after / 'configuration.json').read_bytes(), 'Campaign configuration changed'
    rows: list[dict[str, object]] = []
    for name in ('operations.jsonl', 'model.jsonl', 'trials.jsonl'):
        prefix, extended = (directory / name for directory in (before, after))
        initial, final = prefix.read_bytes(), extended.read_bytes()
        assert initial.endswith(b'\n') and final.startswith(initial), ('Journal prefix changed', name)
        with Journal(prefix) as earlier, Journal(extended) as later:
            assert later.events[:len(earlier.events)] == earlier.events
            rows.append({'path': name, 'prefix_bytes': len(initial), 'final_bytes': len(final),
                'prefix_sha256': hashlib.sha256(initial).hexdigest(), 'prefix_events': len(earlier.events),
                'final_events': len(later.events)})
    # Recheck exact bytes after opening/replaying all hash chains.
    validate_export(before)
    validate_export(after)
    return {'status': 'PASS', 'session': new['session'], 'journals': rows,
        'configuration_unchanged': True,
        'scope': 'Both original exports and three hash chains verified; same campaign configuration and byte-exact preserved prefixes. Complements final physical audit, not an algorithm performance claim.'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    args = parser.parse_args()
    report = verify(args.before, args.after)
    with (args.after / 'continuity-proof.json').open('x', encoding='utf-8') as output:
        json.dump(report, output, indent=2)
        output.write('\n')
    print('PASS same campaign configuration; three byte-exact journal prefixes and export hashes preserved')


if __name__ == '__main__':
    main()
