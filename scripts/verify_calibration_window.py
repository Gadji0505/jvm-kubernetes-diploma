"""Independent measured calibration contract, shared across workload profiles."""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / path))

from audit_prometheus_window import array, obj, verify as verify_prometheus
from calibration_outcome import classify
from jvm_optimizer.configuration import DirectRunConfiguration
from jvm_optimizer.domain import Measurement


def verify(directory: Path, document: DirectRunConfiguration, event: dict[str, object],
           trial: dict[str, object], scale: float) -> dict[str, object]:
    """A measured baseline only; missing/invalid/revoked outcomes block interpretation."""
    stage, = document.execution.traffic.scaled(scale)
    baseline = document.execution.controller.baseline.to_dict()
    assert trial['mode'] == trial['route'] == 'baseline' and trial['configuration'] == baseline
    report = obj(event['report'])
    metric = obj(report['measurement'])
    assert trial['measurement'] == metric
    failure, revocation = trial['failure'], trial['revocation']
    assert failure is None or isinstance(failure, str)
    assert revocation is None or isinstance(revocation, str)
    outcome = classify(Measurement.from_dict(metric), document.execution.slo, failure=failure, revocation=revocation)
    assert outcome.category in ('accepted', 'slo_rejected'), 'Infrastructure/quality/safety outcome requires separate diagnosis'
    assert trial['keep_candidate'] is (outcome.category == 'accepted'), 'Independent acceptance label differs'
    raw = directory / 'requests' / Path(str(event['raw_log'])).name
    with raw.open(encoding='utf-8') as file:
        header = obj(json.loads(file.readline()))
    assert header['kind'] == 'header' and header['stages'] == [asdict(stage)], 'Frozen workload header differs'
    assert header['options'] == asdict(document.execution.traffic.runner)
    assert header['warmup_s'] == document.execution.traffic.warmup_s
    warmup, load = obj(event['warmup']), obj(event['load'])
    assert load['scheduled'] == metric['scheduled'] == int(stage.start_rps * stage.duration_s)
    assert warmup['scheduled'] == int(stage.start_rps * document.execution.traffic.warmup_s)
    assert float(str(load['offered_end_at'])) - float(str(load['started_at'])) == stage.duration_s
    cohort: set[tuple[str, str, str]] | None = None
    for name in ('runtime_before', 'runtime_after'):
        pods = [obj(p) for p in array(obj(event[name])['pods'])]
        identities: set[tuple[str, str, str]] = set()
        for pod in pods:
            identity = obj(pod['identity'])
            identities.add((str(identity['uid']), str(identity['container_id']), str(identity['jvm_run_id'])))
            assert pod['initial_heap_bytes'] == document.execution.controller.baseline.xms_mib * 1024**2
            assert pod['maximum_heap_bytes'] == document.execution.controller.baseline.xmx_mib * 1024**2
            resources = {'cpu_request_m': baseline['cpu_request_m'], 'cpu_limit_m': baseline['cpu_limit_m'],
                'memory_request_bytes': baseline['memory_request_mib'] * 1024**2,
                'memory_limit_bytes': baseline['memory_limit_mib'] * 1024**2}
            assert pod['desired_resources'] == pod['applied_resources'] == resources
            assert pod['restarts'] == 0
        assert len(pods) == len(identities) == 2
        if cohort is None:
            cohort = identities
        assert identities == cohort, 'JVM cohort changed during calibration'
    policy = document.execution.window
    derived = verify_prometheus(report, policy.step_s, policy.alignment_tolerance_s, policy.max_sample_age_s)
    return {'outcome': asdict(outcome), 'metrics': metric, 'prometheus': derived,
        'cohort': sorted(cohort or ()), 'scope': 'Measured calibration window; requires generic raw/journal audit separately'}
