"""Pure independent data binding for publication; no engine/NumPy imports."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from audit_prometheus_window import array, named_pairs, number, obj, verify


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(root: Path, summary_path: Path, csv_path: Path) -> dict[str, list[float]]:
    summary = obj(json.loads(summary_path.read_bytes()))
    assert summary['status'] == 'PASS'
    expected_paths = {f'docs/evidence/phase-7-allocation-{i}/{name}' for i in (1, 2, 3)
        for name in ('allocation-proof.json', 'operations.jsonl')}
    assert {name.replace('\\', '/') for name in obj(summary['inputs_sha256'])} == expected_paths
    for raw, expected in obj(summary['inputs_sha256']).items():
        relative = Path(raw.replace('\\', '/'))
        path = (root / relative).resolve()
        assert path.is_relative_to(root.resolve()) and digest(path) == expected, 'Input source hash differs'
    with csv_path.open(encoding='utf-8', newline='') as file:
        rows = list(csv.reader(file))
    assert len(rows) == 4 and all(len(row) == 12 for row in rows)
    values: dict[str, list[float]] = {name: [] for name in
        ('allocation_mib', 'p95_ms', 'p99_ms', 'cpu_mean_cores', 'gc_pause_p99_ms', 'gc_events_increase')}
    trials = array(summary['trials'])
    assert len(trials) == 3
    for index, raw in enumerate(trials, 1):
        trial = obj(raw)
        metric = obj(trial['metrics'])
        assert trial['index'] == index and trial['accepted'] is True
        assert trial['allocation_kib'] == (1024, 4096, 16384)[index - 1]
        source = root / f'docs/evidence/phase-7-allocation-{index}'
        proof = obj(json.loads((source / 'allocation-proof.json').read_bytes()))
        assert proof['accepted'] is True and obj(proof['window'])['metrics'] == metric
        events = [obj(obj(json.loads(line))['event']) for line in (source / 'operations.jsonl').read_bytes().splitlines()]
        event, = [e for e in events if e['kind'] == 'controller_measurement']
        report = obj(event['report'])
        assert report['measurement'] == metric
        verify(report, 5.0, .002, 15.0)
        count = sum(number(obj(array(obj(series)['samples'])[0])['value'])
            for series in array(obj(named_pairs(report['results'])['gc_count'])['series']))
        assert count == trial['gc_events_increase'] and count > 0
        assert metric['scheduled'] == metric['started'] == metric['succeeded'] == 12000
        assert metric['failed'] == metric['dropped'] == metric['oom_kills'] == metric['restarts'] == 0
        expected = [trial['allocation_kib'], metric['scheduled'], metric['started'], metric['succeeded'],
            metric['failed'], metric['dropped'], number(metric['ended_at']) - number(metric['started_at']),
            metric['cpu_mean_cores'], metric['latency_p95_ms'], metric['latency_p99_ms'], metric['gc_pause_p99_ms'], count]
        assert [float(s) for s in rows[index]] == [number(v) for v in expected], 'CSV numerical source differs'
        for name, value in (('allocation_mib', number(trial['allocation_kib']) / 1024),
                ('p95_ms', metric['latency_p95_ms']), ('p99_ms', metric['latency_p99_ms']),
                ('cpu_mean_cores', metric['cpu_mean_cores']), ('gc_pause_p99_ms', metric['gc_pause_p99_ms']),
                ('gc_events_increase', count)):
            values[name].append(number(value))
    return values
