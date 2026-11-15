"""Independent arithmetic over serialized Prometheus answers, not collector calls."""
from __future__ import annotations

import math
from typing import cast


def obj(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError('Expected object')
    return cast(dict[str, object], value)


def array(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError('Expected array')
    return cast(list[object], value)


def number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Finite numeric value required')
    return float(value)


def named_pairs(value: object) -> dict[str, object]:
    result: dict[str, object] = {}
    for pair in array(value):
        first, second = array(pair)
        if not isinstance(first, str) or first in result:
            raise ValueError('Unique string keys required')
        result[first] = second
    return result


def histogram_p99(buckets: dict[float, float]) -> float:
    if math.inf not in buckets or len(buckets) < 2:
        raise ValueError('Histogram requires finite boundaries and +Inf')
    previous = 0.0
    for bound, count in sorted(buckets.items()):
        if math.isnan(bound) or bound <= 0 or count < previous or not math.isfinite(count):
            raise ValueError('Invalid cumulative histogram')
        previous = count
    if buckets[math.inf] == 0:
        return 0.0
    rank = .99 * buckets[math.inf]
    left, cumulative = 0.0, 0.0
    for right, count in sorted(buckets.items()):
        if count >= rank:
            if math.isinf(right):
                return left * 1000
            return (left + (right - left) * (rank - cumulative) / (count - cumulative)) * 1000
        left, cumulative = right, count
    raise ValueError('Unreachable histogram rank')


def verify(report: dict[str, object], step: float, tolerance: float, max_age: float) -> dict[str, float]:
    measurement = obj(report['measurement'])
    start, end = number(measurement['started_at']), number(measurement['ended_at'])
    query_window = report.get('query_window_utc')
    if query_window is not None:
        left, right = array(query_window)
        start, end = number(left), number(right)
        if not 0 <= start < end:
            raise ValueError('Invalid recorded UTC boundaries')
        def milliseconds(seconds: float) -> int:
            fraction, whole = math.modf(seconds)
            return int(whole) * 1000 + math.floor(fraction * 1000 + 0.5)

        first, last = milliseconds(start), milliseconds(end)
        interval = int(step * 1_000_000_000) // 1_000_000
        if interval < 1:
            raise ValueError('Invalid millisecond query step')
        steps = (last - first) // interval + 1
        start, end, step = first / 1000, last / 1000, interval / 1000
    else:
        steps = math.floor((end - start) / step) + 1
    scope = obj(report['scope'])
    pods = {str(obj(p)['name']): obj(p) for p in array(scope['pods'])}
    if len(pods) != len(array(scope['pods'])) or not pods:
        raise ValueError('Unique cohort required')
    results = {key: obj(value) for key, value in named_pairs(report['results']).items()}
    matrices: dict[str, dict[tuple[str, int], float]] = {}
    for name, result in results.items():
        if name in ('gc_count', 'gc_buckets'):
            continue
        assert result['kind'] == 'matrix' and not result['warnings'] and not result['infos']
        cells: dict[tuple[str, int], float] = {}
        for raw_series in array(result['series']):
            series = obj(raw_series)
            labels = named_pairs(series['labels'])
            pod = str(labels['pod'])
            assert pod in pods
            if name == 'identity':
                assert labels['pod_uid'] == pods[pod]['uid'] and labels['jvm_run_id'] == pods[pod]['jvm_run_id']
                assert labels['instance']
            for raw_sample in array(series['samples']):
                sample = obj(raw_sample)
                timestamp, value = number(sample['timestamp']), number(sample['value'])
                index = round((timestamp - start) / step)
                assert 0 <= index < steps and abs(timestamp - start - index * step) <= tolerance and value >= 0
                assert (pod, index) not in cells
                cells[(pod, index)] = value
        matrices[name] = cells
    assert {'cpu', 'memory', 'heap', 'throttle', 'identity'}.issubset(matrices)
    ages = [name for name in matrices if name.endswith('_age')]
    assert ages
    complete: list[int] = []
    seen_ages: list[float] = []
    for index in range(steps):
        keys = [(pod, index) for pod in pods]
        if not all(key in cells for cells in matrices.values() for key in keys):
            continue
        sample_ages = [matrices[name][key] for name in ages for key in keys]
        seen_ages.extend(sample_ages)
        if max(sample_ages) <= max_age and all(matrices['identity'][key] > 0 for key in keys):
            assert all(matrices['throttle'][key] <= 1 for key in keys)
            complete.append(index)
    assert complete and seen_ages
    counts: dict[str, float] = {}
    result = results['gc_count']
    assert result['kind'] == 'vector' and not result['warnings'] and not result['infos']
    for raw_series in array(result['series']):
        series = obj(raw_series)
        pod = str(named_pairs(series['labels'])['pod'])
        sample, = array(series['samples'])
        value = obj(sample)
        assert pod in pods and pod not in counts and abs(number(value['timestamp']) - end) <= .002
        counts[pod] = number(value['value'])
        assert counts[pod] >= 0
    assert set(counts) == set(pods)
    gc_p99 = 0.0
    if sum(counts.values()) > 0:
        result = results['gc_buckets']
        assert result['kind'] == 'vector' and not result['warnings'] and not result['infos']
        per_pod: dict[str, dict[float, float]] = {pod: {} for pod in pods}
        for raw_series in array(result['series']):
            series = obj(raw_series)
            labels = named_pairs(series['labels'])
            pod = str(labels['pod'])
            bound = float(str(labels['le']))
            sample, = array(series['samples'])
            value = obj(sample)
            assert pod in pods and bound not in per_pod[pod] and abs(number(value['timestamp']) - end) <= .002
            per_pod[pod][bound] = number(value['value'])
        boundaries = set(next(iter(per_pod.values())))
        aggregate: dict[float, float] = {}
        for pod, buckets in per_pod.items():
            histogram_p99(buckets)
            assert set(buckets) == boundaries and math.isclose(buckets[math.inf], counts[pod], rel_tol=1e-6, abs_tol=1e-6)
            for bound, count in buckets.items():
                aggregate[bound] = aggregate.get(bound, 0.0) + count
        gc_p99 = histogram_p99(aggregate)
    derived = {
        'cpu_mean_cores': sum(sum(matrices['cpu'][(p, i)] for p in pods) for i in complete) / len(complete),
        'memory_peak_mib': max(sum(matrices['memory'][(p, i)] for p in pods) for i in complete) / 1024**2,
        'heap_peak_mib': max(sum(matrices['heap'][(p, i)] for p in pods) for i in complete) / 1024**2,
        'throttled_fraction': max(matrices['throttle'][(p, i)] for p in pods for i in complete),
        'gc_pause_p99_ms': gc_p99, 'coverage_fraction': len(complete) / steps,
        'max_staleness_s': max(seen_ages),
    }
    assert report['expected_steps'] == steps and report['complete_steps'] == len(complete)
    for name, value in derived.items():
        assert math.isclose(value, number(measurement[name]), rel_tol=1e-10, abs_tol=1e-10), ('Prometheus reduction mismatch', name)
    return derived
