"""Analyze audited CPU follow-up outcomes without changing the frozen recipe."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import csv
import io
import math
import statistics
from pathlib import Path
from typing import Any

from analysis.study_bundle import contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.study_telemetry import measurement_event
from analysis.warmup_statistics import ROOT, T95_DF4, percentile, require, sha
from jvm_optimizer.journal import Journal, canonical
from recovery.cpu_followup import BOUNDARY, BUNDLE, CONTINUATION, ORIGINAL, STATE, WAL, frozen, prefix_sha
from recovery.timing_suffix import FIRST, OUTPUT, SEAL, SuffixLedger


COUNTS = ('scheduled', 'started', 'succeeded', 'failed', 'dropped')
TREATMENTS = ((160, 1000), (640, 1000), (160, 2000), (640, 2000))
CONTRASTS = (
    ('warmup_at_1000m', (640, 1000), (160, 1000)),
    ('warmup_at_2000m', (640, 2000), (160, 2000)),
    ('cpu_at_160s', (160, 2000), (160, 1000)),
    ('cpu_at_640s', (640, 2000), (640, 1000)),
)


def half_latency(path: Path, metrics: dict[str, Any]) -> dict[str, Any]:
    start, end = metrics['started_at'], metrics['ended_at']
    require(math.isclose(end - start, 120, rel_tol=0, abs_tol=1e-6), 'Expected full 120s measurement')
    counts = [dict.fromkeys(COUNTS, 0) for _ in range(2)]
    latencies: list[list[float]] = [[], []]
    with path.open('rb') as stream:
        for line in stream:
            row = document(line)
            if row['kind'] != 'request' or row['phase'] != 'measure':
                continue
            scheduled = row['scheduled_at']
            require(start <= scheduled < end, 'Measured request outside its window')
            index = int(scheduled >= start + 60)
            half = counts[index]
            half['scheduled'] += 1
            if row['started_at'] is None:
                half['dropped'] += 1
            else:
                half['started'] += 1
                half['succeeded' if row['outcome'] == 'success' else 'failed'] += 1
                latencies[index].append(row['latency_ms'])
    require(all(sum(c[key] for c in counts) == metrics[key] for key in COUNTS),
            'Half-window counts differ from the audited measurement')
    require(math.isclose(percentile(latencies[0] + latencies[1]), metrics['latency_p95_ms'],
                         rel_tol=1e-10, abs_tol=1e-10), 'Recomputed full p95 differs')
    first, last = (percentile(values) if values else None for values in latencies)
    return dict(first_half_p95_ms=first, last_half_p95_ms=last,
                half_difference_last_denominator=abs(first / last - 1) if first is not None and last else None,
                half_difference_first_denominator=abs(last / first - 1) if last is not None and first else None)


def statistics_by_treatment(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    for warmup, cpu in TREATMENTS:
        group = [r for r in rows if (r['warmup_s'], r['cpu_limit_m']) == (warmup, cpu)]
        values = [r['p95_ms'] for r in group if r.get('p95_ms') is not None]
        mean = statistics.mean(values) if values else None
        sd = statistics.stdev(values) if len(values) > 1 else None
        groups.append(dict(warmup_s=warmup, cpu_limit_m=cpu, values_ms=values, n=len(values), mean_ms=mean,
                           sample_sd_ms=sd, cv=sd / mean if sd is not None and mean else None,
                           outcomes=[dict(block=r['block'], outcome=r['outcome']) for r in group]))
    return groups


def contrasts(rows: list[dict[str, Any]], blocks: tuple[int, ...]) -> list[dict[str, Any]]:
    lookup = {(r['block'], r['warmup_s'], r['cpu_limit_m']): r for r in rows}
    require(len(lookup) == len(rows), 'Duplicate block/treatment')
    result: list[dict[str, Any]] = []
    for name, numerator, denominator in CONTRASTS:
        pairs: list[dict[str, Any]] = []
        logs: list[float] = []
        for block in blocks:
            a, b = (lookup[(block, *treatment)] for treatment in (numerator, denominator))
            p_a, p_b = a.get('p95_ms'), b.get('p95_ms')
            ratio = p_a / p_b if p_a is not None and p_b is not None and p_a > 0 and p_b > 0 else None
            log_ratio = math.log(ratio) if ratio is not None else None
            if log_ratio is not None:
                logs.append(log_ratio)
            pairs.append(dict(block=block, numerator_ordinal=a['ordinal'], denominator_ordinal=b['ordinal'],
                              numerator_outcome=a['outcome'], denominator_outcome=b['outcome'],
                              ratio=ratio, log_ratio=log_ratio))
        center = statistics.mean(logs) if logs else None
        interval = None
        if len(logs) == 5 and center is not None:
            margin = T95_DF4 * statistics.stdev(logs) / math.sqrt(5)
            interval = [math.exp(center - margin), math.exp(center + margin)]
        result.append(dict(name=name, numerator=numerator, denominator=denominator, pairs=pairs,
                           n=len(logs), geometric_ratio=math.exp(center) if center is not None else None,
                           nominal_ci95=interval))
    return result


def collect() -> dict[str, Any]:
    slots = load_slots(BUNDLE)
    continuation = document(CONTINUATION.read_bytes())['static']
    binding = continuation['original_binding']
    require(binding['execution_seal_sha256'] == sha(ORIGINAL)
            and binding['archive_sha256'] == sha(BUNDLE)
            and continuation['wal_prefix_sha256'] == prefix_sha(WAL.read_bytes()), 'Recorded provenance differs')
    rows: list[dict[str, Any]] = []
    with ExitStack() as stack:
        journal = stack.enter_context(Journal(WAL))
        ledger = StudyExecutionLedger(journal, binding, contract(slots))
        frozen.prior_checks(STATE, ledger, slots)
        suffix_wal = OUTPUT / 'execution.jsonl'
        suffix_sha = None
        if suffix_wal.is_file():
            seal = document(SEAL.read_bytes())['static']
            for relative, digest in seal['files_sha256'].items():
                path = (ROOT / relative).resolve()
                require(path.is_relative_to(ROOT) and sha(path) == digest, 'Changed suffix input: ' + relative)
            suffix = stack.enter_context(Journal(suffix_wal))
            ledger = SuffixLedger(suffix, ledger, sha(SEAL))
            frozen.prior_checks(OUTPUT, ledger, slots, first_ordinal=FIRST)
            suffix_sha = sha(suffix_wal)
        for slot in slots:
            row: dict[str, Any] = dict(ordinal=slot.ordinal, block=slot.run.block, session=slot.run.session,
                warmup_s=slot.run.warmup_s, cpu_limit_m=slot.run.cpu_limit_m,
                environment=('timing_repair' if suffix_sha is not None and slot.ordinal >= FIRST else
                             'original' if slot.ordinal <= BOUNDARY else 'continuation'),
                outcome='not_started')
            rows.append(row)
            if slot.ordinal > len(ledger.states):
                continue
            state = ledger.states[slot.ordinal - 1]
            row.update(job_uid=state.job_uid, phase=state.phase, fault=state.fault,
                       outcome='faulted' if state.fault else 'pending')
            if state.phase != 'slot_audited':
                continue
            folder = (OUTPUT if slot.ordinal >= FIRST else STATE) / f'{slot.ordinal:02}'
            if slot.ordinal >= FIRST:
                receipt = document((folder / 'suffix-binding.json').read_bytes())
                require(receipt == dict(ordinal=slot.ordinal, session=slot.run.session,
                                        execution_seal_sha256=sha(SEAL)), 'Timing suffix binding differs')
            elif slot.ordinal > BOUNDARY:
                receipt = document((folder / 'continuation-binding.json').read_bytes())
                require(receipt == dict(ordinal=slot.ordinal, session=slot.run.session,
                                        continuation_seal_sha256=sha(CONTINUATION)), 'Continuation binding differs')
            path = folder / 'audit.json'
            audited = document(path.read_bytes())['window']
            metrics = audited['metrics']
            warmup = measurement_event(folder / 'session/operations.jsonl')['warmup']
            target = document((folder / 'session/actual-target.json').read_bytes())
            telemetry = document((folder / 'telemetry/audit.json').read_bytes())
            raw_logs = list((folder / 'session/requests').glob('*.requests.jsonl'))
            require(len(raw_logs) == 1, 'Expected exactly one audited request log')
            row.update(p95_ms=metrics['latency_p95_ms'], p99_ms=metrics['latency_p99_ms'],
                       outcome=audited['outcome']['category'], audit_sha256=sha(path),
                       cpu_mean_cores=metrics['cpu_mean_cores'], throttled_fraction=metrics['throttled_fraction'],
                       coverage_fraction=metrics['coverage_fraction'], oom_kills=metrics['oom_kills'],
                       restarts=metrics['restarts'], telemetry_maximum_age_s=telemetry['maximum_age_s'],
                       telemetry_audit_sha256=sha(folder / 'telemetry/audit.json'), available_processors=','.join(
                           str(pod['configuration']['availableProcessors']) for pod in target['pods']))
            row.update({f'measure_{key}': metrics[key] for key in COUNTS})
            row.update({f'warmup_{key}': warmup[key] for key in COUNTS})
            row.update(half_latency(raw_logs[0], metrics))
        return dict(scope='Calibration with host interruption in block 1 and timing repair in block 2',
                    audited_runs=sum('audit_sha256' in row for row in rows), planned_runs=len(slots),
                    wal_sha256=sha(WAL), original_seal_sha256=sha(ORIGINAL),
                    suffix_wal_sha256=suffix_sha, suffix_seal_sha256=sha(SEAL) if suffix_sha is not None else None,
                    continuation_seal_sha256=sha(CONTINUATION), analysis_source_sha256=sha(Path(__file__)),
                    rows=rows, treatments=statistics_by_treatment(rows),
                    contrasts=contrasts(rows, (1, 2, 3, 4, 5)),
                    sensitivity_without_block_1=contrasts(rows, (2, 3, 4, 5)),
                    sensitivity_after_timing_repair=contrasts(rows, (3, 4, 5)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New directory for JSON and CSV')
    args = parser.parse_args()
    require(args.output.resolve().is_relative_to(ROOT) and not args.output.exists(),
            'New output directory inside the workspace required')
    report = collect()
    args.output.mkdir(exist_ok=False)
    exact_file(args.output / 'summary.json', canonical(report) + b'\n')
    rows = report['rows']
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
    writer.writeheader()
    writer.writerows(rows)
    exact_file(args.output / 'runs.csv', stream.getvalue().encode('utf-8'))
    print(f"{report['audited_runs']}/{report['planned_runs']} audited rows written")


if __name__ == '__main__':
    main()
