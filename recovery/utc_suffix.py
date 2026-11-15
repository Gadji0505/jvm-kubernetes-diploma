"""Bind a new execution journal to the retained history through slot 7."""
from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from analysis.study_bundle import contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from recovery.cpu_followup import BUNDLE, CONTINUATION, WAL
from recovery.timing_suffix import OUTPUT as PREVIOUS_OUTPUT, SEAL as PREVIOUS_SEAL, SuffixLedger
from recovery.utc_suffix_plan import DRY_RUN, EVIDENCE, FIRST, PLAN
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
