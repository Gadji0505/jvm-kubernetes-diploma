"""Run as many audited, sequential comparison campaigns as a session permits."""
from __future__ import annotations

import argparse
import time

from analysis.study_bundle import document
from analysis.warmup_statistics import require
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.journal import Journal
from research.continue_comparison import PLAN, RUNTIME, run


def run_queue(minutes: int) -> None:
    require(70 <= minutes <= 360, 'Use a bounded comparison session')
    deadline = time.monotonic() + minutes * 60
    sha = PLAN.with_suffix('.sha256').read_text(encoding='ascii').strip()
    sessions = [row['session'] for row in document(PLAN.read_bytes())['arms']]
    with Journal(RUNTIME / 'continuation.jsonl'):
        for index, session in enumerate(sessions):
            folder = RUNTIME / session
            audit = folder / 'verification.json'
            if audit.exists() and (folder / 'export-manifest.json').exists():
                bound = load_plan(PLAN, sha, session)
                receipt = document(audit.read_bytes())
                require(receipt['status'] == 'PASS' and receipt['campaign'] == bound.binding()
                        and receipt['attempts'] == len(bound.scales) and receipt['unused_attempts'] == 0,
                        'Existing campaign has no complete audit; queue stopped')
                print('ALREADY_AUDITED', session, flush=True)
                continue
            require(index > 0 and not folder.exists(),
                    'An existing or uninitialized first campaign must be reconciled separately')
            if deadline - time.monotonic() < 70 * 60:
                print('TIME_WINDOW_FINISHED', session, flush=True)
                return
            print('PREPARING', session, flush=True)
            run(session, wait_minutes=1)
        print('COMPARISON_SEARCH_COMPLETE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=int, required=True)
    args = parser.parse_args()
    run_queue(args.minutes)
