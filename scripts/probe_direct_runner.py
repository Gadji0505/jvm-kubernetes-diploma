"""Offline Linux packaging probe; never executes a physical trial or Measurement."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, make_optimizer
from jvm_optimizer.direct import DirectOptions
from jvm_optimizer.runtime import EngineRuntime


def main(config_path: Path) -> None:
    config = load_configuration(config_path)
    if not isinstance(config, DirectRunConfiguration):
        raise ValueError('A direct configuration envelope is required')
    root_read_only = any(parts[4] == '/' and 'ro' in parts[5].split(',')
        for parts in (line.split() for line in Path('/proc/self/mountinfo').read_text().splitlines()))
    if os.getuid() != 10001 or not root_read_only:
        raise ValueError('Probe requires the actual readonly Linux UID10001 runner')
    rows: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix='direct-probe-') as directory:
        for method in ('static', 'random', 'pso', 'bfo', 'hybrid'):
            document = replace(config, strategy=DirectOptions(method=method, total_trials=5, population=2))
            path = Path(directory) / method
            with make_optimizer(path, document) as model:
                proposal = model.ask(document.execution.traffic.context(1), baseline=document.execution.controller.baseline)
                assert proposal.mode == 'baseline' and model.pending == proposal
            before = path.read_bytes()
            with make_optimizer(path, document) as recovered:
                assert recovered.pending == proposal and not recovered.observations
                assert before == path.read_bytes()
                recovered.fail(proposal.trial_id, 'offline packaging probe: candidate never physically executed')
                assert len(recovered.failed_trials) == 1 and not recovered.observations
            rows.append({'method': method, 'pending_replay': True, 'explicit_failure_without_measurement': True})
    print(json.dumps({'status': 'PASS', 'scope': 'Offline Linux model/journal packaging probe; no API, traffic or JVM measurements',
        'uid': os.getuid(), 'root_read_only': root_read_only, 'runtime': asdict(EngineRuntime.discover()), 'strategies': rows}, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python probe_direct_runner.py /config/run.json (inside Linux runner)')
    main(Path(sys.argv[1]))
