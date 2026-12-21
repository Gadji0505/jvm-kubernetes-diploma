"""Run the retained search plan and independent validation within one time window."""
from __future__ import annotations

import argparse
import json
import os
import time

from analysis.study_bundle import document
from analysis.warmup_statistics import require
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import load_configuration
from research.continue_comparison import SeriesPaths, add_series_arguments, predecessor, series_paths
from research.run_comparison_queue import run_queue
from research.run_core_validation import run as validate, saved_window


def search_complete(paths: SeriesPaths, arms: list[dict[str, str]]) -> bool:
    """A time boundary before a fresh campaign is resumable. Partial output is not."""
    for arm in arms:
        session = arm['session']
        folder = paths.search / session
        if not folder.exists():
            print('SESSION_TIME_WINDOW_FINISHED', session, flush=True)
            return False
        predecessor(paths, session, 0)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_series_arguments(parser)
    parser.add_argument('--minutes', type=int, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    require(109 <= args.minutes <= 480, 'Session duration must be between 109 and 480 minutes')
    paths = series_paths(args)
    arms = document(paths.plan.read_bytes())['arms']
    digest = paths.digest
    states = []
    for arm in arms:
        name = arm['session']
        bound = load_plan(paths.plan, digest, name)
        bound.validate_config(load_configuration(paths.plan.with_name(name + '.json')))
        folder = paths.search / name
        audited = (folder / 'verification.json').is_file() and (folder / 'export-manifest.json').is_file()
        if audited:
            predecessor(paths, name, 0)
        require(audited or not folder.exists(), 'Reconcile the existing incomplete campaign by its Job UID')
        states.append(dict(session=name, audited=audited))
    print(json.dumps(dict(plan_sha256=digest, campaigns=states, minutes=args.minutes)), flush=True)
    if args.check:
        return
    deadline = time.time() + args.minutes * 60
    # This applies only to the queue process and is released when it exits.
    kernel = None
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        if not kernel.SetThreadExecutionState(0x80000001):
            raise OSError('Unable to keep this measurement session awake')
    try:
        run_queue(min(args.minutes, 360), paths)
        if not search_complete(paths, arms):
            return
        validate(deadline, paths)
        for arm in arms:
            root = paths.validation / arm['session']
            selection = document((root / 'selection.json').read_bytes())
            for window in selection['windows']:
                folder = root / f"window-{window['window']}"
                if not (folder / 'execution/export-manifest.json').is_file():
                    print('SESSION_TIME_WINDOW_FINISHED', window['session'], flush=True)
                    return
                saved_window(folder / 'execution', window['session'], folder / 'plan.json',
                             window['plan_sha256'])
        print('SESSION_QUEUE_COMPLETE', flush=True)
    finally:
        if kernel is not None:
            kernel.SetThreadExecutionState(0x80000000)


if __name__ == '__main__':
    main()
