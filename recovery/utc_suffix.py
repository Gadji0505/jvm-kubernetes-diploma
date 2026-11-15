"""Bind a new execution journal to the retained history through slot 7."""
from __future__ import annotations

import argparse
import math
import re
import subprocess
import tempfile
import time
from dataclasses import asdict
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from analysis import execute_study as study
from analysis.study_bundle import contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.study_initialize import run_module
from analysis.study_preflight import inventory, isolated
from analysis.study_storage import capacity, verify_archive
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.runtime import EngineRuntime
from recovery.cpu_followup import BUNDLE, CONTINUATION, STATE, WAL
from recovery.timing_suffix import OUTPUT as PREVIOUS_OUTPUT, SEAL as PREVIOUS_SEAL, SuffixLedger
from recovery.utc_suffix_plan import DRY_RUN, EVIDENCE, FIRST, PLAN, PROBE, prepare
from scripts.execute_warmup import get
from scripts.warmup_execution_ledger import STAGES, State, stamp

OUTPUT = EVIDENCE / 'phase-7-cpu-followup-utc-suffix'
SEAL = EVIDENCE / 'phase-7-cpu-followup-utc-suffix-execution-seal.json'
PREVIOUS_WAL = PREVIOUS_OUTPUT / 'execution.jsonl'
PREVIOUS_FAULT = PREVIOUS_OUTPUT / '07/retained-fault.json'


@contextmanager
def historical_ledger() -> Iterator[SuffixLedger]:
    plan = document(PLAN.read_bytes())
    hashes = plan['inputs_sha256']
    with Journal(WAL) as original, Journal(PREVIOUS_WAL) as suffix:
        for path in (BUNDLE, CONTINUATION, WAL, PREVIOUS_WAL, PREVIOUS_SEAL, PREVIOUS_FAULT):
            relative = path.relative_to(ROOT).as_posix()
            require(sha(path) == hashes[relative], 'Historical input differs: ' + relative)
        slots = load_slots(BUNDLE)
        binding = document(CONTINUATION.read_bytes())['static']['original_binding']
        require(bool(original.events) and bool(suffix.events), 'Missing retained journal records')
        yield SuffixLedger(suffix, StudyExecutionLedger(original, binding, contract(slots)), sha(PREVIOUS_SEAL))


class UtcSuffixLedger(StudyExecutionLedger):
    """Replay the new suffix in global slot order without altering the historical states."""

    def __init__(self, journal: Journal, history: SuffixLedger, seal_sha: str) -> None:
        require(re.fullmatch('[0-9a-f]{64}', seal_sha) is not None, 'Execution seal SHA required')
        self.journal, self.contract = journal, history.contract
        self.states, self.sessions = history.states, history.sessions
        previous = self.current
        fault = document(PREVIOUS_FAULT.read_bytes())
        require(previous is not None and len(self.states) == previous.ordinal == FIRST - 1
                and previous.phase == 'job_terminal' and previous.terminal_outcome == 'Failed'
                and previous.fault is not None and not previous.safe_to_continue
                and previous.job_uid == fault['job_uid'] and sha(history.journal.path) == fault['wal_sha256'],
                'Retained slot-7 fault boundary required')
        header = dict(kind='utc_suffix_bound', schema=1, first_ordinal=FIRST,
                      historical_wal_sha256=sha(WAL), previous_wal_sha256=sha(history.journal.path),
                      previous_seal_sha256=sha(PREVIOUS_SEAL), retained_fault_sha256=sha(PREVIOUS_FAULT),
                      plan_sha256=sha(PLAN), dry_run_sha256=sha(DRY_RUN), execution_seal_sha256=seal_sha,
                      binding=dict(archive_sha256=sha(BUNDLE)))
        if not journal.events:
            journal.append(header)
        require(canonical(journal.events[0]) == canonical(header), 'UTC suffix binding differs')
        for event in journal.events[1:]:
            self.states = self._apply(event)

    def _apply(self, event: dict[str, object]) -> tuple[State, ...]:
        ordinal = event.get('ordinal')
        require(type(ordinal) is int and ordinal >= FIRST, 'Historical slots are immutable')
        if len(self.states) == FIRST - 1:
            require(set(event) == {'kind', 'ordinal', 'at', 'payload'} and event['kind'] == STAGES[0]
                    and ordinal == FIRST and event['payload'] == {'session': self.sessions[FIRST - 1]},
                    'UTC suffix must start at the next frozen slot')
            stamp(event['at'])
            return (*self.states, State(FIRST, self.sessions[FIRST - 1], STAGES[0]))
        return super()._apply(event)


