"""Independent calibration outcome labels; missing measurements never get fake J."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from jvm_optimizer.domain import Measurement
from jvm_optimizer.objective import SLO


@dataclass(frozen=True)
class CalibrationOutcome:
    """Only category=accepted denotes acceptance; feasible data can be revoked."""
    category: Literal['accepted', 'slo_rejected', 'invalid_data', 'unmeasured_failure', 'revoked']
    measurement_available: bool
    data_valid: bool
    slo_feasible: bool | None
    model_resolution: Literal['observation', 'failure']
    reasons: tuple[str, ...]


def classify(measurement: Measurement | None, slo: SLO, *, failure: str | None,
             revocation: str | None = None) -> CalibrationOutcome:
    """Calibrations only: no reference-J comparison, no objective imputation."""
    for reason in (failure, revocation):
        if reason is not None and not reason.strip():
            raise ValueError('A recorded failure/revocation requires a nonempty reason')
    if measurement is None:
        if failure is None or revocation is not None:
            raise ValueError('Missing measurement requires explicit failure, not a fabricated observation')
        return CalibrationOutcome('unmeasured_failure', False, False, None, 'failure', (failure,))
    invalid: list[str] = []
    constraints: list[str] = []
    if measurement.ended_at - measurement.started_at < slo.min_duration_s:
        invalid.append('window_too_short')
    if measurement.started < slo.min_started:
        invalid.append('insufficient_requests')
    if measurement.coverage_fraction < slo.min_coverage_fraction:
        invalid.append('incomplete_telemetry')
    if measurement.max_staleness_s > slo.max_staleness_s:
        invalid.append('stale_telemetry')
    error = measurement.failed / measurement.started if measurement.started else 1.0
    completion = measurement.succeeded / measurement.scheduled if measurement.scheduled else 0.0
    if measurement.latency_p95_ms > slo.latency_p95_ms:
        constraints.append('latency_slo')
    if error > slo.error_fraction:
        constraints.append('error_slo')
    if completion < slo.min_completion_fraction:
        constraints.append('completion_slo')
    if measurement.restarts > 0:
        constraints.append('restart')
    if measurement.oom_kills > 0:
        constraints.append('oom_kill')
    valid, feasible = not invalid, not invalid and not constraints
    if revocation is not None:
        return CalibrationOutcome('revoked', True, valid, feasible, 'failure', tuple(invalid + constraints + [revocation]))
    if invalid:
        if failure is None or not failure.startswith('invalid_measurement:'):
            raise ValueError('Invalid data must retain the recorded model failure')
        return CalibrationOutcome('invalid_data', True, False, False, 'failure', tuple(invalid + constraints))
    if failure is not None:
        raise ValueError('Valid measured calibration cannot be silently replaced by external failure')
    return CalibrationOutcome('accepted' if feasible else 'slo_rejected', True, True, feasible,
        'observation', tuple(constraints))
