"""Capture live maintenance and capacity evidence for the final two CPU slots."""
from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from analysis.study_bundle import document, load_slots
from analysis.study_files import exact_file
from analysis.study_initialize import run_module
from analysis.study_storage import capacity
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import canonical
from recovery.cpu_followup import BUNDLE
from recovery.utc_restart import ATTESTATION, attest
from recovery.utc_suffix import live_gate

OUTPUT = ROOT / 'docs/evidence/utc-restart-live'


def verify_current(report: dict[str, Any], expected: dict[str, Any]) -> None:
    require(report['status'] == 'PASS_MAINTENANCE_ONLY' and report['measurement_eligible'] is False,
            'Fresh maintenance report required')
    cohort = sorted([p['identity']['uid'], p['identity']['container_id'],
                     p['identity']['jvm_run_id'], p['restarts']] for p in report['evidence']['after']['pods'])
    require(cohort == expected['cohort'], 'Restarted cohort changed since attestation')


def capture(docker_storage: Path) -> Path:
    expected = attest()
    require(canonical(document(ATTESTATION.read_bytes())) == canonical(expected), 'Restart attestation changed')
    nodes = live_gate(19)
    directory = OUTPUT / str(time.time_ns())
    directory.mkdir(parents=True, exist_ok=False)
    slots = load_slots(BUNDLE)
    for ordinal in (18, 19):
        exact_file(directory / f'policy-{ordinal}.json', slots[ordinal - 1].configuration.canonical_bytes + b'\n')
    report_path = directory / 'maintenance.json'
    run_module('analysis.study_preflight',
               ['--policy', str(directory / 'policy-19.json'), '--expected-policy', str(directory / 'policy-18.json'),
                '--maintenance', '--report', str(report_path)], directory / 'maintenance.log')
    report = document(report_path.read_bytes())
    verify_current(report, expected)
    require(report['baseline'] == slots[17].configuration.execution.controller.baseline.to_dict(),
            'Current baseline differs from slot 18')
    space = directory / 'capacity.json'
    capacity(space, docker_storage, 19)
    proof = dict(status='PASS_LIVE_RESTART_PREREQUISITES', at=time.time(), first_ordinal=19,
                 attestation_sha256=sha(ATTESTATION), predecessor_wal_sha256=expected['wal_sha256'],
                 node_images=nodes, maintenance_sha256=sha(report_path), capacity_sha256=sha(space),
                 producer_sha256=sha(Path(__file__)), cohort=expected['cohort'])
    exact_file(directory / 'proof.json', canonical(proof) + b'\n')
    return directory


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--docker-storage', required=True, type=Path)
    args = parser.parse_args()
    print(capture(args.docker_storage), flush=True)
