"""Independent numerical audit of supplementary, post-hoc JIT/GC telemetry.

No API calls or raw-file changes. Counter increments use actual scrape timestamps
inside an interval; they are not extrapolated to its boundaries or missing values.
"""
from __future__ import annotations

import json
import math
import zipfile
from pathlib import Path
from typing import Any

from analysis.capture_historical_telemetry import METRICS, selector
from analysis.warmup_statistics import ROOT, require, sha

LabelKey = tuple[tuple[str, str], ...]
MAX_AGE_S = 30.0  # Same freshness budget as the original measurement policy.
COUNTERS = set(METRICS[:3])


def key(labels: dict[str, str]) -> LabelKey:
    return tuple(sorted((name, value) for name, value in labels.items() if name != '__name__'))


def matrix(raw: dict[str, Any], start: float, end: float) -> dict[LabelKey, dict[int, tuple[float, float]]]:
    require(raw['status'] == 'success' and raw['data']['resultType'] == 'matrix', 'Invalid matrix response')
    require(not raw.get('warnings') and not raw.get('infos'), 'Response warnings/infos')
    result: dict[LabelKey, dict[int, tuple[float, float]]] = {}
    for series in raw['data']['result']:
        labels = series['metric']
        require(all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items()), 'Invalid labels')
        identity = tuple(sorted(labels.items()))
        require(identity not in result, 'Duplicate series')
        points: dict[int, tuple[float, float]] = {}
        for timestamp, raw_value in series['values']:
            value = float(raw_value)
            require(math.isfinite(timestamp) and math.isfinite(value), 'Nonfinite sample')
            index = round((timestamp - start) / 5)
            require(0 <= index <= math.floor((end - start) / 5) and abs(timestamp - start - index * 5) <= .001,
                    'Off-grid sample')
            require(index not in points and (not points or index > max(points)), 'Duplicate/unordered sample')
            points[index] = (timestamp, value)
        require(bool(points), 'Empty series')
        result[identity] = points
    return result


def observed_increment(points: list[dict[str, float]], start: float, end: float) -> dict[str, Any]:
    inside = [p for p in points if start <= p['scrape_at'] <= end]
    samples: list[dict[str, float]] = []
    for point in sorted(inside, key=lambda p: p['scrape_at']):
        if samples and abs(point['scrape_at'] - samples[-1]['scrape_at']) < .0001:
            require(point['value'] == samples[-1]['value'], 'Different values from same scrape')
        else:
            samples.append(point)
    if len(samples) < 2:
        return dict(status='insufficient_observed_scrapes', delta=None, distinct_scrapes=len(samples))
    first, last = samples[0], samples[-1]
    require(all(first['value'] <= second['value'] for first, second in zip(samples, samples[1:])),
            'Counter reset inside interval')
    return dict(status='observed_partial_interval', delta=last['value'] - first['value'],
                first_scrape_at=first['scrape_at'], last_scrape_at=last['scrape_at'],
                observed_span_s=last['scrape_at'] - first['scrape_at'], distinct_scrapes=len(samples))


