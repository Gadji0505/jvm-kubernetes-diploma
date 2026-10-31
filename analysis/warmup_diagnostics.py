"""Postcollection, descriptive time bins of every 160s reference deployment.

This is an explicitly post-hoc diagnostic, not a new warmup acceptance rule.
Run: python -m analysis.warmup_diagnostics
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from analysis.warmup_statistics import ROOT, percentile, require, sha


def request_bins(path: Path, phases: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, int], dict[str, Any]] = {}
    for phase, summary in phases.items():
        duration = summary['offered_end_at'] - summary['started_at']
        require(duration > 0 and math.isclose(duration % 10, 0, abs_tol=1e-6), 'Expected whole 10s bins')
        for index in range(round(duration / 10)):
            buckets[phase, index] = dict(phase=phase, bin_index=index, offset_start_s=index * 10,
                scheduled=0, started=0, succeeded=0, failed=0, dropped=0,
                dropped_late=0, dropped_concurrency=0, latencies=[], lags=[], elapsed=[])
    seen_summary = False
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['kind'] == 'summary':
                require(not seen_summary and row['warmup'] == phases['warmup']
                        and row['measured'] == phases['measure'], 'Raw/operation summary mismatch')
                seen_summary = True
            if row['kind'] != 'request':
                continue
            phase = row['phase']
            require(phase in phases, 'Unexpected request phase')
            offset = row['scheduled_at'] - phases[phase]['started_at']
            require(0 <= offset < phases[phase]['offered_end_at'] - phases[phase]['started_at'], 'Request outside phase')
            item = buckets[phase, math.floor(offset / 10)]
            item['scheduled'] += 1
            if row['started_at'] is None:
                require(row['outcome'] in ('dropped_late', 'dropped_concurrency')
                        and row['latency_ms'] is None, 'Invalid drop')
                item['dropped'] += 1
                item[row['outcome']] += 1
            else:
                latency, lag = row['latency_ms'], row['scheduler_lag_ms']
                require(math.isfinite(latency) and math.isfinite(lag) and latency >= lag >= 0,
                        'Invalid latency decomposition')
                require(abs((row['finished_at'] - row['started_at']) * 1000 - (latency - lag)) < .01,
                        'Client elapsed timestamp mismatch')
                item['started'] += 1
                item['succeeded' if row['outcome'] == 'success' else 'failed'] += 1
                item['latencies'].append(latency)
                item['lags'].append(lag)
                item['elapsed'].append(latency - lag)
    require(seen_summary, 'Missing raw summary')
    for phase, summary in phases.items():
        subset = [value for (name, _), value in buckets.items() if name == phase]
        for key in ('scheduled', 'started', 'succeeded', 'failed', 'dropped'):
            require(sum(b[key] for b in subset) == summary[key], f'Phase count mismatch {phase}/{key}')
        latencies = [value for bucket in subset for value in bucket['latencies']]
        require(math.isclose(percentile(latencies), summary['p95_ms'], rel_tol=1e-10, abs_tol=1e-10),
                'Phase p95 mismatch')
    result: list[dict[str, Any]] = []
    for item in buckets.values():
        latencies, lags, elapsed = (item.pop(key) for key in ('latencies', 'lags', 'elapsed'))
        result.append(dict(item, p95_ms=percentile(latencies) if latencies else None,
                           scheduler_lag_p95_started_ms=percentile(lags) if lags else None,
                           client_elapsed_p95_ms=percentile(elapsed) if elapsed else None,
                           completion=item['succeeded'] / item['scheduled'] if item['scheduled'] else None,
                           started_rps=item['started'] / 10))
    return result


def prometheus_points(report: dict[str, Any]) -> list[dict[str, Any]]:
    results = dict(report['results'])
    queries = dict(report['queries'])
    require('[30s]' in queries['cpu'] and '[30s]' in queries['throttle'], 'Unexpected rate window')
    names = ('cpu', 'throttle', 'heap', 'memory')
    pods = {pod['name'] for pod in report['scope']['pods']}
    require(len(pods) == 2, 'Expected two reference Pods')
    matrices: dict[str, dict[str, dict[float, float]]] = {}
    for name in names:
        matrix: dict[str, dict[float, float]] = {}
        for series in results[name]['series']:
            pod = dict(series['labels'])['pod']
            require(pod in pods and pod not in matrix, 'Duplicate or foreign Pod')
            samples: dict[float, float] = {}
            for sample in series['samples']:
                timestamp, value = sample['timestamp'], sample['value']
                require(timestamp not in samples and math.isfinite(value) and value >= 0, 'Invalid metric sample')
                if name == 'throttle':
                    require(value <= 1, 'Invalid throttled periods fraction')
                samples[timestamp] = value
            matrix[pod] = samples
        require(set(matrix) == pods, 'Missing Pod metric')
        matrices[name] = matrix
    times = set(next(iter(matrices['cpu'].values())))
    require(len(times) == report['expected_steps'] == report['complete_steps'] == 13, 'Incomplete metric grid')
    require(all(set(samples) == times for matrix in matrices.values() for samples in matrix.values()), 'Unequal metric grid')
    start = report['measurement']['started_at']
    result: list[dict[str, Any]] = []
    for index, timestamp in enumerate(sorted(times)):
        require(abs(timestamp - start - 5 * index) <= .001, 'Off-grid metric timestamp')
        total = {name: sum(matrix[pod][timestamp] for pod in pods) for name, matrix in matrices.items()}
        result.append(dict(timestamp=timestamp, offset_s=timestamp - start,
                           cpu_cores=total['cpu'], heap_mib=total['heap'] / 2**20,
                           memory_mib=total['memory'] / 2**20,
                           max_pod_throttled_periods_fraction=max(matrices['throttle'][pod][timestamp] for pod in pods)))
    return result


def analyze(root: Path = ROOT) -> dict[str, Any]:
    statistics_path = root / 'outputs/warmup-analysis/statistics.json'
    statistics = json.loads(statistics_path.read_bytes())
    require(sha(root / 'analysis/warmup_statistics.py') == statistics['analysis_source_sha256'], 'Changed statistics code')
    require(statistics['status'] == 'PASS' and len(statistics['runs']) == 30, 'Incomplete statistics')
    sources: dict[str, str] = {}
    runs: list[dict[str, Any]] = []
    for run in statistics['runs']:
        if run['warmup_s'] != 160:
            continue
        directory = root / 'docs/evidence/phase-7-warmup-v2' / f"{run['ordinal']:02}" / 'session'
        operation_path = directory / 'operations.jsonl'
        request_paths = list((directory / 'requests').glob('*.requests.jsonl'))
        require(len(request_paths) == 1, 'Expected one baseline raw stream')
        for path in [operation_path, *request_paths]:
            relative = path.relative_to(root).as_posix()
            digest = sha(path)
            require(digest == statistics['sources_sha256'][relative], 'Changed diagnostic input')
            sources[relative] = digest
        events = [json.loads(line)['event'] for line in operation_path.read_bytes().splitlines()]
        measurements = [e for e in events if e['kind'] == 'controller_measurement']
        require(len(measurements) == 1, 'Expected one baseline measurement')
        event = measurements[0]
        require(event['load']['p95_ms'] == run['p95_ms'], 'Unexpected measurement')
        runs.append(dict(ordinal=run['ordinal'], block=run['block'], workload=run['workload'],
                         bins=request_bins(request_paths[0], {'warmup': event['warmup'], 'measure': event['load']}),
                         metric_points=prometheus_points(event['report']),
                         original_queries=event['report']['queries'],
                         whole_window_gc_pause_p99_ms=event['report']['measurement']['gc_pause_p99_ms'],
                         warmup_summary=event['warmup'], measurement_summary=event['load']))
    require({(r['block'], r['workload']) for r in runs} == {(b, w) for b in range(1, 6) for w in ('CPU', 'ALLOCATION')},
            'Missing reference run')
    canonical = json.dumps(statistics, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return dict(status='PASS', statistics_canonical_sha256=hashlib.sha256(canonical).hexdigest(),
                sources_sha256=sources, runs=runs,
                scope='Post-hoc descriptive diagnostic of all ten reference runs; no new acceptance criterion or causal identification.',
                limitations=['Client elapsed includes HTTP/network/server/queue time; it is not isolated service execution time.',
                             'Quantiles of latency components are not additive.',
                             'Prometheus CPU/throttle rates use overlapping 30s windows on a 5s grid; they do not measure independent 10s bins.',
                             'No time-resolved JIT or individual GC-pause evidence was collected in these reports.',
                             'Shared Docker VM and temporal blocks do not establish independent physical hosts.'])


def main() -> None:
    result = analyze()
    result['analysis_source_sha256'] = sha(Path(__file__))
    output = ROOT / 'outputs/warmup-diagnostics'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'diagnostics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    rows = [dict(ordinal=run['ordinal'], block=run['block'], workload=run['workload'], **bucket)
            for run in result['runs'] for bucket in run['bins']]
    with (output / 'request-bins.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = ['# Диагностика всех опорных запусков 160 секунд', '',
             'Пересчёт: `python -m analysis.warmup_diagnostics`. Источники и SHA-256: '
             '[diagnostics.json](diagnostics.json); все 220 интервалов: [request-bins.csv](request-bins.csv). '
             'Это анализ после сбора данных; он не меняет критерий выбора прогрева.', '',
             '| Блок | Нагрузка | Шесть p95 по 10 с измерения, мс | p95 scheduler lag: min–max, мс | CPU samples: min–max, cores | Max throttled periods fraction |',
             '|---:|---|---|---|---|---:|']
    for run in sorted(result['runs'], key=lambda r: (r['workload'], r['block'])):
        bins = [b for b in run['bins'] if b['phase'] == 'measure']
        p95 = ', '.join(f"{b['p95_ms']:.2f}" for b in bins)
        lag = [b['scheduler_lag_p95_started_ms'] for b in bins]
        cpu = [p['cpu_cores'] for p in run['metric_points']]
        throttle = max(p['max_pod_throttled_periods_fraction'] for p in run['metric_points'])
        lines.append(f"|{run['block']}|{run['workload']}|{p95}|{min(lag):.3f}–{max(lag):.3f}|"
                     f"{min(cpu):.3f}–{max(cpu):.3f}|{throttle:.4f}|")
    lines += ['', 'HTTP bins относятся к scheduled timestamps; начатые ошибочные запросы входят в latency. '
              'Файлы содержат также warmup bins, отдельные drops/error counts, completion и client elapsed p95. '
              'Client elapsed = latency − scheduler lag для каждого запроса; это HTTP/network/queue/server время '
              'после запуска клиента, а не изолированное время исполнения серверного метода. '
              'Percentile отдельных компонент не складываются в percentile суммы.', '',
              'CPU и throttle показаны по исходной сетке Prometheus: 13 точек, шаг 5 секунд, '
              'rate window 30 секунд. Перекрывающиеся rate windows не являются независимыми '
              '10-секундными измерениями. Throttle — доля CFS periods с ограничением, '
              'а не доля потерянного wall time и не процент замедления.', '',
              'В CPU измерительных окнах нет drops или ошибок, но p95 меняется в обе стороны. '
              'Колебания сохраняются и в client elapsed; scheduler lag p95 близок к 1.1 мс. '
              'Одновременно присутствует throttling. Причина колебаний не идентифицирована: '
              'для этого нужны дополнительные наблюдения или контролируемое вмешательство. '
              'В сохранённых отчётах отсутствуют временные ряды JIT и отдельных GC pauses.', '',
              'Семантика CPU quota/period и счётчиков: '
              '[Linux CFS bandwidth control](https://docs.kernel.org/scheduler/sched-bwc.html), '
              '[cgroup v2 CPU](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpu). '
              'В документации CFS имена файлов v1 не следует переносить на v2: '
              'для v2 применяются cpu.max и cpu.stat. Источники проверены 2026-10-31.', '']
    (output / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    print('PASS', len(result['runs']), 'reference runs;', len(rows), 'request bins; no new cluster writes')


if __name__ == '__main__':
    main()
