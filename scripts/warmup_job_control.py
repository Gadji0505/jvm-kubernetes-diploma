"""Verified prepared slots and fail-closed Job reconciliation; no implicit retries."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from prepare_warmup_plan import IMAGE, ROOT, configuration, read_schedule
from render_optimizer_job import render
from audit_prometheus_window import array, obj
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration
from smoke_kubernetes_writes import kubectl


@dataclass(frozen=True)
class Slot:
    ordinal: int
    archive_sha256: str
    configuration: DirectRunConfiguration
    config_map: dict[str, object]
    job: dict[str, object]


def slot(archive_path: Path, ordinal: int) -> Slot:
    if type(ordinal) is not int or not 1 <= ordinal <= 30:
        raise ValueError('Slot must be an integer from1to30')
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names)) == 63, 'Unexpected or duplicate bundle entries'
        assert all(Path(name).name == name and '/' not in name and '\\' not in name for name in names)
        assert sum(info.file_size for info in archive.infolist()) <= 10 * 1024**2
        index = obj(json.loads(archive.read('index.json')))
        assert index['status'] == 'CONFIGURATION_BUNDLE_PREPARED_NO_EXECUTION_SEAL'
        assert index['image'] == IMAGE
        hashes = obj(index['files_sha256'])
        assert set(hashes) == set(names) - {'index.json'}
        for name, expected in hashes.items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == expected, 'Bundle source hash differs'
        runs = read_schedule(archive.read('schedule.json'))
        rows = [obj(r) for r in array(index['runs'])]
        assert len(rows) == len(runs) == 30
        base = load_configuration(ROOT / 'infra/optimizer/pilot-allocation-1.json')
        assert isinstance(base, DirectRunConfiguration)
        selected: Slot | None = None
        for run, row in zip(runs, rows, strict=True):
            assert all(row[key] == value for key, value in asdict(run).items())
            expected_policy = configuration(base, run)
            config = parse_configuration(archive.read(str(row['config_file'])))
            assert isinstance(config, DirectRunConfiguration)
            assert config.canonical_bytes == expected_policy.canonical_bytes
            assert hashlib.sha256(config.canonical_bytes).hexdigest() == row['canonical_config_sha256']
            expected_job = 'jvm-opt-' + run.session
            assert row['job'] == expected_job
            manifest = obj(json.loads(archive.read(str(row['job_file']))))
            assert manifest == render(config, image=IMAGE, job=expected_job, session=run.session,
                mode='new', trials=1, scales=(1.0,))
            cm, job = [obj(item) for item in array(manifest['items'])]
            if run.ordinal == ordinal:
                selected = Slot(ordinal, digest, config, cm, job)
        assert selected is not None
        return selected


@dataclass(frozen=True)
class JobState:
    action: Literal['create', 'observe', 'terminal']
    uid: str | None
    outcome: Literal['Complete', 'Failed'] | None


def reconcile(expected: dict[str, object], actual: dict[str, object] | None, *,
              recorded_uid: str | None, create_intent: bool, create_attempted: bool = False) -> JobState:
    """None means an authoritative NotFound, never a timeout or failed API call."""
    if actual is None:
        if recorded_uid is not None:
            raise ValueError('Recorded Job disappeared; recreation would repeat the experiment')
        if create_attempted:
            raise ValueError('Uncertain create without live Job; do not recreate automatically')
        if not create_intent:
            raise ValueError('Durable create intent required before any creation')
        return JobState('create', None, None)
    if not create_intent:
        raise ValueError('Existing Job cannot be adopted without durable create intent')
    if recorded_uid is None and not create_attempted:
        raise ValueError('Unreceipted Job requires a durable create attempt')
    wanted_meta, meta = obj(expected['metadata']), obj(actual['metadata'])
    assert meta['name'] == wanted_meta['name'] and meta['namespace'] == wanted_meta['namespace']
    assert all(obj(meta['labels']).get(k) == v for k, v in obj(wanted_meta['labels']).items())
    uid = str(meta['uid'])
    assert uid and (recorded_uid is None or uid == recorded_uid), 'Job UID changed'
    wanted, spec = obj(expected['spec']), obj(actual['spec'])
    for key in ('backoffLimit', 'activeDeadlineSeconds'):
        assert spec[key] == wanted[key]
    wanted_pod = obj(obj(wanted['template'])['spec'])
    pod = obj(obj(spec['template'])['spec'])
    for key in ('serviceAccountName', 'automountServiceAccountToken', 'restartPolicy', 'terminationGracePeriodSeconds', 'securityContext', 'nodeSelector'):
        assert pod[key] == wanted_pod[key], f'Pod execution field differs: {key}'
    assert not pod.get('initContainers') and not pod.get('ephemeralContainers')
    volumes = copy.deepcopy(array(pod['volumes']))
    for volume in volumes:
        item = obj(volume)
        if 'configMap' in item:
            config_map = obj(item['configMap'])
            if 'defaultMode' in config_map:
                assert config_map.pop('defaultMode') == 420, 'ConfigMap volume mode changed'
    assert volumes == wanted_pod['volumes'], 'Volume source or binding differs'
    wanted_container, = [obj(c) for c in array(wanted_pod['containers'])]
    container, = [obj(c) for c in array(pod['containers'])]
    for key in ('image', 'args', 'name', 'imagePullPolicy', 'resources', 'volumeMounts', 'securityContext'):
        assert container[key] == wanted_container[key], f'Container execution field differs: {key}'
    assert not container.get('command') and not container.get('env') and not container.get('envFrom')
    states = [str(obj(c)['type']) for c in array(obj(actual.get('status', {})).get('conditions', []))
        if obj(c)['status'] == 'True' and obj(c)['type'] in ('Complete', 'Failed')]
    assert len(states) <= 1, 'Contradictory terminal conditions'
    if states:
        return JobState('terminal', uid, 'Complete' if states[0] == 'Complete' else 'Failed')
    return JobState('observe', uid, None)


def verify_config_map(expected: dict[str, object], actual: dict[str, object], uid: str | None = None) -> str:
    wanted, meta = obj(expected['metadata']), obj(actual['metadata'])
    assert meta['name'] == wanted['name'] and meta['namespace'] == wanted['namespace']
    assert actual['immutable'] is True and actual['data'] == expected['data']
    assert not actual.get('binaryData')
    assert all(obj(meta['labels']).get(k) == v for k, v in obj(wanted['labels']).items())
    observed = str(meta['uid'])
    assert observed and (uid is None or observed == uid), 'ConfigMap UID changed'
    return observed


def actual_job(name: str) -> dict[str, object] | None:
    # kubectl raises on transport/auth/timeout errors. Only successful empty
    # --ignore-not-found output is converted to None.
    raw = kubectl('-n', 'jvm-opt', 'get', 'job', name, '--ignore-not-found=true', '-o', 'json')
    return obj(json.loads(raw)) if raw.strip() else None


def main() -> None:
    parser = argparse.ArgumentParser(description='Read-only warmup Job inspection; never creates an experiment')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--ordinal', type=int, required=True)
    args = parser.parse_args()
    prepared = slot(args.bundle, args.ordinal)
    job = actual_job(str(obj(prepared.job['metadata'])['name']))
    print(json.dumps({'scope': 'Read-only inspection; initialization/launch seal still required',
        'ordinal': args.ordinal, 'archive_sha256': prepared.archive_sha256,
        'job_exists': job is not None, 'uid': obj(job['metadata'])['uid'] if job else None}))


if __name__ == '__main__':
    main()