def audit_reference(reference: dict[str, Any], directory: Path, event: dict[str, Any]) -> dict[str, Any]:
    start, end = reference['start'], reference['end']
    require(reference['step'] == 5 and start == event['warmup']['started_at']
            and end == event['load']['offered_end_at']
            and reference['measure_start'] == event['load']['started_at'], 'Changed time binding')
    scope = event['report']['scope']['pods']
    expected = {p['name']: (p['uid'], p['jvm_run_id']) for p in scope}
    require(len(expected) == 2 and set(reference['pods']) == set(expected)
            and set(reference['jvm_run_ids']) == {v[1] for v in expected.values()}, 'Changed cohort binding')
    queries = {q['name']: q for q in reference['queries']}
    require(len(queries) == len(reference['queries']) == 6
            and set(queries) == {'values', *(m + '-age' for m in METRICS)}, 'Incomplete query set')
    all_selector = selector('', reference['pods'], reference['jvm_run_ids']).replace(
        '{', '{__name__=~' + json.dumps('|'.join(METRICS)) + ',', 1)
    require(queries['values']['query'] == all_selector, 'Changed values selector')
    documents: dict[str, dict[str, Any]] = {}
    for name, receipt in queries.items():
        path = (directory / receipt['file']).resolve()
        require(path.is_relative_to(directory.resolve()), 'Unsafe archive path')
        require(sha(path) == receipt['sha256'] and receipt['exit_code'] == 0
                and not receipt['stderr'] and not receipt['warnings'] and not receipt['infos'], 'Changed/failed source')
        raw = json.loads(path.read_bytes())
        require(receipt['series'] == len(raw['data']['result'])
                and receipt['samples'] == sum(len(s['values']) for s in raw['data']['result']), 'Changed response counts')
        documents[name] = raw
    values = matrix(documents['values'], start, end)
    ages: dict[str, dict[LabelKey, dict[int, tuple[float, float]]]] = {}
    for name in METRICS:
        require(queries[name + '-age']['query'] == 'time() - timestamp(' + selector(name, reference['pods'], reference['jvm_run_ids']) + ')',
                'Changed age selector')
        age_matrix = matrix(documents[name + '-age'], start, end)
        ages[name] = {key(dict(labels)): samples for labels, samples in age_matrix.items()}
        require(len(ages[name]) == len(age_matrix), 'Duplicate age identity after dropping metric name')
    full_grid = set(range(math.floor((end - start) / 5) + 1))
    series_result: list[dict[str, Any]] = []
    seen: dict[str, set[LabelKey]] = {m: set() for m in METRICS}
    maximum_age = 0.0
    for labels_tuple, samples in values.items():
        labels = dict(labels_tuple)
        name = labels['__name__']
        require(name in METRICS and labels['namespace'] == 'jvm-opt' and labels['job'] == 'target'
                and labels['container'] == 'target', 'Foreign metric scope')
        pod = labels['pod']
        require(pod in expected and (labels['pod_uid'], labels['jvm_run_id']) == expected[pod], 'Foreign Pod/JVM identity')
        identity = key(labels)
        require(identity in ages[name] and set(samples) == set(ages[name][identity]), 'Value/age grid mismatch')
        seen[name].add(identity)
        if name not in ('jvm_gc_pause_seconds_count', 'jvm_gc_pause_seconds_sum'):
            require(set(samples) == full_grid, 'Incomplete non-GC grid')
        points: list[dict[str, float]] = []
        previous_value, previous_scrape = -math.inf, -math.inf
        for index, (timestamp, value) in samples.items():
            age_timestamp, age = ages[name][identity][index]
            require(timestamp == age_timestamp and 0 <= age <= MAX_AGE_S, 'Stale or invalid source age')
            scrape = timestamp - age
            require(scrape >= previous_scrape - .001 and value >= 0, 'Invalid source time/value')
            if name in COUNTERS:
                require(value >= previous_value, 'Counter reset')
                if points and abs(scrape - previous_scrape) < .0001:
                    require(value == previous_value, 'Value changed without new scrape')
            if name == 'jvm_gc_pause_seconds_count':
                require(value.is_integer(), 'Noninteger GC count')
            if name == 'process_start_time_seconds':
                require(0 < value <= start and (not points or value == previous_value), 'Changed process start')
            points.append(dict(evaluation_at=timestamp, scrape_at=scrape, age_s=age, value=value))
            previous_value, previous_scrape = value, scrape
            maximum_age = max(maximum_age, age)
        windows: dict[str, tuple[float, float]] = {'warmup': (start, event['warmup']['offered_end_at']),
            'measure': (reference['measure_start'], end),
            'first_half': (reference['measure_start'], reference['measure_start'] + 30),
            'last_half': (reference['measure_start'] + 30, end)}
        intervals = {label: observed_increment(points, *bounds) for label, bounds in windows.items()} if name in COUNTERS else {}
        series_result.append(dict(metric=name, labels=labels, missing_grid_points=len(full_grid - set(samples)),
                                   points=points, intervals=intervals))
    require(all(seen[name] == set(ages[name]) for name in METRICS), 'Unmatched age series')
    for name in METRICS:
        require({dict(k)['pod'] for k in seen[name]} == set(expected), 'Missing metric for a Pod')
    for name in ('jvm_compilation_time_ms_total', 'process_start_time_seconds', 'jvm_threads_live_threads'):
        require(len(seen[name]) == 2, 'Unexpected duplicate per-Pod metric')
    gc_count = {key({k: v for k, v in dict(labels).items() if k != '__name__'}) for labels in values
                if dict(labels)['__name__'] == 'jvm_gc_pause_seconds_count'}
    gc_sum = {key({k: v for k, v in dict(labels).items() if k != '__name__'}) for labels in values
              if dict(labels)['__name__'] == 'jvm_gc_pause_seconds_sum'}
    require(gc_count == gc_sum, 'Unpaired GC count/sum labels')
    for identity in gc_count:
        require(ages['jvm_gc_pause_seconds_count'][identity] == ages['jvm_gc_pause_seconds_sum'][identity],
                'GC count/sum observed at different scrapes')
    aggregates: dict[str, Any] = {}
    for name in sorted(COUNTERS):
        members = [s for s in series_result if s['metric'] == name]
        aggregates[name] = {}
        for interval in ('warmup', 'measure', 'first_half', 'last_half'):
            selected = [s['intervals'][interval] for s in members]
            available = all(s['delta'] is not None for s in selected)
            aggregates[name][interval] = dict(observed_delta_sum=sum(s['delta'] for s in selected) if available else None,
                available_series=sum(s['delta'] is not None for s in selected), expected_series=len(members),
                observed_spans_s=[s.get('observed_span_s') for s in selected],
                interpretation='Sum over per-series retained scrape intervals inside the requested window; no boundary extrapolation.')
    return dict(ordinal=reference['ordinal'], block=reference['block'], workload=reference['workload'],
                status='PASS', maximum_age_s=maximum_age, series=series_result, counter_summaries=aggregates)


