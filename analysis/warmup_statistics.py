"""Analyze the frozen 30-run warmup study without changing or selecting raw data.

Run from repository root: python -m analysis.warmup_statistics
Only the standard library is used. Requests are assigned to halves by scheduled
time; every started request, including an error, contributes its observed latency.
The denominator of each half-window relative difference is the last-half p95.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import statistics as st
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
T95_DF4 = 2.7764451051977987


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def percentile(values: list[float], probability: float = .95) -> float:
    require(bool(values), 'No observed latency')
    require(all(math.isfinite(v) and v >= 0 for v in values), 'Invalid latency')
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower, upper = math.floor(position), math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def halves(path: Path, metrics: dict[str, Any]) -> list[dict[str, Any]]:
    start, end = metrics['started_at'], metrics['ended_at']
    require(math.isclose(end - start, 60, abs_tol=1e-6), 'Expected frozen 60s window')
    counts = [dict(scheduled=0, started=0, succeeded=0, failed=0, dropped=0) for _ in range(2)]
    latencies: list[list[float]] = [[], []]
    summary: dict[str, Any] | None = None
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['kind'] == 'summary':
                require(summary is None, 'Duplicate summary')
                summary = row['measured']
            if row['kind'] != 'request' or row['phase'] != 'measure':
                continue
            scheduled = row['scheduled_at']
            require(start <= scheduled < end, 'Request outside measurement window')
            index = int(scheduled >= start + 30)
            item = counts[index]
            item['scheduled'] += 1
            if row['started_at'] is None:
                require(row['latency_ms'] is None and row['outcome'] != 'success', 'Invalid drop')
                item['dropped'] += 1
            else:
                item['started'] += 1
                item['succeeded' if row['outcome'] == 'success' else 'failed'] += 1
                latencies[index].append(row['latency_ms'])
    if summary is None:
        raise ValueError('Missing summary')
    for key in counts[0]:
        actual = sum(c[key] for c in counts)
        require(actual == metrics[key] == summary[key], f'Count mismatch: {key}')
    require(math.isclose(percentile(latencies[0] + latencies[1]), metrics['latency_p95_ms'],
                         rel_tol=1e-10, abs_tol=1e-10), 'Full p95 mismatch')
    return [dict(c, p95_ms=percentile(v), completion=c['succeeded'] / c['scheduled'])
            for c, v in zip(counts, latencies, strict=True)]


def paired(rows: list[dict[str, Any]], workload: str, warmup: int) -> dict[str, Any]:
    lookup = {(r['block'], r['warmup_s']): r for r in rows if r['workload'] == workload}
    pairs: list[dict[str, Any]] = []
    for block in range(1, 6):
        if (block, warmup) not in lookup or (block, 160) not in lookup:
            continue
        candidate, reference = lookup[block, warmup], lookup[block, 160]
        ratio = candidate['p95_ms'] / reference['p95_ms']
        require(math.isfinite(ratio) and ratio > 0, 'Invalid paired ratio')
        pairs.append(dict(block=block, ratio=ratio, log_ratio=math.log(ratio),
                          candidate_outcome=candidate['outcome'], reference_outcome=reference['outcome']))
    result: dict[str, Any] = dict(workload=workload, warmup_s=warmup, reference_s=160, pairs=pairs,
                                 n=len(pairs), ci95=None)
    if pairs:
        logs = [p['log_ratio'] for p in pairs]
        result['geometric_ratio'] = math.exp(st.mean(logs))
        result['median_abs_relative_difference'] = st.median(abs(p['ratio'] - 1) for p in pairs)
        if len(pairs) == 5:
            margin = T95_DF4 * st.stdev(logs) / math.sqrt(5)
            result['ci95'] = [math.exp(st.mean(logs) - margin), math.exp(st.mean(logs) + margin)]
    return result


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    require(len({(r['block'], r['workload'], r['warmup_s']) for r in rows}) == len(rows),
            'Duplicate treatment within block')
    groups: list[dict[str, Any]] = []
    comparisons = [paired(rows, workload, warmup) for workload in ('CPU', 'ALLOCATION') for warmup in (40, 80)]
    for workload in ('CPU', 'ALLOCATION'):
        for warmup in (40, 80, 160):
            sample = sorted((r for r in rows if r['workload'] == workload and r['warmup_s'] == warmup),
                            key=lambda r: r['block'])
            values = [r['p95_ms'] for r in sample]
            mean = st.mean(values) if values else None
            sd = st.stdev(values) if len(values) >= 2 else None
            half = st.median(r['half_abs_relative_difference'] for r in sample) if sample else None
            alternative_half = st.median(r['half_abs_relative_difference_first_denominator']
                                         for r in sample) if sample else None
            slo = len(sample) == 5 and all(r['outcome'] == 'accepted' for r in sample)
            groups.append(dict(workload=workload, warmup_s=warmup, n=len(sample), values_ms=values,
                               mean_ms=mean, sample_sd_ms=sd, cv=sd / mean if sd is not None and mean else None,
                               slo_passes=sum(r['outcome'] == 'accepted' for r in sample),
                               median_half_abs_relative_difference=half,
                               median_half_abs_relative_difference_first_denominator=alternative_half,
                               reference_gate_first_denominator=slo and alternative_half is not None and alternative_half <= .05,
                               reference_or_self_gate=slo and half is not None and half <= .05))
    selected = None
    reference_ok = all(g['reference_or_self_gate'] for g in groups if g['warmup_s'] == 160)
    alternative_reference_ok = all(g['reference_gate_first_denominator'] for g in groups if g['warmup_s'] == 160)
    if reference_ok:
        for warmup in (40, 80):
            if (all(g['reference_or_self_gate'] for g in groups if g['warmup_s'] == warmup)
                    and all(p['n'] == 5 and p['median_abs_relative_difference'] <= .05
                            for p in comparisons if p['warmup_s'] == warmup)):
                selected = warmup
                break
        if selected is None:
            selected = 160
    return dict(groups=groups, comparisons=comparisons, selected_warmup_s=selected,
                reference_gate_passed=reference_ok,
                reference_gate_passed_first_denominator=alternative_reference_ok,
                denominator_sensitivity_same_reference_decision=reference_ok == alternative_reference_ok,
                decision='selected_by_frozen_engineering_rule' if selected else 'reference_failed_no_warmup_selected',
                interpretation='Exploratory run-level statistics, not equivalence, steady-state or optimizer efficacy proof. '
                'CI assumes independent blocks and approximately normal paired log differences; n=5 cannot validate these assumptions.')


def analyze(root: Path = ROOT) -> dict[str, Any]:
    evidence = root / 'docs/evidence'
    integrity_path = evidence / 'phase-7-warmup-collection-integrity.json'
    integrity = json.loads(integrity_path.read_bytes())
    require(integrity['status'] == 'PASS' and integrity['runs'] == 30, 'Incomplete collection')
    sources = {integrity_path.relative_to(root).as_posix(): sha(integrity_path)}
    for name, expected in [('phase-7-warmup-v2/execution.jsonl', integrity['execution_sha256']),
                            ('phase-7-warmup-execution-seal.json', integrity['seal_sha256'])]:
        path = evidence / name
        require(sha(path) == expected, f'Changed collection source: {name}')
        sources[path.relative_to(root).as_posix()] = expected
    rows: list[dict[str, Any]] = []
    for trial in integrity['trials']:
        directory = evidence / 'phase-7-warmup-v2' / f"{trial['ordinal']:02}"
        audit_path = directory / 'audit.json'
        require(sha(audit_path) == trial['proof_sha256'], 'Changed audit')
        audit = json.loads(audit_path.read_bytes())
        require(audit['window']['metrics'] == trial['metrics'], 'Metric provenance mismatch')
        require(audit['status'] == 'PASS' and audit['window']['outcome']['data_valid'] is True
                and audit['window']['outcome']['category'] == trial['category'], 'Outcome provenance mismatch')
        manifest_path = directory / 'session/export-manifest.json'
        require(sha(manifest_path) == audit['files_sha256']['session/export-manifest.json'], 'Changed manifest')
        manifest = json.loads(manifest_path.read_bytes())
        request_paths: list[Path] = []
        for entry in manifest['files']:
            path = directory / 'session' / entry['path']
            require(path.resolve().is_relative_to((directory / 'session').resolve()), 'Unsafe source path')
            require(sha(path) == entry['sha256'] and path.stat().st_size == entry['bytes'], 'Changed raw file')
            sources[path.relative_to(root).as_posix()] = entry['sha256']
            if entry['path'].endswith('.requests.jsonl'):
                request_paths.append(path)
        require(len(request_paths) == 1, 'Expected one baseline request stream')
        split = halves(request_paths[0], trial['metrics'])
        require(split[0]['p95_ms'] > 0 and split[1]['p95_ms'] > 0, 'Zero half reference latency')
        rows.append(dict(ordinal=trial['ordinal'], block=trial['block'], workload=trial['workload'],
                         warmup_s=trial['warmup_s'], seed=trial['traffic_seed'], outcome=trial['category'],
                         reasons=trial['reasons'], p95_ms=trial['metrics']['latency_p95_ms'],
                         completion=trial['metrics']['succeeded'] / trial['metrics']['scheduled'], halves=split,
                         half_abs_relative_difference=abs(split[0]['p95_ms'] / split[1]['p95_ms'] - 1),
                         half_abs_relative_difference_first_denominator=abs(split[1]['p95_ms'] / split[0]['p95_ms'] - 1)))
        sources[audit_path.relative_to(root).as_posix()] = trial['proof_sha256']
        sources[manifest_path.relative_to(root).as_posix()] = sha(manifest_path)
    expected = {(b, w, t) for b in range(1, 6) for w in ('CPU', 'ALLOCATION') for t in (40, 80, 160)}
    require({(r['block'], r['workload'], r['warmup_s']) for r in rows} == expected, 'Incomplete frozen design')
    return dict(status='PASS', sources_sha256=sources, runs=rows, **summarize(rows))


def main() -> None:
    result = analyze()
    output = ROOT / 'outputs/warmup-analysis'
    output.mkdir(parents=True, exist_ok=True)
    result['analysis_source_sha256'] = sha(Path(__file__))
    (output / 'statistics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    with (output / 'runs.csv').open('w', encoding='utf-8', newline='') as stream:
        fields = ['ordinal', 'block', 'workload', 'warmup_s', 'seed', 'outcome', 'p95_ms', 'completion', 'half_abs_relative_difference']
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(result['runs'])
    lines = [
        '# Проверка прогрева: результаты 30 запусков', '',
        'Источник: [statistics.json](statistics.json), [runs.csv](runs.csv). '
        'Пересчёт из корня проекта: `python -m analysis.warmup_statistics`. '
        'Контрольные суммы входов и программы сохранены в JSON. Все четыре SLO-rejected окна включены в анализ.', '',
        'Единица повторения — новый deployment из двух JVM; по пять запусков на treatment. '
        'Два Pod, HTTP-запросы и половины окна не считаются независимыми повторами.', '',
        '| Нагрузка | Прогрев, с | Все пять p95, мс (по блокам) | Среднее, мс | SD, мс | CV, % | SLO pass | Медиана разницы половин, % |',
        '|---|---:|---|---:|---:|---:|---:|---:|',
    ]
    for group in result['groups']:
        values = ', '.join(f'{v:.3f}' for v in group['values_ms'])
        lines.append(f"|{group['workload']}|{group['warmup_s']}|{values}|{group['mean_ms']:.3f}|"
                     f"{group['sample_sd_ms']:.3f}|{group['cv'] * 100:.2f}|{group['slo_passes']}/5|"
                     f"{group['median_half_abs_relative_difference'] * 100:.2f}|")
    lines += ['', 'SD рассчитано с ddof=1; CV=SD/mean. Это среднее пяти run-level p95, '
              'а не percentile объединённого потока запросов.', '',
              '## Парные сравнения с 160 секундами', '',
              '| Нагрузка | Прогрев, с | Геометрическое отношение p95 | Разведочный 95% t-интервал | Медиана абсолютной относительной разницы, % |',
              '|---|---:|---:|---|---:|']
    for pair in result['comparisons']:
        interval = pair['ci95']
        bounds = f"[{interval[0]:.3f}; {interval[1]:.3f}]" if interval else 'не рассчитывается'
        lines.append(f"|{pair['workload']}|{pair['warmup_s']}|{pair['geometric_ratio']:.3f}|"
                     f"{bounds}|{pair['median_abs_relative_difference'] * 100:.2f}|")
    lines += ['', 'Пары образованы по временному блоку и нагрузке; n=5, df=4. '
              'Интервалы предполагают независимость блоков и приблизительную нормальность log differences; '
              'пять блоков не позволяют надёжно проверить эти предположения. '
              'Это не тест эквивалентности, не p-value и не сравнение алгоритмов оптимизации.', '',
              '## Диагностика опорных окон 160 секунд', '',
              '| Блок | Нагрузка | p95 первых 30 с, мс | p95 последних 30 с, мс | Абсолютная относительная разница, % |',
              '|---:|---|---:|---:|---:|']
    for run in result['runs']:
        if run['warmup_s'] == 160:
            lines.append(f"|{run['block']}|{run['workload']}|{run['halves'][0]['p95_ms']:.3f}|"
                         f"{run['halves'][1]['p95_ms']:.3f}|{run['half_abs_relative_difference'] * 100:.2f}|")
    lines += ['', 'Запрос относится к половине по scheduled_at, а не по завершению. '
              'Latency включает все начатые запросы, в том числе ошибки; dropped arrivals учитываются отдельно. '
              'Относительная разница половин: abs(p95_first/p95_last−1); '
              'парная разница: abs(p95_candidate/p95_160−1). '
              'Протокол заранее задал порог, но не уточнил знаменатель разницы половин. '
              'Поэтому дополнительно сохранён расчёт со знаменателем первых 30 секунд; '
              f"решение опорного gate совпадает: {result['denominator_sensitivity_same_reference_decision']}. "
              'Это явно обозначенная проверка чувствительности после сбора данных.', '',
              '## Решение', '', f"Машинный результат: `{result['decision']}`; "
              f"selected_warmup_s={result['selected_warmup_s']}. "
              'Применено заранее зафиксированное правило revision 2 с порогом 5%. '
              'Прохождение SLO не доказывает устойчивость задержки. '
              'Если опорное окно не проходит правило, длительность не выбирается; '
              'нужны диагностика и новый протокол до новых данных. '
              'Серия сама по себе не устанавливает причину нестабильности (JIT, помехи стенда или иные факторы).', '']
    (output / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('status', 'groups', 'comparisons', 'decision', 'selected_warmup_s')}, indent=2))


if __name__ == '__main__':
    main()
