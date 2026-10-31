"""Explicit study-bound orchestration using the frozen transition validator.

The legacy 30-slot constructor is not called or changed. A different header and
an explicit immutable contract prevent opening its journal as a new study.
Non-initial transitions retain the original validation, fsync and replay rules.
This module does not authorize API writes or replace external evidence audits.
"""
from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from warmup_execution_ledger import ExecutionLedger, STAGES, State, sha, stamp, text
from jvm_optimizer.journal import Journal, canonical, mapping


@dataclass(frozen=True)
class StudyContract:
    study_id: str
    expected_count: int
    sessions: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.study_id) is not str or re.fullmatch('[a-z][a-z0-9-]{0,62}', self.study_id) is None:
            raise ValueError('Explicit DNS-shaped study identifier required')
        if type(self.expected_count) is not int or self.expected_count < 1:
            raise ValueError('Explicit positive study count required')
        if type(self.sessions) is not tuple or len(self.sessions) != self.expected_count:
            raise ValueError('Session count differs from study contract')
        if any(type(s) is not str or re.fullmatch('[a-z0-9][a-z0-9-]{0,62}', s) is None for s in self.sessions):
            raise ValueError('DNS-shaped serialized sessions required')
        if len(set(self.sessions)) != self.expected_count:
            raise ValueError('All serialized sessions must be unique')


class StudyExecutionLedger(ExecutionLedger):
    """Extend count/header validation, retain all legacy lifecycle transitions.

    A subclass is used to reuse record/current and the non-initial reducer while
    leaving the completed study's fixed constructor and source bytes untouched.
    The parent source hash is bound in the new header; replay rejects drift.
    """

    def __init__(self, journal: Journal, binding: dict[str, str], contract: StudyContract) -> None:
        if set(binding) != {'archive_sha256', 'protocol_sha256', 'controller_sha256',
                            'runtime_sha256', 'execution_seal_sha256'}:
            raise ValueError('Complete execution binding required')
        for value in binding.values():
            sha(value)
        self.contract = contract
        self.journal, self.sessions = journal, contract.sessions
        self.states: tuple[State, ...] = ()
        validator = ROOT / 'scripts/warmup_execution_ledger.py'
        header: dict[str, object] = dict(kind='study_execution_bound', schema=1,
            study_id=contract.study_id, expected_count=contract.expected_count,
            transition_validator_sha256=hashlib.sha256(validator.read_bytes()).hexdigest(),
            binding=dict(binding), sessions=list(contract.sessions))
        if not journal.events:
            journal.append(header)
        if canonical(journal.events[0]) != canonical(header):
            raise ValueError('Study binding, validator, count or serialized sessions changed')
        for event in journal.events[1:]:
            self.states = self._apply(event)

    def _apply(self, event: dict[str, object]) -> tuple[State, ...]:
        if self.sessions != self.contract.sessions:
            raise ValueError('In-memory sessions differ from immutable study contract')
        if event.get('kind') == STAGES[0]:
            if set(event) != {'kind', 'ordinal', 'at', 'payload'}:
                raise ValueError('Unexpected orchestration event fields')
            stamp(event['at'])
            kind, ordinal = text(event['kind']), event['ordinal']
            payload = mapping(event['payload'], 'stage payload')
            if type(ordinal) is not int or ordinal != len(self.states) + 1 or not 1 <= ordinal <= self.contract.expected_count:
                raise ValueError('Cannot skip, repeat or exceed serialized study slots')
            old = self.current
            if old is not None and (old.phase != 'slot_audited' or not old.safe_to_continue or old.fault is not None):
                raise ValueError('Predecessor has not passed safe continuation gate')
            if payload != {'session': self.sessions[ordinal - 1]}:
                raise ValueError('Session differs from serialized study slot')
            return (*self.states, State(ordinal, self.sessions[ordinal - 1], kind))
        states = super()._apply(event)
        kind = event['kind']
        if kind == 'initialization_ready':
            cohort = states[-1].cohort
            for column in (1, 2):
                identities = {row[column] for row in cohort}
                used = {row[column] for previous in states[:-1] for row in previous.cohort}
                if len(identities) != 2 or identities.intersection(used):
                    raise ValueError('Container/JVM identity reused in fresh study cohort')
        elif kind in ('config_map_receipt', 'job_receipt'):
            attribute = 'job_uid' if kind == 'job_receipt' else 'config_map_uid'
            uid = getattr(states[-1], attribute)
            if uid in {getattr(previous, attribute) for previous in states[:-1]}:
                raise ValueError('Object UID reused across study slots')
        return states
