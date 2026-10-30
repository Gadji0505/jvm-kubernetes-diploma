"""Durable host orchestration states; authorization/audits remain caller obligations."""
from __future__ import annotations

import math
import re
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / path))
from audit_prometheus_window import array
from jvm_optimizer.journal import Journal, canonical, mapping

STAGES = ('initialization_requested', 'initialization_ready', 'config_map_intent',
    'config_map_attempt', 'config_map_receipt', 'job_intent', 'job_attempt',
    'job_receipt', 'job_terminal', 'slot_audited')


def sha(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch('[a-f0-9]{64}', value) is None:
        raise ValueError('SHA256 must be64lowercasehex')
    return value


def text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Nonempty recorded text required')
    return value


def stamp(value: object) -> float:
    if type(value) not in (float, int) or not math.isfinite(float(str(value))) or float(str(value)) < 0:
        raise ValueError('Finite nonnegative timestamp required')
    return float(str(value))


@dataclass(frozen=True)
class State:
    ordinal: int
    session: str
    phase: str
    cohort: tuple[tuple[str, str, str], ...] = ()
    initialized_at: float | None = None
    config_map_uid: str | None = None
    job_uid: str | None = None
    terminal_outcome: str | None = None
    safe_to_continue: bool = False
    fault: str | None = None


class ExecutionLedger:
    """Use inside an already locked Journal; validate before fsynced append."""

    def __init__(self, journal: Journal, binding: dict[str, str], sessions: tuple[str, ...]) -> None:
        if set(binding) != {'archive_sha256', 'protocol_sha256', 'controller_sha256', 'runtime_sha256', 'execution_seal_sha256'}:
            raise ValueError('Complete execution binding required')
        for value in binding.values():
            sha(value)
        if len(sessions) != 30 or len(set(sessions)) != 30:
            raise ValueError('All30unique serialized sessions required')
        for session in sessions:
            text(session)
        self.journal, self.sessions = journal, sessions
        self.states: tuple[State, ...] = ()
        header: dict[str, object] = {'kind': 'warmup_execution_bound', 'schema': 1,
            'binding': dict(binding), 'sessions': list(sessions)}
        if not journal.events:
            journal.append(header)
        if canonical(journal.events[0]) != canonical(header):
            raise ValueError('Execution binding or serialized sessions changed')
        for event in journal.events[1:]:
            self.states = self._apply(event)

    @property
    def current(self) -> State | None:
        return self.states[-1] if self.states else None

    def _apply(self, event: dict[str, object]) -> tuple[State, ...]:
        if set(event) != {'kind', 'ordinal', 'at', 'payload'}:
            raise ValueError('Unexpected orchestration event fields')
        stamp(event['at'])
        payload = mapping(event['payload'], 'stage payload')
        kind, ordinal = text(event['kind']), event['ordinal']
        if kind == STAGES[0]:
            if type(ordinal) is not int or ordinal != len(self.states) + 1 or not 1 <= ordinal <= 30:
                raise ValueError('Cannot skip or repeat serialized slot')
            old = self.current
            if old is not None and (old.phase != 'slot_audited' or not old.safe_to_continue or old.fault is not None):
                raise ValueError('Predecessor has not passed safe continuation gate')
            if payload != {'session': self.sessions[ordinal - 1]}:
                raise ValueError('Session differs from serialized slot')
            return (*self.states, State(ordinal, self.sessions[ordinal - 1], kind))
        old = self.current
        if old is None or type(ordinal) is not int or ordinal != old.ordinal:
            raise ValueError('Event belongs to no active slot')
        if kind == 'execution_fault':
            if set(payload) != {'reason'} or old.fault is not None:
                raise ValueError('Fault already recorded or malformed')
            return (*self.states[:-1], replace(old, fault=text(payload['reason'])))
        if kind == 'execution_remediated':
            if old.fault is None or set(payload) != {'reason', 'proof_sha256'}:
                raise ValueError('Explicit fault and remediation evidence required')
            text(payload['reason'])
            sha(payload['proof_sha256'])
            return (*self.states[:-1], replace(old, fault=None))
        if old.fault is not None:
            raise ValueError('Execution halted pending explicit remediation')
        expected = STAGES.index(old.phase) + 1
        if expected >= len(STAGES) or kind != STAGES[expected]:
            raise ValueError('Cannot skip, repeat or reorder lifecycle stage')
        new = replace(old, phase=kind)
        if kind == 'initialization_ready':
            if set(payload) != {'report_sha256', 'cohort', 'completed_at'}:
                raise ValueError('Initialization report/cohort/time required')
            sha(payload['report_sha256'])
            cohort_raw = array(payload['cohort'])
            if len(cohort_raw) != 2:
                raise ValueError('Two actual Pod/container/JVM identities required')
            # Normalize via JSON-shaped validation without accepting arbitrary tuples.
            identities: list[tuple[str, str, str]] = []
            for item in cohort_raw:
                triple = array(item)
                if len(triple) != 3:
                    raise ValueError('Identity triple required')
                identities.append((text(triple[0]), text(triple[1]), text(triple[2])))
            cohort = tuple(sorted(identities))
            if len({item[0] for item in cohort}) != 2:
                raise ValueError('Pod UIDs must be distinct')
            used_uids = {item[0] for state in self.states[:-1] for item in state.cohort}
            if used_uids.intersection(item[0] for item in cohort):
                raise ValueError('JVM cohort reused across independent runs')
            new = replace(new, cohort=cohort, initialized_at=stamp(payload['completed_at']))
        elif kind in ('config_map_intent', 'job_intent'):
            if set(payload) != {'manifest_sha256'}:
                raise ValueError('Exact manifest intent required')
            sha(payload['manifest_sha256'])
        elif kind in ('config_map_attempt', 'job_attempt'):
            if payload:
                raise ValueError('Attempt identity derives from durable intent')
        elif kind in ('config_map_receipt', 'job_receipt'):
            if set(payload) != {'uid'}:
                raise ValueError('Actual UID receipt required')
            uid = text(payload['uid'])
            new = replace(new, config_map_uid=uid) if kind == 'config_map_receipt' else replace(new, job_uid=uid)
        elif kind == 'job_terminal':
            if set(payload) != {'outcome', 'evidence_sha256'} or payload['outcome'] not in ('Complete', 'Failed'):
                raise ValueError('Actual terminal condition/evidence required')
            sha(payload['evidence_sha256'])
            new = replace(new, terminal_outcome=text(payload['outcome']))
        elif kind == 'slot_audited':
            if set(payload) != {'proof_sha256', 'safe_to_continue'} or type(payload['safe_to_continue']) is not bool:
                raise ValueError('Audit evidence and explicit continuation decision required')
            sha(payload['proof_sha256'])
            new = replace(new, safe_to_continue=payload['safe_to_continue'])
        return (*self.states[:-1], new)

    def record(self, kind: str, payload: dict[str, object]) -> State:
        ordinal = len(self.states) + 1 if kind == STAGES[0] else (self.current.ordinal if self.current else 0)
        event: dict[str, object] = {'kind': kind, 'ordinal': ordinal, 'at': time.time(), 'payload': payload}
        states = self._apply(event)
        self.journal.append(event)  # fsync before the caller may invoke its API write.
        self.states = states
        return self.states[-1]
