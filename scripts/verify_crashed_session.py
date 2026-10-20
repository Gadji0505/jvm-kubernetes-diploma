"""Verify the actual durable gap captured after optimizer SIGKILL, before recovery."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from jvm_optimizer.configuration import load_configuration
from jvm_optimizer.journal import Journal
from jvm_optimizer.online import OnlineOptimizer
from jvm_optimizer.trials import TrialLedger


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--fault', type=Path, required=True)
    args = parser.parse_args()
    export = json.loads((args.directory / 'export-manifest.json').read_bytes())
    for row in export['files']:
        path = args.directory / row['path']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == row['sha256']
    fault = json.loads(args.fault.read_bytes())
    assert fault['status'] == 'PASS' and fault['signal'] == 'kill' and fault['fault_injected'] is True
    assert fault['main_container_exit']['exitCode'] == 137
    assert fault['observation_before_fault']['started_request_records'] > 0
    config = load_configuration(args.directory / 'configuration.json')
    binding = TrialLedger.read_binding(args.directory / 'trials.jsonl')
    with (OnlineOptimizer(args.directory / 'model.jsonl', config.space, config.slo, config.objective, config.online, config.gp) as model,
         TrialLedger(args.directory / 'trials.jsonl', binding, space=config.space, slo=config.slo, policy=config.objective) as ledger,
         Journal(args.directory / 'operations.jsonl') as operations):
        ledger.verify_model(model)
        pending = ledger.pending
        assert pending is not None and pending.proposal.trial_id == fault['trial']
        assert pending.phase == 'measuring' and pending.decision is None
        assert pending.operation_id == fault['observation_before_fault']['operation_id']
        assert pending.safe_before.to_dict() == fault['observation_before_fault']['safe_before']
        assert model.pending == pending.proposal
        assert len(model.observations) == fault['trial'] - 1 and not model.failed_trials
        assert len(pending.memory_events) == len(pending.cohort) == 2
        assert not any(event.get('kind') in ('controller_measurement', 'controller_trial_finalized')
            and event.get('operation_id') == pending.operation_id for event in operations.events)
        raw = args.directory / 'requests' / f'trial-{fault["trial"]}-{pending.operation_id}.requests.jsonl'
        records = [json.loads(line) for line in raw.read_text(encoding='utf-8').splitlines()]
        assert records[0]['kind'] == 'header'
        assert not any(value['kind'] in ('summary', 'interrupted') for value in records)
        samples = [value for value in records if value['kind'] == 'request']
        assert len(samples) >= fault['observation_before_fault']['started_request_records']
        report = {'status': 'PASS', 'pending_trial': fault['trial'], 'pending_phase': pending.phase,
            'decision': None, 'observations': len(model.observations), 'failed_trials': len(model.failed_trials),
            'recorded_partial_requests': len(samples), 'safe_before': pending.safe_before.to_dict(),
            'candidate': pending.proposal.configuration.to_dict(), 'operation_id': pending.operation_id,
            'scope': 'Actual main optimizer exit137 left applied/measuring WAL and partial unsummarized traffic; no numeric observation or fabricated failure before new recovery'}
    for row in export['files']:
        assert hashlib.sha256((args.directory / row['path']).read_bytes()).hexdigest() == row['sha256']
    (args.directory / 'pending-verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS true measuring-stage crash gap: pending4, observations3/failures0, no decision/summary/interrupted marker, exact source bytes unchanged')


if __name__ == '__main__':
    main()
