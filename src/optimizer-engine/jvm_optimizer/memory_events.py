"""Exact local cgroup v2 kernel counters, bound to one container/JVM snapshot."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import cast

from .domain import integer
from .journal import mapping


def _validate_path(value: object) -> None:
    if (not isinstance(value, str) or not value.startswith('/') or len(value) > 4096 or '\x00' in value
            or '//' in value or str(PurePosixPath(value)) != value or '..' in PurePosixPath(value).parts):
        raise ValueError('A canonical absolute Linux cgroup path is required')


@dataclass(frozen=True, slots=True)
class MemoryEvents:
    cgroup_path: str
    events_file: str
    oom_events: int
    oom_kills: int
    max_events: int
    observed_at_epoch_millis: int
    scope: str = 'cgroup_v2_local'

    def __post_init__(self) -> None:
        for value in (self.cgroup_path, self.events_file):
            _validate_path(value)
        if not self.events_file.endswith('/memory.events.local') or self.scope != 'cgroup_v2_local':
            raise ValueError('Only the declared local cgroup v2 kernel source is supported')
        for name in ('oom_events', 'oom_kills', 'max_events', 'observed_at_epoch_millis'):
            value = getattr(self, name)
            integer(name, value, 1 if name == 'observed_at_epoch_millis' else 0)
            if value > 2**63 - 1:
                raise ValueError('Target kernel counter exceeds the exact Java long contract')

    @classmethod
    def from_dict(cls, value: object) -> MemoryEvents:
        data = mapping(value, 'memory events')
        if set(data) != set(cls.__dataclass_fields__):
            raise ValueError('Unexpected memory events schema')
        return cls(cast(str, data['cgroup_path']), cast(str, data['events_file']),
            cast(int, data['oom_events']), cast(int, data['oom_kills']), cast(int, data['max_events']),
            cast(int, data['observed_at_epoch_millis']), cast(str, data['scope']))

    @classmethod
    def from_target(cls, value: object) -> MemoryEvents | None:
        """Unavailable sensor cannot authorize measurement, but must allow rollback.

        Raw target JSON remains in PodRuntime. Static resource readers can still
        restore a workload whose memory sensor is missing or malformed.
        """
        try:
            data = mapping(value, 'target memory events')
            keys = {'available', 'unavailableReason', 'cgroupPath', 'eventsFile', 'scope',
                    'oomEvents', 'oomKills', 'maxEvents', 'observedAtEpochMillis'}
            if set(data) != keys or data['available'] is not True or data['unavailableReason'] is not None:
                return None
            return cls(cast(str, data['cgroupPath']), cast(str, data['eventsFile']), cast(int, data['oomEvents']),
                cast(int, data['oomKills']), cast(int, data['maxEvents']), cast(int, data['observedAtEpochMillis']),
                cast(str, data['scope']))
        except (ValueError, TypeError):
            return None

    def delta(self, after: MemoryEvents) -> int:
        if (self.cgroup_path, self.events_file, self.scope) != (after.cgroup_path, after.events_file, after.scope):
            raise ValueError('Cgroup memory counter source changed')
        if any(getattr(after, name) < getattr(self, name) for name in
               ('oom_events', 'oom_kills', 'max_events', 'observed_at_epoch_millis')):
            raise ValueError('Cgroup memory counters or source clock moved backwards')
        return after.oom_kills - self.oom_kills

    def to_dict(self) -> dict[str, object]:
        return asdict(self)