def analyze(root: Path = ROOT) -> dict[str, Any]:
    directory = root / 'docs/evidence/phase-7-historical-telemetry'
    receipt_path = directory / 'receipt.json'
    receipt = json.loads(receipt_path.read_bytes())
    require(receipt['status'] == 'CAPTURED_NOT_YET_AUDITED', 'Unexpected capture status')
    require(sha(root / 'analysis/capture_historical_telemetry.py') == receipt['source_sha256'], 'Changed capture recipe')
    bundle = root / 'docs/evidence/phase-7-warmup-prepared-v2.zip'
    bundle_hash = sha(bundle)
    sources = {receipt_path.relative_to(root).as_posix(): sha(receipt_path),
               bundle.relative_to(root).as_posix(): bundle_hash,
               'analysis/capture_historical_telemetry.py': receipt['source_sha256'],
               'analysis/warmup_statistics.py': sha(root / 'analysis/warmup_statistics.py')}
    with zipfile.ZipFile(bundle) as archive:
        schedule = json.loads(archive.read('schedule.json'))
    scheduled = {r['ordinal']: r for r in schedule['runs']}
    runs: list[dict[str, Any]] = []
    for reference in receipt['references']:
        original = root / 'docs/evidence/phase-7-warmup-v2' / f"{reference['ordinal']:02}"
        planned = scheduled[reference['ordinal']]
        require(planned['warmup_s'] == 160 and planned['block'] == reference['block']
                and planned['workload'] == reference['workload'], 'Changed frozen treatment binding')
        for suffix, expected in [('audit.json', reference['audit_sha256']), ('session/operations.jsonl', reference['operations_sha256'])]:
            path = original / suffix
            require(sha(path) == expected, 'Changed original source')
            sources[path.relative_to(root).as_posix()] = expected
        original_audit = json.loads((original / 'audit.json').read_bytes())
        require(original_audit['status'] == 'PASS' and original_audit['archive_sha256'] == bundle_hash,
                'Wrong original bundle binding')
        events = [json.loads(line)['event'] for line in (original / 'session/operations.jsonl').read_bytes().splitlines()]
        event, = [e for e in events if e['kind'] == 'controller_measurement']
        runs.append(audit_reference(reference, directory, event))
        for query in reference['queries']:
            sources[(directory / query['file']).relative_to(root).as_posix()] = query['sha256']
    require(len(runs) == 10 and {(r['block'], r['workload']) for r in runs} == {(b, w) for b in range(1, 6) for w in ('CPU', 'ALLOCATION')},
            'Incomplete reference set')
    return dict(status='PASS', scope='Independent numerical audit of supplementary post-hoc telemetry; no causal identification or changed warmup rule.',
                max_source_age_budget_s=MAX_AGE_S, sources_sha256=sources, runs=runs)


