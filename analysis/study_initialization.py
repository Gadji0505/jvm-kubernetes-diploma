"""Verify production initialization evidence with explicit before/after resources.

Read-only consistency audit, not an API writer or substitute for live preflight.
CPU limits are parameters, not a relaxed equality check against arbitrary state.
"""
from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from analysis.study_execution import stamp, text
from analysis.warmup_statistics import require, sha
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal, mapping
from jvm_optimizer.kubernetes import ContainerResources
from jvm_optimizer.memory_events import MemoryEvents
from jvm_optimizer.rollout import RolloutIntent, heap_options

Cohort = tuple[tuple[str, str, str], ...]


def resources(configuration: Configuration) -> dict[str, int]:
    return dict(cpu_request_m=configuration.cpu_request_m, cpu_limit_m=configuration.cpu_limit_m,
                memory_request_bytes=configuration.memory_request_mib * 1024**2,
                memory_limit_bytes=configuration.memory_limit_mib * 1024**2)


def target_container(spec: dict[str, Any]) -> dict[str, Any]:
    containers = spec['containers']
    require(len(containers) == 1 and containers[0]['name'] == 'target'
            and not spec.get('initContainers') and not spec.get('ephemeralContainers'), 'Unexpected target container layout')
    return containers[0]


def verify_container(container: dict[str, Any], expected: Configuration) -> None:
    require(asdict(ContainerResources.parse(container['resources'])) == resources(expected), 'Raw container resources differ')
    options = [e for e in container['env'] if e['name'] == 'JAVA_TOOL_OPTIONS']
    require(len(options) == 1 and 'value' in options[0] and 'valueFrom' not in options[0], 'Ambiguous JVM options')
    require(heap_options(options[0]['value'], expected) == options[0]['value'], 'Heap options differ from expected configuration')


def cohort(snapshot: dict[str, Any], expected: Configuration, *, clean: bool) -> Cohort:
    require(stamp(snapshot['started_at']) <= stamp(snapshot['completed_at']), 'Reversed snapshot times')
    identities: list[tuple[str, str, str]] = []
    for pod in snapshot['pods']:
        identity, raw, jvm = pod['identity'], pod['raw_pod'], pod['raw_configuration']
        require(pod['initial_heap_bytes'] == expected.xms_mib * 1024**2
                and pod['maximum_heap_bytes'] == expected.xmx_mib * 1024**2, 'Snapshot heap differs')
        require(pod['desired_resources'] == pod['applied_resources'] == resources(expected), 'Snapshot resources differ')
        require(raw['metadata']['uid'] == identity['uid'] and raw['metadata']['name'] == identity['name']
                and jvm['jvmRunId'] == identity['jvm_run_id'], 'Raw/snapshot identity differs')
        verify_container(target_container(raw['spec']), expected)
        statuses = raw['status']['containerStatuses']
        require(len(statuses) == 1 and statuses[0]['name'] == 'target', 'Ambiguous container status')
        status = statuses[0]
        require(status['containerID'] == identity['container_id'] and status['restartCount'] == pod['restarts']
                and status['ready'] is True, 'Raw/snapshot container status differs')
        require(asdict(ContainerResources.parse(status['resources'])) == resources(expected), 'Raw applied resources differ')
        require(jvm['initialHeapBytes'] == pod['initial_heap_bytes'] and jvm['maximumHeapBytes'] == pod['maximum_heap_bytes']
                and type(pod['available_processors']) is int and pod['available_processors'] > 0
                and jvm['availableProcessors'] == pod['available_processors'], 'Raw JVM state differs')
        # The pinned Temurin21 runtime exposes its concurrent G1 bean too.
        require(set(jvm['collectors']) == {'G1 Young Generation', 'G1 Concurrent GC', 'G1 Old Generation'}, 'Unexpected collector')
        memory = MemoryEvents.from_target(jvm['memoryEvents'])
        if memory is None:
            raise ValueError('Missing memory events')
        require(asdict(memory) == pod['memory_events'], 'Raw/snapshot memory events differ')
        require(type(pod['restarts']) is int and pod['restarts'] >= 0, 'Invalid restart count')
        if clean:
            require(pod['restarts'] == 0 and memory.oom_kills == 0 and memory.oom_events == 0, 'Fresh cohort restart/OOM failure')
        identities.append((text(identity['uid']), text(identity['container_id']), text(identity['jvm_run_id'])))
    require(len(identities) == 2 and all(len({r[column] for r in identities}) == 2 for column in range(3)), 'Two distinct actual JVM identities required')
    return tuple(sorted(identities))


