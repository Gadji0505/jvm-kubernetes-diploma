"""Bind a serialized slot to two checked fresh-JVM maintenance operations.

Caller holds the host WAL lock and verifies execution seal/capacity first.
Partial operator artifacts stop for explicit recovery, never automatic reapply.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from analysis.study_bundle import contract, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_initialization import cohort, verify_initialization
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.journal import canonical, mapping
from scripts.warmup_initialization import check_lag, exact_file


def run_module(module: str, arguments: list[str], log: Path) -> None:
    require(module in ('analysis.study_preflight', 'analysis.study_operator'), 'Unsupported initialization helper')
    require(log.resolve().is_relative_to(ROOT) and not log.exists(), 'New workspace helper log required')
    environment = dict(os.environ, PYTHONUTF8='1', OPENBLAS_NUM_THREADS='1',
        PYTHONPATH=os.pathsep.join(str(ROOT / path) for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator')))
    with log.open('xb') as output:
        result = subprocess.run([sys.executable, '-m', module, *arguments], cwd=ROOT, env=environment,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    require(result.returncode == 0, 'Initialization helper failed; retain and inspect ' + log.name)


def initialize_pair(bundle: Path, ordinal: int, initial_policy: Path, directory: Path,
                    ledger: StudyExecutionLedger) -> dict[str, Any]:
    """No traffic or Job creation. Expired/partial initialization cannot authorize a run."""
    require(type(ordinal) is int and 1 <= ordinal <= 20, 'Explicit study slot1..20 required')
    require(directory.resolve().is_relative_to(ROOT) and not directory.exists(), 'New workspace initialization directory required')
    state = ledger.current
    require(state is not None and state.ordinal == ordinal and state.phase == 'initialization_requested'
            and state.fault is None, 'Active unfaulted initialization stage required')
    if state is None:
        raise ValueError('Missing active slot')
    slots = load_slots(bundle)
    require(ledger.contract == contract(slots), 'Study contract differs from frozen slot sequence')
    prepared = slots[ordinal - 1]
    binding = mapping(ledger.journal.events[0]['binding'], 'study execution binding')
    require(binding['archive_sha256'] == prepared.archive_sha256 and state.session == prepared.run.session,
            'Slot differs from durable study/archive binding')
    initial = load_configuration(initial_policy)
    if not isinstance(initial, DirectRunConfiguration):
        raise ValueError('Explicit initial direct policy required')
    desired = prepared.configuration.execution.controller.baseline
    prepared.configuration.execution.space.validate(initial.execution.controller.baseline)
    require(desired.xms_mib == 128, 'Study final heap must be128MiB')
    directory.mkdir(parents=True, exist_ok=False)
    initial_path = directory / 'initial-config.json'
    exact_file(initial_path, initial.canonical_bytes + b'\n')
    exact_file(directory / 'binding.json', canonical(dict(archive_sha256=prepared.archive_sha256,
        ordinal=ordinal, session=state.session, initial_source_sha256=sha(initial_policy),
        canonical_slot_sha256=hashlib.sha256(prepared.configuration.canonical_bytes).hexdigest())) + b'\n')
    configurations: list[Path] = []
    for xms in (192, 128):
        content = json.loads(prepared.configuration.canonical_bytes)
        content['execution']['controller']['baseline']['xms_mib'] = xms
        policy = parse_configuration(json.dumps(content, allow_nan=False).encode())
        require(isinstance(policy, DirectRunConfiguration), 'Direct maintenance configuration required')
        path = directory / f'operator-{xms}-config.json'
        exact_file(path, policy.canonical_bytes + b'\n')
        configurations.append(path)
    first_config, second_config = configurations
    preflight = directory / 'pre-192-report.json'
    run_module('analysis.study_preflight', ['--policy', str(first_config), '--expected-policy', str(initial_path),
        '--maintenance', '--report', str(preflight)], directory / 'pre-192.log')
    reports: list[Path] = []
    journals: list[Path] = []
    for index, (xms, config) in enumerate(zip((192, 128), configurations, strict=True)):
        report, journal = directory / f'operator-{xms}-report.json', directory / f'operator-{xms}.jsonl'
        expected_path = initial_path if index == 0 else first_config
        preflight_policy = first_config
        run_module('analysis.study_operator', ['--policy', str(config), '--expected-policy', str(expected_path),
            '--preflight-policy', str(preflight_policy), '--preflight', str(preflight), '--journal', str(journal),
            '--report', str(report), '--study', ledger.contract.study_id], directory / f'operator-{xms}.log')
        reports.append(report)
        journals.append(journal)
        after = directory / f'after-{xms}-report.json'
        run_module('analysis.study_preflight', ['--policy', str(config), '--report', str(after)], directory / f'after-{xms}.log')
        observed = json.loads(after.read_bytes())
        actual = json.loads(report.read_bytes())
        current = load_configuration(config)
        if not isinstance(current, DirectRunConfiguration):
            raise ValueError('Direct maintenance configuration required')
        require(cohort(actual['after'], current.execution.controller.baseline, clean=True)
                == cohort(observed['evidence']['after'], current.execution.controller.baseline, clean=True),
                'After-preflight differs from accepted operator cohort')
        preflight = after
    proof = verify_initialization(reports[0], reports[1], preflight, journals[0], journals[1],
        initial=initial.execution.controller.baseline, desired=desired, configuration_paths=(first_config, second_config))
    proof['study_binding_sha256'] = sha(directory / 'binding.json')
    proof['initial_policy_sha256'] = sha(initial_path)
    proof_path = directory / 'initialization-proof.json'
    exact_file(proof_path, canonical(proof) + b'\n')
    payload = dict(proof['initialization'], report_sha256=sha(proof_path))
    check_lag(payload['completed_at'], time.time())
    ledger.record('initialization_ready', payload)
    return payload