def main() -> None:
    result = analyze()
    result['analysis_source_sha256'] = sha(Path(__file__))
    output = ROOT / 'outputs/historical-telemetry-audit'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    lines = ['# Численный аудит дополнительной исторической телеметрии', '',
        'Пересчёт: `python -m analysis.audit_historical_telemetry`. '
        'Все источники, контрольные суммы, точки и границы интервалов: [audit.json](audit.json). '
        'Это post-hoc данные; исходный протокол, 30 outcomes и отказ выбора прогрева не меняются.', '',
        'Проверены 60 ответов Prometheus для десяти опорных запусков: исходные Pod UID/JVM IDs, '
        'замороженный treatment schedule, точность запросов, SHA, сетка 5 с, age, '
        'неизменность process_start_time и монотонность счётчиков. '
        'Порог age 30 с наследует исходный quality budget; фактический максимум меньше 5 с. '
        'Пропуски GC до первого наблюдаемого значения сохранены; нули вместо них не подставлены.', '',
        '| Блок | Нагрузка | Compilation Δ, мс | GC count Δ | GC sum Δ, мс | Наблюдаемые span по JVM, с | Max age, с |',
        '|---:|---|---:|---:|---:|---|---:|']
    for run in sorted(result['runs'], key=lambda r: (r['workload'], r['block'])):
        counters = run['counter_summaries']
        compilation = counters['jvm_compilation_time_ms_total']['measure']
        count = counters['jvm_gc_pause_seconds_count']['measure']['observed_delta_sum']
        duration = counters['jvm_gc_pause_seconds_sum']['measure']['observed_delta_sum']
        spans = ', '.join(f'{v:.3f}' for v in compilation['observed_spans_s'])
        lines.append(f"|{run['block']}|{run['workload']}|{compilation['observed_delta_sum']:.0f}|"
                     f"{count:.0f}|{duration * 1000:.3f}|{spans}|{run['maximum_age_s']:.3f}|")
    lines += ['', 'Δ вычислено по первым и последним доступным source scrapes строго внутри 60-секундного '
        'измерительного окна. Охвачено примерно 55 секунд каждой JVM; это сумма приростов по двум JVM '
        'на их собственных наблюдаемых интервалах, а не экстраполяция на полные 60 секунд. '
        'Точные границы для каждой серии находятся в JSON. Половины окна и прогрев также разобраны '
        'отдельно с сохранением фактических spans.', '',
        'Compilation counter продолжает расти на обеих нагрузках. '
        'Согласно [Java 21 CompilationMXBean](https://docs.oracle.com/en/java/javase/21/docs/api/java.management/java/lang/management/CompilationMXBean.html), '
        'это приблизительное накопленное elapsed time компиляции с суммированием по compiler threads. '
        'Показатель не равен CPU usage, проценту overhead или оценке качества JVM. '
        'GC sum тоже складывается по двум JVM и не является общей долей wall time.', '',
        'Свежесть нужна потому, что evaluation point может использовать предыдущий sample: '
        '[Prometheus staleness/lookback](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness). '
        'Scrape timestamp восстановлен из evaluation time и отдельно сохранённого age. '
        'Соседние точки, ссылающиеся на один scrape, не считаются разными наблюдениями; '
        'использован допуск 0.1 мс для float roundoff timestamps.', '',
        'Численный аудит подтверждает пригодность сохранённых наблюдений для описания динамики. '
        'Он не устанавливает, что JIT или GC вызвали колебания HTTP p95. '
        'Интервалы статистически зависимы; независимых deployment-level повторов по-прежнему пять на treatment. '
        'Источники семантики проверены 2026-10-31.', '']
    (output / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    for run in result['runs']:
        print(run['ordinal'], run['workload'], 'max_age', run['maximum_age_s'],
              'measure compilation increment', run['counter_summaries']['jvm_compilation_time_ms_total']['measure'])


if __name__ == '__main__':
    main()
