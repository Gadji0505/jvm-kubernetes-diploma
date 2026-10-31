"""Strict reconstruction of the bounded follow-up bundle; never create objects."""
from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from analysis.prepare_cpu_followup import ARRIVAL_RPS, IMAGE, MEASUREMENT_S, ORDER_SEED, Run, configuration, schedule
from analysis.study_execution import StudyContract
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.configuration import DirectRunConfiguration, parse_configuration
from jvm_optimizer.journal import canonical, mapping
from scripts.render_optimizer_job import render
from scripts.warmup_job_control import Slot


@dataclass(frozen=True)
class StudySlot(Slot):
    run: Run


def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        require(key not in result, 'Duplicate JSON field')
        result[key] = value
    return result


def invalid_constant(value: str) -> Any:
    raise ValueError('Non-finite JSON constant: ' + value)


def document(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)
    require(isinstance(value, dict), 'Object JSON document required')
    return value


def load_slots(path: Path) -> tuple[StudySlot, ...]:
    """Check every slot and all source bindings before returning any selected slot."""
    require(path.stat().st_size <= 10 * 1024**2, 'Prepared bundle too large')
    digest, runs = sha(path), schedule()
    with zipfile.ZipFile(path) as archive:
        expected_names = {'index.json', 'protocol.md', 'base-policy.json', 'schedule.json'}
        for run in runs:
            expected_names.update(f'{run.ordinal:02}-{run.session}-{suffix}.json' for suffix in ('config', 'job'))
        names = archive.namelist()
        require(len(names) == len(set(names)) == 44 and set(names) == expected_names, 'Unexpected/duplicate bundle entries')
        require(sum(i.file_size for i in archive.infolist()) <= 10 * 1024**2
                and all(not i.flag_bits & 1 for i in archive.infolist()), 'Oversized or encrypted input')
        raw = {name: archive.read(name) for name in names}
    index = document(raw['index.json'])
    require(set(index) == {'schema', 'status', 'image', 'producer_sha256', 'execution_gate',
        'source_policy_sha256', 'protocol_sha256', 'basis_snapshot_sha256', 'quota_snapshot_sha256',
        'files_sha256', 'runs'}, 'Index schema differs')
    require(type(index['schema']) is int and index['schema'] == 1
            and index['status'] == 'PREPARED_NOT_EXECUTION_READY' and index['image'] == IMAGE, 'Bundle contract differs')
    sources = dict(producer_sha256='analysis/prepare_cpu_followup.py', source_policy_sha256='infra/optimizer/pilot-allocation-1.json',
        protocol_sha256='docs/cpu-followup-protocol.md', basis_snapshot_sha256='docs/evidence/phase-7-cpu-ergonomics-current.json',
        quota_snapshot_sha256='docs/evidence/phase-7-cpu-followup-quota.json')
    require(all(index[key] == sha(ROOT / relative) for key, relative in sources.items()), 'Prepared source binding differs')
    require(index['execution_gate'] == 'New 20-slot, variable-limit executor and pre-data seal required; never use old 30-slot executor.', 'Execution gate differs')
    hashes = mapping(index['files_sha256'], 'input hashes')
    require(set(hashes) == expected_names - {'index.json'}, 'Input hash set differs')
    require(all(hashlib.sha256(raw[name]).hexdigest() == expected for name, expected in hashes.items()), 'Bundle input hash differs')
    require(raw['protocol.md'] == (ROOT / sources['protocol_sha256']).read_bytes()
            and raw['base-policy.json'] == (ROOT / sources['source_policy_sha256']).read_bytes(), 'Frozen protocol/base policy differs')
    expected_schedule = dict(schema=1, schedule_seed=ORDER_SEED, status='PLANNED_NO_JOBS', blocks=5, treatment_count=4,
        physical_attempts=len(runs), measurement_s=MEASUREMENT_S,
        scheduled_arrivals=sum((r.warmup_s + MEASUREMENT_S) * ARRIVAL_RPS for r in runs),
        scheduled_measure_arrivals=len(runs) * MEASUREMENT_S * ARRIVAL_RPS,
        scheduled_warmup_arrivals=sum(r.warmup_s * ARRIVAL_RPS for r in runs),
        minimum_traffic_walltime_s=sum(r.warmup_s + MEASUREMENT_S for r in runs),
        independent_unit='fresh two-Pod deployment run', runs=[asdict(r) for r in runs])
    require(canonical(document(raw['schedule.json'])) == canonical(expected_schedule), 'Frozen schedule differs')
    base = parse_configuration(raw['base-policy.json'])
    if not isinstance(base, DirectRunConfiguration):
        raise ValueError('Direct baseline policy required')
    expected_rows: list[dict[str, Any]] = []
    slots: list[StudySlot] = []
    for run in runs:
        config_name, job_name = (f'{run.ordinal:02}-{run.session}-{suffix}.json' for suffix in ('config', 'job'))
        policy = parse_configuration(raw[config_name])
        if not isinstance(policy, DirectRunConfiguration):
            raise ValueError('Direct slot policy required')
        require(policy.canonical_bytes == configuration(base, run).canonical_bytes, 'Reconstructed slot policy differs')
        manifest = document(raw[job_name])
        expected_manifest = render(policy, image=IMAGE, job='jvm-opt-' + run.session,
            session=run.session, mode='new', trials=1, scales=(1.0,))
        require(canonical(manifest) == canonical(expected_manifest), 'Reconstructed manifest differs')
        cm, job = manifest['items']
        expected_rows.append(dict(**asdict(run), config_file=config_name, job_file=job_name,
            canonical_configuration_sha256=hashlib.sha256(policy.canonical_bytes).hexdigest()))
        slots.append(StudySlot(run.ordinal, digest, policy, cm, job, run))
    require(canonical(index['runs']) == canonical(expected_rows), 'Frozen run index differs')
    return tuple(slots)


def contract(slots: tuple[StudySlot, ...]) -> StudyContract:
    require(len(slots) == 20 and tuple(slot.run for slot in slots) == schedule(), 'Complete ordered study slots required')
    require(len({s.archive_sha256 for s in slots}) == 1, 'Mixed source archives')
    return StudyContract('cpu-followup-v1', len(slots), tuple(s.run.session for s in slots))
