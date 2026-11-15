"""Prospective per-slot JIT/GC capture and independent counter/age audit.

Capture immediately after terminal export and before slot_audited. Absence of a
GC timer is unknown, never zero. No original historical recipe/output is changed.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from analysis.audit_historical_telemetry import COUNTERS, key, matrix, observed_increment
from analysis.capture_historical_telemetry import METRICS, selector
from analysis.study_bundle import StudySlot, document
from analysis.study_execution import stamp
from analysis.study_files import exact_file
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.configuration import load_configuration
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.prometheus import range_grid


def query_plan(reference: dict[str, Any]) -> list[tuple[str, str]]:
    pods, jvms = reference['pods'], reference['jvm_run_ids']
    require(len(pods) == len(set(pods)) == len(jvms) == len(set(jvms)) == 2, 'Two distinct Pod/JVM identities required')
    require(all(isinstance(v, str) and re.fullmatch('[a-zA-Z0-9_-]{1,253}', v) for v in (*pods, *jvms)), 'Unsafe selector identity')
    values = selector('', pods, jvms).replace('{', '{__name__=~' + json.dumps('|'.join(METRICS)) + ',', 1)
    return [('values', values)] + [(m + '-age', 'time() - timestamp(' + selector(m, pods, jvms) + ')') for m in METRICS]


def capture_queries(reference: dict[str, Any], directory: Path) -> dict[str, Any]:
    """Read-only queries with byte-exact exclusive outputs; partial capture stops."""
    plan = query_plan(reference)
    require(stamp(reference['start']) < stamp(reference['end']) and reference['step'] == 5, 'Invalid query interval/grid')
    require(directory.resolve().is_relative_to(ROOT) and not directory.exists(), 'New workspace capture directory required')
    directory.mkdir(parents=True, exist_ok=False)
    receipt: dict[str, Any] = dict(reference, status='CAPTURING', queries=[], capture_source_sha256=sha(Path(__file__)),
                                  started_at=dt.datetime.now(dt.timezone.utc).isoformat())
    try:
        for name, query in plan:
            params = urllib.parse.urlencode(dict(query=query, start=reference['start'], end=reference['end'], step=5))
            url = '/api/v1/namespaces/monitoring/services/jvm-monitoring-prometheus:9090/proxy/api/v1/query_range?' + params
            result = subprocess.run(['kubectl', '--kubeconfig', str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'),
                '--context', 'kind-jvm-opt', '--request-timeout=15s', 'get', '--raw', url], capture_output=True, timeout=25,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            path = directory / (name + '.json')
            exact_file(path, result.stdout)
            row: dict[str, Any] = dict(name=name, query=query, file=path.name, sha256=sha(path), exit_code=result.returncode,
                stderr=result.stderr.decode('utf-8'), observed_at=dt.datetime.now(dt.timezone.utc).isoformat())
            receipt['queries'].append(row)
            require(result.returncode == 0 and len(result.stdout) <= 8 * 1024**2, 'Query transport failed/exceeded response budget')
            raw = document(result.stdout)
            require(raw['status'] == 'success' and raw['data']['resultType'] == 'matrix', 'Unexpected Prometheus response')
            row.update(series=len(raw['data']['result']), samples=sum(len(s['values']) for s in raw['data']['result']),
                       warnings=raw.get('warnings', []), infos=raw.get('infos', []))
            require(not row['stderr'] and not row['warnings'] and not row['infos'], 'Query warnings/stderr require diagnosis')
        receipt.update(status='CAPTURED_REQUIRES_AUDIT', completed_at=dt.datetime.now(dt.timezone.utc).isoformat())
        exact_file(directory / 'receipt.json', canonical(receipt) + b'\n')
    except BaseException as error:
        receipt.update(status='CAPTURE_FAILED', error_type=type(error).__name__, error=str(error))
        exact_file(directory / 'failure.json', canonical(receipt) + b'\n')
        raise
    return receipt


def phase_windows_utc(event: dict[str, Any]) -> tuple[float, float, float, float]:
    measured = event['report'].get('query_window_utc')
    if measured is None:
        warmup = event['warmup']
        load = event['load']
        return (stamp(warmup['started_at']), stamp(warmup['offered_end_at']),
                stamp(load['started_at']), stamp(load['offered_end_at']))
    start, warm_end = map(stamp, event['warmup_window_utc'])
    measure, end = map(stamp, measured)
    return start, warm_end, measure, end


def audit_responses(reference: dict[str, Any], directory: Path, event: dict[str, Any],
                    *, max_age_s: float = 30.0) -> dict[str, Any]:
    """Counter source timestamps, scope and phase geometry; no rate extrapolation."""
    start, end, measure = stamp(reference['start']), stamp(reference['end']), stamp(reference['measure_start'])
    expected_start, warm_end, expected_measure, expected_end = phase_windows_utc(event)
    require(start == expected_start < warm_end <= measure < end
            and end == expected_end and measure == expected_measure
            and reference['step'] == 5, 'Changed time binding')
    require(type(max_age_s) in (int, float) and math.isfinite(max_age_s) and 0 < max_age_s <= 30, 'Invalid freshness budget')
    pods = event['report']['scope']['pods']
    expected = {p['name']: (p['uid'], p['jvm_run_id']) for p in pods}
    require(len(pods) == len(expected) == 2 and set(reference['pods']) == set(expected)
            and set(reference['jvm_run_ids']) == {v[1] for v in expected.values()}, 'Changed Pod/JVM binding')
    plan = dict(query_plan(reference))
    queries = {q['name']: q for q in reference['queries']}
    require(len(queries) == len(reference['queries']) == 6 and set(queries) == set(plan)
            and len({q['file'] for q in queries.values()}) == 6, 'Incomplete/duplicate query set')
    documents: dict[str, dict[str, Any]] = {}
    for name, receipt in queries.items():
        path = (directory / receipt['file']).resolve()
        require(path.is_relative_to(directory.resolve()) and receipt['query'] == plan[name], 'Changed query/path')
        require(sha(path) == receipt['sha256'] and receipt['exit_code'] == 0
                and not receipt['stderr'] and not receipt['warnings'] and not receipt['infos'], 'Changed/failed query source')
        raw = document(path.read_bytes())
        require(receipt['series'] == len(raw['data']['result'])
                and receipt['samples'] == sum(len(s['values']) for s in raw['data']['result']), 'Changed query counts')
        documents[name] = raw
    grid_start, grid_end = start, end
    if event['report'].get('query_window_utc') is not None:
        first_ms, interval_ms, steps = range_grid(start, end, 5)
        grid_start = first_ms / 1000
        # Preserve the inclusive final point when the legacy matrix subtracts floats.
        grid_end = math.nextafter((first_ms + (steps - 1) * interval_ms) / 1000, math.inf)
    else:
        steps = math.floor((end - start) / 5) + 1
    values = matrix(documents['values'], grid_start, grid_end)
    ages: dict[str, Any] = {}
    for name in METRICS:
        age_matrix = matrix(documents[name + '-age'], grid_start, grid_end)
        ages[name] = {key(dict(labels)): samples for labels, samples in age_matrix.items()}
        require(len(ages[name]) == len(age_matrix), 'Duplicate age identity')
    full_grid = set(range(steps))
    midpoint = measure + (end - measure) / 2
    windows = dict(warmup=(start, warm_end), measure=(measure, end), first_half=(measure, midpoint), last_half=(midpoint, end))
    seen: dict[str, set[Any]] = {name:set() for name in METRICS}
    series_result: list[dict[str, Any]] = []
    maximum_age = 0.0
    for labels_tuple, samples in values.items():
        labels = dict(labels_tuple)
        points: list[dict[str, float]] = []
        name = labels['__name__']
        require(name in METRICS and labels['namespace'] == 'jvm-opt' and labels['job'] == 'target'
                and labels['container'] == 'target', 'Foreign metric scope')
        require(labels['pod'] in expected and (labels['pod_uid'], labels['jvm_run_id']) == expected[labels['pod']], 'Foreign Pod/JVM identity')
        identity = key(labels)
        require(identity in ages[name] and set(samples) == set(ages[name][identity]), 'Value/age grid mismatch')
        seen[name].add(identity)
        if name not in METRICS[1:3]:
            require(set(samples) == full_grid, 'Incomplete non-GC grid')
        previous_value, previous_scrape = -math.inf, -math.inf
        for index, (timestamp, value) in samples.items():
            age_timestamp, age = ages[name][identity][index]
            require(timestamp == age_timestamp and 0 <= age <= max_age_s, 'Stale/invalid source age')
            scrape = timestamp - age
            require(scrape >= previous_scrape - .001 and value >= 0, 'Invalid source time/value')
            if name in COUNTERS:
                require(value >= previous_value, 'Counter reset')
                if points and abs(scrape - previous_scrape) < .0001:
                    require(value == previous_value, 'Value changed without new scrape')
            if name == 'jvm_gc_pause_seconds_count':
                require(value.is_integer(), 'Noninteger GC count')
            if name == 'jvm_threads_live_threads':
                require(value.is_integer() and value > 0, 'Invalid live thread count')
            if name == 'process_start_time_seconds':
                require(0 < value <= start and (not points or value == previous_value), 'Changed process start')
            points.append(dict(evaluation_at=timestamp, scrape_at=scrape, age_s=age, value=value))
            previous_value, previous_scrape = value, scrape
            maximum_age = max(maximum_age, age)
        intervals = {label:observed_increment(points, *bounds) for label,bounds in windows.items()} if name in COUNTERS else {}
        series_result.append(dict(metric=name, labels=labels, missing_grid_points=len(full_grid - set(samples)),
                                  points=points, intervals=intervals))
    require(all(seen[name] == set(ages[name]) for name in METRICS), 'Unmatched age series')
    for name in (METRICS[0], *METRICS[3:]):
        require(len(seen[name]) == 2 and {dict(k)['pod'] for k in seen[name]} == set(expected), 'Missing/duplicate per-Pod metric')
    require(seen[METRICS[1]] == seen[METRICS[2]], 'Unpaired GC count/sum labels')
    for identity in seen[METRICS[1]]:
        require(ages[METRICS[1]][identity] == ages[METRICS[2]][identity], 'GC count/sum scrape mismatch')
    missing_gc = sorted(set(expected) - {dict(k)['pod'] for k in seen[METRICS[1]]})
    aggregates: dict[str, Any] = {}
    for name in sorted(COUNTERS):
        members = [s for s in series_result if s['metric'] == name]
        complete = not missing_gc or name == METRICS[0]
        aggregates[name] = {}
        for interval in windows:
            selected = [s['intervals'][interval] for s in members]
            available = complete and bool(selected) and all(s['delta'] is not None for s in selected)
            aggregates[name][interval] = dict(observed_delta_sum=sum(s['delta'] for s in selected) if available else None,
                available_series=sum(s['delta'] is not None for s in selected), expected_series=len(members), complete_cohort=complete,
                observed_spans_s=[s.get('observed_span_s') for s in selected],
                interpretation='Observed scrape intervals only; missing GC remains unknown; no boundary extrapolation.')
    return dict(status='PASS', maximum_age_s=maximum_age, measurement_s=end-measure, half_window_s=(end-measure)/2,
        windows=windows, unobserved_gc_pods=missing_gc, series=series_result, counter_summaries=aggregates)


def measurement_event(operations: Path) -> dict[str, Any]:
    require(operations.is_file(), 'Missing terminal operations journal')
    with Journal(operations) as journal:
        events = journal.events
    measurements = [event for event in events if event['kind'] == 'controller_measurement']
    require(len(measurements) == 1, 'Exactly one complete baseline measurement required')
    return measurements[0]


def capture_slot(prepared: StudySlot, session: Path, directory: Path) -> dict[str, Any]:
    require(load_configuration(session / 'configuration.json').canonical_bytes == prepared.configuration.canonical_bytes, 'Frozen slot policy differs')
    operations = session / 'operations.jsonl'
    event = measurement_event(operations)
    warmup, load = event['warmup'], event['load']
    require(warmup['offered_end_at'] - warmup['started_at'] == prepared.run.warmup_s
            and load['offered_end_at'] - load['started_at'] == 120
            and warmup['scheduled'] == prepared.run.warmup_s * 400 and load['scheduled'] == 48000, 'Frozen traffic geometry differs')
    scope = event['report']['scope']['pods']
    start, _, measure, end = phase_windows_utc(event)
    reference = dict(ordinal=prepared.ordinal, session=prepared.run.session, archive_sha256=prepared.archive_sha256,
        operations_sha256=sha(operations), policy_sha256=sha(session / 'configuration.json'),
        start=start, end=end, measure_start=measure, step=5,
        pods=[p['name'] for p in scope], jvm_run_ids=[p['jvm_run_id'] for p in scope])
    if directory.exists():
        receipt = document((directory / 'receipt.json').read_bytes())  # Missing/partial receipt is a stop, not a new query.
        require(all(receipt[key] == value for key,value in reference.items()), 'Retained telemetry belongs to another slot')
    else:
        receipt = capture_queries(reference, directory)
    require(receipt['status'] == 'CAPTURED_REQUIRES_AUDIT'
            and receipt['capture_source_sha256'] == sha(Path(__file__)), 'Changed/unfinished capture recipe')
    result = audit_responses(receipt, directory, event, max_age_s=prepared.configuration.execution.window.max_sample_age_s)
    result.update(receipt_sha256=sha(directory / 'receipt.json'), operations_sha256=sha(operations),
                  audit_source_sha256=sha(Path(__file__)), scope='Prospective per-slot supplementary telemetry; not causal attribution.')
    exact_file(directory / 'audit.json', canonical(result) + b'\n')
    return result
