"""Load dedicated local target/runner and attest kind's actual image identity."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODES = {'jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2'}
IMAGES = {'jvm-opt-optimizer:0.1.0-runner', 'jvm-opt-optimizer:0.1.0-direct',
          'jvm-opt-optimizer:timing-bracket-candidate', 'jvm-opt-optimizer:utc-projection-candidate',
          'jvm-opt-optimizer:core-pilot', 'jvm-opt-optimizer:axis-study-candidate',
          'jvm-opt-target:0.1.0-oom'}


def command(*args: str) -> str:
    return subprocess.run(args, cwd=ROOT, check=True, capture_output=True,
                          text=True, encoding='utf-8', timeout=180).stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', choices=sorted(IMAGES), default='jvm-opt-optimizer:0.1.0-runner')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    kind = str(ROOT / '.tools/bin/kind.exe')
    nodes = set(command(kind, 'get', 'nodes', '--name', 'jvm-opt').splitlines())
    if nodes != NODES:
        raise ValueError('Unexpected laboratory node inventory')
    original = json.loads(command('docker', 'image', 'inspect', args.image))[0]
    command(kind, 'load', 'docker-image', args.image, '--name', 'jvm-opt')
    tag = 'docker.io/library/' + args.image
    pinned = 'docker.io/library/' + args.image.rsplit(':', 1)[0] + '@' + original['Id']
    reports: dict[str, object] = {}
    references: set[str] = set()
    config_digests: set[str] = set()
    for node in sorted(nodes):
        listing = command('docker', 'exec', node, 'ctr', '--namespace', 'k8s.io', 'images', 'ls')
        source = [line.split() for line in listing.splitlines() if line.split() and line.split()[0] == tag]
        if len(source) != 1 or source[0][2] != original['Id']:
            raise ValueError('containerd source descriptor differs from Docker build: ' + node)
        # kind's archive import registers a tag, but its synthetic repoDigest is
        # not necessarily addressable by CRI ImageStatus. Add an actual image
        # record named by the verified content descriptor; never drop pinning.
        command('docker', 'exec', node, 'ctr', '--namespace', 'k8s.io', 'images', 'tag', '--force', tag, pinned)
        actual = json.loads(command('docker', 'exec', node, 'crictl', 'inspecti', pinned))
        spec, status = actual['info']['imageSpec'], actual['status']
        if (spec['rootfs']['diff_ids'] != original['RootFS']['Layers']
                or spec['config'] != original['Config']
                or spec['architecture'] != original['Architecture'] or spec['os'] != original['Os']):
            raise ValueError('Imported image rootfs/config/platform differs from local build: ' + node)
        digests = status['repoDigests']
        if pinned not in digests:
            raise ValueError('CRI did not resolve the explicitly pinned descriptor')
        references.add(pinned)
        config_digests.add(status['id'])
        reports[node] = {'id': status['id'], 'repo_digests': digests, 'repo_tags': status['repoTags'],
                         'rootfs_diff_ids': spec['rootfs']['diff_ids'], 'config': spec['config']}
    if len(references) != 1 or len(config_digests) != 1:
        raise ValueError('Nodes imported heterogeneous runner identities')
    report = {'status': 'PASS', 'local_image': args.image, 'local_descriptor_id': original['Id'],
        'cluster_reference': references.pop(), 'cluster_config_digest': config_digests.pop(), 'nodes': reports,
        'scope': 'Actual local build rootfs/config/platform equals imported CRI image on all three owned nodes; not a publisher signature'}
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')
    print(report['cluster_reference'])


if __name__ == '__main__':
    main()
