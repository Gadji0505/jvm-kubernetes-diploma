"""Run as many audited, sequential comparison campaigns as a session permits."""
from __future__ import annotations

import argparse
import time

from analysis.study_bundle import document
from analysis.warmup_statistics import require
from jvm_optimizer.campaign_schedule import load_plan
from research.continue_comparison import CORE, SeriesPaths, add_series_arguments, predecessor, run, series_lock, series_paths


def run_queue(minutes: int, paths: SeriesPaths = CORE) -> None:
    minimum = 108 if paths.initial_policy is not None else 70
    require(minimum + (paths.initial_policy is not None) <= minutes <= 360,
            'Use a bounded comparison session with time for one campaign')
    deadline = time.monotonic() + minutes * 60
    source = paths.plan.read_bytes()
    sessions = [row['session'] for row in document(source)['arms']]
    load_plan(paths.plan, paths.digest, sessions[0])
    with series_lock():
        for index, session in enumerate(sessions):
            folder = paths.search / session
            audit = folder / 'verification.json'
            if audit.exists() and (folder / 'export-manifest.json').exists():
                predecessor(paths, session, wait_minutes=0)
                print('ALREADY_AUDITED', session, flush=True)
                continue
            require((index > 0 or paths.initial_policy is not None) and not folder.exists(),
                    'An existing or uninitialized first campaign must be reconciled separately')
            if deadline - time.monotonic() < minimum * 60:
                print('TIME_WINDOW_FINISHED', session, flush=True)
                return
            print('PREPARING', session, flush=True)
            run(session, wait_minutes=1, paths=paths)
        print('COMPARISON_SEARCH_COMPLETE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=int, required=True)
    add_series_arguments(parser)
    args = parser.parse_args()
    run_queue(args.minutes, series_paths(args))
