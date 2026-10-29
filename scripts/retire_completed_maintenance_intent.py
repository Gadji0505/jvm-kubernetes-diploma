"""Explicitly archive a completed rollout intent after a restart-annotation-only maintenance.

No automatic adoption of external changes: requires operator-supplied before/after
snapshots, exact live equality, terminal writers, VPA Off and the writer Lease.
Leaves the Deployment spec and every existing campaign journal unchanged.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from smoke_kubernetes_writes import kubectl
from jvm_optimizer.actuation import INTENT_ANNOTATION, ROLLOUT_ANNOTATION
from jvm_optimizer.journal import mapping
from jvm_optimizer.rollout import RolloutIntent, spec_hash

RESTART = 'kubectl.kubernetes.io/restartedAt'
DEPLOYMENT = '/apis/apps/v1/namespaces/jvm-opt/deployments/jvm-platform-target'


def plan(before: dict[str, object], after: dict[str, object]) -> list[dict[str, object]]:
    old_meta, new_meta = mapping(before['metadata'], 'old metadata'), mapping(after['metadata'], 'new metadata')
    if old_meta['uid'] != new_meta['uid']:
        raise ValueError('Deployment UID changed')
    old_annotations = mapping(old_meta['annotations'], 'old annotations')
    new_annotations = mapping(new_meta['annotations'], 'new annotations')
    if INTENT_ANNOTATION in old_annotations or INTENT_ANNOTATION in new_annotations:
        raise ValueError('Resource intent requires its own recovery')
    encoded = old_annotations[ROLLOUT_ANNOTATION]
    if new_annotations.get(ROLLOUT_ANNOTATION) != encoded:
        raise ValueError('Rollout intent changed during maintenance')
    intent = RolloutIntent.decode(encoded)
    if intent.state not in ('accepted', 'rolled_back') or intent.deployment_uid != old_meta['uid']:
        raise ValueError('Only a completed matching rollout intent can be retired')
    expected = intent.candidate_spec if intent.state == 'accepted' else intent.rollback_spec
    old_spec, new_spec = mapping(before['spec'], 'old spec'), mapping(after['spec'], 'new spec')
    if spec_hash(expected) != spec_hash(old_spec):
        raise ValueError('Before snapshot does not match completed durable spec')
    stripped: list[str] = []
    stamps: list[object] = []
    for source in (old_spec, new_spec):
        spec = copy.deepcopy(source)
        template = mapping(spec['template'], 'template')
        meta = mapping(template['metadata'], 'template metadata')
        annotations = mapping(meta.get('annotations', {}), 'template annotations')
        stamps.append(annotations.pop(RESTART, None))
        if annotations:
            meta['annotations'] = annotations
        else:
            meta.pop('annotations', None)
        template['metadata'], spec['template'] = meta, template
        stripped.append(spec_hash(spec))
    if stripped[0] != stripped[1] or stamps[0] == stamps[1] or not isinstance(stamps[1], str):
        raise ValueError('Only an explicit restart-annotation change is supported')
    return [
        {'op': 'test', 'path': '/metadata/uid', 'value': new_meta['uid']},
        {'op': 'test', 'path': '/metadata/resourceVersion', 'value': new_meta['resourceVersion']},
        {'op': 'test', 'path': '/spec', 'value': new_spec},
        {'op': 'test', 'path': '/metadata/annotations/research.jvm-opt~1rollout-intent', 'value': encoded},
        {'op': 'remove', 'path': '/metadata/annotations/research.jvm-opt~1rollout-intent'},
    ]


def patch(kind: str, name: str, operations: list[dict[str, object]]) -> dict[str, object]:
    return mapping(json.loads(kubectl('-n', 'jvm-opt', 'patch', kind, name, '--type=json',
        '-p', json.dumps(operations), '-o', 'json')), 'patched object')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--before', required=True, type=Path)
    parser.add_argument('--after', required=True, type=Path)
    parser.add_argument('--archive', required=True, type=Path)
    args = parser.parse_args()
    before = mapping(json.loads(args.before.read_text(encoding='utf-8-sig')), 'before')
    after = mapping(json.loads(args.after.read_text(encoding='utf-8-sig')), 'after')
    plan(before, after)
    if args.archive.exists() or not args.archive.resolve().is_relative_to(ROOT):
        raise ValueError('A new archive inside the workspace is required')
    for kind in ('jobs', 'pods'):
        items = json.loads(kubectl('-n', 'jvm-opt', 'get', kind, '-l', 'app.kubernetes.io/name=jvm-optimizer', '-o', 'json'))['items']
        for item in items:
            terminal = item['status']['phase'] in ('Succeeded', 'Failed') if kind == 'pods' else any(
                c['type'] in ('Complete', 'Failed') and c['status'] == 'True' for c in item['status'].get('conditions', []))
            if not terminal:
                raise ValueError('Nonterminal optimizer writer exists')
    if any(v['spec']['updatePolicy']['updateMode'] != 'Off' for v in json.loads(kubectl('-n', 'jvm-opt', 'get', 'vpa', '-o', 'json'))['items']):
        raise ValueError('VPA must be Off')
    current = mapping(json.loads(kubectl('get', '--raw', DEPLOYMENT)), 'live Deployment')
    if current['spec'] != after['spec']:
        raise ValueError('Live spec differs from supplied maintenance snapshot')
    operations = plan(before, current)
    lease = json.loads(kubectl('-n', 'jvm-opt', 'get', 'lease', 'jvm-optimizer', '-o', 'json'))
    if lease['spec'].get('holderIdentity'):
        raise ValueError('Writer Lease must be explicitly released; expiry is not assumed')
    # Archive first. If mutation or observation fails, the exact original intent
    # and live resourceVersion remain available; never retry blindly.
    with args.archive.open('x', encoding='utf-8') as output:
        json.dump({'status': 'PREPARED', 'before': before, 'live_before_retirement': current,
            'patch': operations, 'scope': 'Explicit terminal-intent retirement after controlled restart metadata only'}, output, indent=2)
        output.write('\n')
    holder = 'maintenance-' + uuid.uuid4().hex
    stamp = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    started = time.monotonic()
    patch('lease', 'jvm-optimizer', [
        {'op': 'test', 'path': '/metadata/resourceVersion', 'value': lease['metadata']['resourceVersion']},
        {'op': 'test', 'path': '/metadata/uid', 'value': lease['metadata']['uid']},
        {'op': 'add', 'path': '/spec/holderIdentity', 'value': holder},
        {'op': 'add', 'path': '/spec/leaseDurationSeconds', 'value': 60},
        {'op': 'add', 'path': '/spec/acquireTime', 'value': stamp},
        {'op': 'add', 'path': '/spec/renewTime', 'value': stamp},
        {'op': 'add', 'path': '/spec/leaseTransitions', 'value': lease['spec'].get('leaseTransitions', 0) + 1},
    ])
    try:
        if time.monotonic() - started > 15:
            raise TimeoutError('Insufficient conservative Lease write budget')
        retired = patch('deployment', 'jvm-platform-target', operations)
        assert retired['spec'] == current['spec']
        assert ROLLOUT_ANNOTATION not in mapping(mapping(retired['metadata'], 'metadata')['annotations'], 'annotations')
        result = args.archive.with_suffix('.result.json')
        with result.open('x', encoding='utf-8') as output:
            json.dump({'status': 'PASS', 'spec_sha256': spec_hash(mapping(retired['spec'], 'spec')),
                'deployment': retired, 'archive': str(args.archive), 'holder': holder}, output, indent=2)
            output.write('\n')
    finally:
        patch('lease', 'jvm-optimizer', [
            {'op': 'test', 'path': '/metadata/uid', 'value': lease['metadata']['uid']},
            {'op': 'test', 'path': '/spec/holderIdentity', 'value': holder},
            {'op': 'replace', 'path': '/spec/holderIdentity', 'value': ''},
        ])
    print('PASS archived completed intent; unchanged live spec; guarded CAS retirement; writer Lease released')


if __name__ == '__main__':
    main()