def static_recipe() -> dict[str, object]:
    plan = prepare()
    require(PLAN.read_bytes() == canonical(plan) + b'\n', 'Recorded UTC plan differs')
    dry = document(DRY_RUN.read_bytes())
    expected = [dict(ordinal=row['ordinal'], kind=row[key]['kind'].lower(), name=row[key]['metadata']['name'])
                for row in plan['slots'] for key in ('config_map', 'job')]
    require(dry == dict(status='PASS_SERVER_DRY_RUN_ONLY', plan_sha256=sha(PLAN), objects=expected),
            'UTC server dry-run receipt differs')
    paths = [PLAN, DRY_RUN, PROBE / 'session.tar.gz', study.PREREQUISITE,
             EVIDENCE / 'phase-7-study-storage-roundtrip.tar.gz',
             EVIDENCE / 'phase-6-oom-target-import.json', ROOT / 'docs/cpu-followup-protocol.md']
    paths.extend(ROOT / relative for relative in plan['inputs_sha256'])
    paths.extend(path for directory in ('analysis', 'recovery', 'scripts', 'src/optimizer-engine', 'src/load-generator')
                 for path in (ROOT / directory).rglob('*.py'))
    return dict(status='FROZEN_BEFORE_UTC_SUFFIX', first_ordinal=FIRST, image=plan['runner_image'],
                host_runtime=asdict(EngineRuntime.discover()),
                files_sha256={path.relative_to(ROOT).as_posix(): sha(path) for path in sorted(set(paths))})


def prior_rate(history: SuffixLedger) -> int:
    """Verify retained proofs against their WAL records without rerunning old capture recipes."""
    slots = load_slots(BUNDLE)
    rate = 300
    with WAL.open(encoding='utf-8') as source:
        original_events = [document(line.encode())['event'] for line in source]
    for state in history.states[:FIRST - 3]:
        require(state.phase == 'slot_audited' and state.safe_to_continue and state.fault is None,
                'Missing audited historical slot')
        directory = STATE / f'{state.ordinal:02}'
        audit = directory / 'audit.json'
        event, = [event for event in original_events
                  if event['kind'] == 'slot_audited' and event['ordinal'] == state.ordinal]
        proof = document(audit.read_bytes())
        require(event['payload']['proof_sha256'] == sha(audit)
                and proof['primary_sha256'] == sha(directory / 'primary.json')
                and proof['telemetry_sha256'] == sha(directory / 'telemetry/audit.json')
                and proof['archival_proof_sha256'] == sha(directory / 'archive/roundtrip.json'),
                'Historical audit files differ')
        archive = verify_archive(directory / 'session', directory / 'archive', state.session)
        require(archive['archive_sha256'] == proof['archival_data_sha256'], 'Historical archive differs')
        run = slots[state.ordinal - 1].run
        rate = max(rate, math.ceil(archive['raw_bytes'] / ((run.warmup_s + 120) * 400)))
    return rate


def live_gate() -> dict[str, str]:
    isolated(inventory())
    plan = document(PLAN.read_bytes())
    for row in plan['slots']:
        for kind, key in (('configmap', 'config_map'), ('job', 'job')):
            require(get(kind, row[key]['metadata']['name']) is None, 'Future object already exists')
    import_report = document((PROBE / 'image-import.json').read_bytes())
    image = plan['runner_image']
    checked = {}
    for node, expected in import_report['nodes'].items():
        result = subprocess.run(['docker', 'exec', node, 'crictl', 'inspecti', image],
                                capture_output=True, check=True, timeout=25)
        actual = document(result.stdout)['status']
        require(actual['id'] == expected['id'] and image in actual['repoDigests'], 'CRI candidate differs: ' + node)
        checked[node] = actual['id']
    return checked


def seal(docker_storage: Path) -> None:
    require(not SEAL.exists() and not (OUTPUT / 'execution.jsonl').exists(), 'UTC suffix already sealed or initialized')
    static = static_recipe()
    OUTPUT.mkdir(exist_ok=True)
    with historical_ledger() as history:
        rate = prior_rate(history)
        study.archival_prerequisite()
        nodes = live_gate()
        stamp_ns = time.time_ns()
        cohort = OUTPUT / f'maintenance-{stamp_ns}.json'
        slots = load_slots(BUNDLE)
        with tempfile.TemporaryDirectory(dir=ROOT / 'artifacts/runtime') as directory:
            previous, upcoming = (Path(directory) / name for name in ('previous.json', 'upcoming.json'))
            exact_file(previous, slots[FIRST - 2].configuration.canonical_bytes)
            exact_file(upcoming, slots[FIRST - 1].configuration.canonical_bytes)
            run_module('analysis.study_preflight', ['--policy', str(upcoming), '--expected-policy', str(previous),
                       '--maintenance', '--report', str(cohort)], OUTPUT / f'maintenance-{stamp_ns}.log')
        maintenance = document(cohort.read_bytes())
        require(maintenance['status'] == 'PASS_MAINTENANCE_ONLY' and maintenance['measurement_eligible'] is False,
                'Unexpected maintenance cohort result')
        space = OUTPUT / f'capacity-{stamp_ns}.json'
        capacity(space, docker_storage, FIRST, observed_bytes_per_arrival=rate)
        exact_file(SEAL, canonical(dict(static=static, node_images=nodes, historical_bytes_per_arrival=rate,
                                        at=time.time(), receipts_sha256={path.name: sha(path)
                                        for path in (cohort, space)})) + b'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('seal',))
    parser.add_argument('--docker-storage', required=True, type=Path)
    args = parser.parse_args()
    seal(args.docker_storage)
    print('UTC_SUFFIX_SEALED_NO_MEASUREMENT', flush=True)