def verify_initialization(first: Path, second: Path, preflight: Path, first_journal: Path, second_journal: Path,
                          *, initial: Configuration, desired: Configuration,
                          configuration_paths: tuple[Path, Path], detour_xms_mib: int = 192) -> dict[str, Any]:
    require(detour_xms_mib != desired.xms_mib, 'Detour must change heap to require a fresh JVM')
    require(len(configuration_paths) == 2, 'Two maintenance configuration files required')
    paths = (first, second, preflight, first_journal, second_journal, *configuration_paths)
    require(len({p.name for p in paths}) == len(paths), 'Evidence basenames must be unique')
    reports = [json.loads(path.read_bytes()) for path in (first, second)]
    intermediate = replace(desired, xms_mib=detour_xms_mib)
    expected_before, expected_after = (initial, intermediate), (intermediate, desired)
    first_cohort: Cohort | None = None
    previous: Cohort | None = None
    deployment: str | None = None
    for index, (report, journal_path) in enumerate(zip(reports, (first_journal, second_journal), strict=True)):
        require(report['status'] == 'PASS' and report['new_pods'] is True and report['no_traffic'] is True, 'Initialization not a fresh successful maintenance operation')
        require(report['desired'] == expected_after[index].to_dict(), 'Report desired configuration differs')
        policy = load_configuration(configuration_paths[index])
        if not isinstance(policy, DirectRunConfiguration):
            raise ValueError('Maintenance policy must be direct')
        require(policy.execution.controller.baseline == expected_after[index], 'Maintenance policy baseline differs')
        before, after = report['before'], report['after']
        old = cohort(before, expected_before[index], clean=False)
        new = cohort(after, expected_after[index], clean=True)
        require(stamp(report['started_at']) <= stamp(before['started_at']) <= stamp(before['completed_at'])
                <= stamp(after['started_at']) <= stamp(after['completed_at']) <= stamp(report['finished_at']), 'Maintenance timeline differs')
        require(all({r[c] for r in old}.isdisjoint(r[c] for r in new) for c in range(3)), 'Maintenance reused JVM/container/Pod identity')
        if previous is None:
            first_cohort, deployment = old, text(before['deployment_uid'])
        else:
            require(old == previous, 'Cohort changed between maintenance operations')
        require(before['deployment_uid'] == after['deployment_uid'] == deployment, 'Deployment identity changed')
        with Journal(journal_path) as journal:
            events = journal.events
            require(events[-1]['kind'] == 'research_baseline_ready' and events[-1]['actual'] == after
                    and events[-1]['no_traffic'] is True, 'Report differs from durable ready event')
            beginnings = [e for e in events if e['kind'] == 'research_baseline_initialization']
            require(len(beginnings) == 1 and beginnings[0]['before'] == before
                    and beginnings[0]['desired'] == report['desired']
                    and beginnings[0]['configuration_sha256'] == sha(configuration_paths[index]), 'Report/configuration differs from durable before/desired event')
            writes = [e for e in events if e['kind'] == 'rollout_write_confirmed']
            require(bool(writes) and writes[-1]['state'] == 'accepted'
                    and all(e['operation_id'] == report['operation_id'] for e in writes), 'Missing matching accepted rollout receipt')
            pending = [e for e in events if e['kind'] == 'rollout_write_pending']
            require(bool(pending), 'Missing durable rollout intent')
            intent = RolloutIntent.decode(json.dumps(pending[-1]['intent']))
            require(intent.state == 'accepted' and intent.operation_id == report['operation_id']
                    and intent.deployment_uid == deployment and intent.previous == expected_before[index]
                    and intent.candidate == expected_after[index], 'Rollout intent configuration/identity differs')
            for spec, configuration in [(intent.baseline_spec, expected_before[index]),
                                        (intent.candidate_spec, expected_after[index]), (intent.rollback_spec, expected_before[index])]:
                template = mapping(spec['template'], 'rollout template')
                verify_container(target_container(mapping(template['spec'], 'rollout Pod spec')), configuration)
            require(tuple(sorted((p.uid, p.container_id, p.jvm_run_id) for p in intent.original_cohort)) == old
                    and tuple(sorted((p.uid, p.container_id, p.jvm_run_id) for p in intent.applied_cohort)) == new
                    and intent.applied_restarts == (0, 0), 'Rollout intent cohorts differ')
        previous = new
    if previous is None or first_cohort is None:
        raise ValueError('Missing cohort')
    require(all({r[c] for r in first_cohort}.isdisjoint(r[c] for r in previous) for c in range(3)), 'Final cohort reuses initial identity')
    final = json.loads(preflight.read_bytes())
    require(final['status'] == 'PASS' and final['deployment_uid'] == deployment
            and final['baseline'] == desired.to_dict(), 'Final preflight binding differs')
    actual: list[tuple[str, str, str]] = []
    processors = {p['identity']['uid']: p['available_processors'] for p in reports[-1]['after']['pods']}
    for pod in final['pods']:
        jvm = pod['configuration']
        actual.append((pod['uid'], pod['container_id'], jvm['jvmRunId']))
        require(pod['resources'] == resources(desired)
                and type(pod['cpu_quota']) is int and type(pod['cpu_period']) is int
                and pod['cpu_quota'] > 0 and pod['cpu_period'] > 0
                and pod['cpu_quota'] * 1000 == desired.cpu_limit_m * pod['cpu_period']
                and pod['memory_max'] == desired.memory_limit_mib * 1024**2, 'Final kernel/resource proof differs')
        require(jvm['initialHeapBytes'] == desired.xms_mib * 1024**2 and jvm['maximumHeapBytes'] == desired.xmx_mib * 1024**2
                and type(jvm['availableProcessors']) is int and jvm['availableProcessors'] > 0
                and jvm['availableProcessors'] == processors.get(pod['uid']), 'Final actual JVM state differs')
        memory = MemoryEvents.from_target(jvm['memoryEvents'])
        require(memory is not None and memory.oom_kills == 0 and memory.oom_events == 0, 'Final memory guard differs')
        kernel = dict(line.split() for line in pod['kernel_memory_events'].splitlines())
        require(int(kernel['oom_kill']) == int(kernel['oom']) == 0, 'Final kernel memory events differ')
    require(tuple(sorted(actual)) == previous and stamp(final['at']) >= stamp(reports[-1]['after']['completed_at']), 'Final preflight cohort/time differs')
    return dict(status='PASS', initial=initial.to_dict(), desired=desired.to_dict(),
        initialization=dict(report_sha256=sha(second), cohort=[list(c) for c in previous],
                            completed_at=stamp(reports[-1]['after']['completed_at'])),
        available_processors=[p['configuration']['availableProcessors'] for p in final['pods']],
        files_sha256={p.name: sha(p) for p in paths})
