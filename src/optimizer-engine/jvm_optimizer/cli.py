"""Runnable JSON-configured controller: offline check, new, resume and recovery."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import signal
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from pathlib import Path
from types import FrameType
from typing import Callable, Literal, Sequence, cast

from .campaign_schedule import BoundCampaign, load_plan
from .configuration import (CampaignConfiguration, DirectRunConfiguration, execution_configuration,
                            load_configuration, make_optimizer, validate_trial_budget)
from .controller import BaselineRejected, OnlineController, controller_binding
from .domain import finite, integer
from .journal import Journal
from .kubernetes import KubernetesClient
from .prometheus import PrometheusClient
from .runtime import EngineRuntime
from .telemetry import TelemetryCollector
from .trials import TrialLedger

Mode = Literal['check', 'new', 'resume', 'recover']


@dataclass(frozen=True, slots=True)
class Arguments:
    mode: Mode
    config: Path
    state_dir: Path | None
    api_server: str
    token_file: Path | None
    ca_file: Path | None
    allow_loopback_api: bool
    trials: int | None
    scales: tuple[float, ...] | None
    reset_failure_budget: bool
    campaign_plan: Path | None
    campaign_plan_sha256: str | None
    campaign_arm: str | None


class StopSignals:
    """Main-thread signal callbacks only set an asyncio event; no I/O in handlers."""
    def __init__(self, event: asyncio.Event) -> None:
        self.event, self.loop = event, asyncio.get_running_loop()
        self.previous: dict[int, signal.Handlers | Callable[[int, FrameType | None], object]] = {}

    def _stop(self, _number: int, _frame: FrameType | None) -> None:
        self.loop.call_soon_threadsafe(self.event.set)

    def __enter__(self) -> StopSignals:
        try:
            for number in (signal.SIGINT, signal.SIGTERM):
                previous = signal.getsignal(number)
                if previous is None:
                    raise RuntimeError('Cannot install a signal callback without a restorable handler')
                if isinstance(previous, int):
                    previous = signal.Handlers(previous)
                self.previous[number] = previous
                signal.signal(number, self._stop)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exception: object) -> None:
        for number, previous in self.previous.items():
            signal.signal(number, previous)
        self.previous.clear()


def _arguments(argv: Sequence[str] | None) -> Arguments:
    parser = argparse.ArgumentParser(description='Online JVM/Kubernetes optimization with durable recovery')
    parser.add_argument('mode', choices=('check', 'new', 'resume', 'recover'))
    parser.add_argument('config', type=Path)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--api-server', default='https://kubernetes.default.svc')
    parser.add_argument('--token-file', type=Path)
    parser.add_argument('--ca-file', type=Path)
    parser.add_argument('--allow-loopback-api', action='store_true', help='Credential-free localhost protocol tests only')
    parser.add_argument('--trials', type=int, help='Total recorded attempt budget, including calibration and interrupted attempts')
    parser.add_argument('--scales', type=float, nargs='+', help='Full arrival-scale schedule, including already-recorded prefix')
    parser.add_argument('--reset-failure-budget', action='store_true', help='Explicit durable reset and mandatory fresh calibration')
    parser.add_argument('--campaign-plan', type=Path, help='Pinned research schedule for the complete block')
    parser.add_argument('--campaign-plan-sha256')
    parser.add_argument('--campaign-arm', help='Research campaign session in the pinned schedule')
    raw = parser.parse_args(list(argv) if argv is not None else None)
    mode = cast(Mode, raw.mode)
    state = cast(Path | None, raw.state_dir)
    trials = cast(int | None, raw.trials)
    scales_raw = cast(list[float] | None, raw.scales)
    scales = tuple(scales_raw) if scales_raw is not None else None
    if mode != 'check' and state is None:
        parser.error('--state-dir is required for execution')
    if mode in ('check', 'recover') and (trials is not None or scales is not None):
        parser.error('check/recover do not accept a new trial schedule')
    if trials is not None:
        integer('total trial budget', trials)
    if scales is not None:
        for factor in scales:
            finite('arrival scale', factor, 1e-9)
        if trials is not None and trials != len(scales):
            parser.error('--trials must equal the length of --scales when both are supplied')
    proxy = cast(bool, raw.allow_loopback_api)
    token, ca = cast(Path | None, raw.token_file), cast(Path | None, raw.ca_file)
    if proxy and (token is not None or ca is not None):
        parser.error('Loopback API mode cannot carry credentials')
    if mode == 'check' and raw.reset_failure_budget:
        parser.error('An offline check cannot reset execution history')
    plan, plan_sha, arm = cast(Path | None, raw.campaign_plan), cast(str | None, raw.campaign_plan_sha256), cast(str | None, raw.campaign_arm)
    if any(value is not None for value in (plan, plan_sha, arm)):
        if plan is None or plan_sha is None or arm is None:
            parser.error('Campaign execution requires plan, plan SHA-256 and arm together')
        if trials is not None or scales is not None or raw.reset_failure_budget:
            parser.error('A pinned campaign does not accept schedule overrides or a failure-budget reset')
        if mode != 'check' and state is not None and state.resolve().name != arm:
            parser.error('Pinned campaign state directory must be named for the campaign arm')
    return Arguments(mode, cast(Path, raw.config), state, cast(str, raw.api_server), token, ca,
                     proxy, trials, scales, cast(bool, raw.reset_failure_budget), plan, plan_sha, arm)


def _campaign(args: Arguments, config: CampaignConfiguration) -> BoundCampaign | None:
    if args.campaign_plan is None or args.campaign_plan_sha256 is None or args.campaign_arm is None:
        return None
    campaign = load_plan(args.campaign_plan, args.campaign_plan_sha256, args.campaign_arm)
    campaign.validate_config(config)
    return campaign


def _verify_campaign_binding(operations: Journal, mode: Mode, campaign: BoundCampaign | None) -> None:
    starts = [event for event in operations.events if event.get('kind') == 'cli_session_started']
    if campaign is not None:
        campaign.verify_history(starts, allow_empty=mode == 'new')
    elif any(event.get('campaign') is not None for event in starts):
        raise ValueError('Campaign binding differs from the recorded execution history')


def _schedule(args: Arguments, operations: Journal, config: CampaignConfiguration,
              campaign: BoundCampaign | None) -> tuple[float, ...]:
    if args.mode == 'recover':
        return ()
    if campaign is not None:
        return campaign.scales
    if args.scales is not None:
        return args.scales
    if args.trials is not None:
        return (1.0,) * args.trials
    for event in reversed(operations.events):
        if event.get('kind') == 'cli_session_started' and event.get('mode') != 'recover':
            raw = event.get('schedule')
            if not isinstance(raw, list) or not raw:
                raise ValueError('Recorded CLI schedule is malformed')
            for value in cast(list[object], raw):
                finite('recorded arrival scale', value, 1e-9)
            return tuple(float(v) for v in cast(list[float], raw))
    return (1.0,) * (config.strategy.total_trials if isinstance(config, DirectRunConfiguration) else 10)


def _write_configuration(path: Path, config: CampaignConfiguration) -> None:
    with path.open('xb') as output:
        output.write(config.canonical_bytes + b'\n')
        output.flush()
        os.fsync(output.fileno())


async def execute(args: Arguments, document: CampaignConfiguration, stop: asyncio.Event,
                  campaign: BoundCampaign | None = None) -> dict[str, object]:
    if args.state_dir is None:
        raise ValueError('Execution requires an explicit state directory')
    config = execution_configuration(document)
    if args.trials is not None:
        validate_trial_budget(document, args.trials)
    if args.scales is not None:
        validate_trial_budget(document, len(args.scales))
    state = args.state_dir.resolve()
    snapshot, model_path, trial_path, operation_path = (state / name for name in ('configuration.json', 'model.jsonl', 'trials.jsonl', 'operations.jsonl'))
    if args.mode == 'new':
        if state.exists() and (not state.is_dir() or any(state.iterdir())):
            raise ValueError('new requires an empty state directory; existing history is never overwritten')
        state.mkdir(parents=True, exist_ok=True)
    else:
        saved = load_configuration(snapshot)
        if saved.canonical_bytes != document.canonical_bytes:
            raise ValueError('Configuration differs from the saved campaign policy')
        if trial_path.is_file() and not model_path.is_file():
            raise ValueError('Existing trial history lost its model journal; automatic replacement is forbidden')
    runtime = EngineRuntime.discover()
    token = args.token_file if args.token_file is not None else (None if args.allow_loopback_api else Path('/var/run/secrets/kubernetes.io/serviceaccount/token'))
    ca = args.ca_file if args.ca_file is not None else (None if args.allow_loopback_api else Path('/var/run/secrets/kubernetes.io/serviceaccount/ca.crt'))
    with ExitStack() as stack:
        operations = stack.enter_context(Journal(operation_path))
        _verify_campaign_binding(operations, args.mode, campaign)
        if args.mode == 'new':
            _write_configuration(snapshot, document)
        schedule = _schedule(args, operations, document, campaign)
        if schedule:
            validate_trial_budget(document, len(schedule))
        for factor in schedule:
            config.traffic.scaled(factor)
        model = stack.enter_context(make_optimizer(model_path, document))
        if trial_path.is_file():
            binding = TrialLedger.read_binding(trial_path)
        else:
            startup_kinds = {'cli_session_started', 'cli_session_finished', 'cli_session_error'}
            if (model.pending is not None or model.observations or model.failed_trials
                    or any(e.get('kind') not in startup_kinds for e in operations.events)):
                raise ValueError('Missing controller journal after attempted execution; recovery needs the original history')
            binding = None
        ledger = (stack.enter_context(TrialLedger(trial_path, binding, space=config.space, slo=config.slo,
                                                  policy=config.objective)) if binding is not None else None)
        if campaign is not None and ledger is not None:
            ledger.verify_model(model)
            proposals = [record.proposal for record in ledger.records]
            if ledger.pending is None and model.pending is not None:
                proposals.append(model.pending)
            campaign.verify_prefix(document, proposals)
        start_event: dict[str, object] = {'kind': 'cli_session_started', 'schema': 1, 'mode': args.mode,
            'at': time.time(), 'config_sha256': hashlib.sha256(document.canonical_bytes).hexdigest(),
            'runtime': asdict(runtime), 'schedule': list(schedule), 'reset_failure_budget': args.reset_failure_budget}
        if campaign is not None:
            start_event['campaign'] = campaign.binding()
        operations.append(start_event)
        try:
            async with KubernetesClient(args.api_server, config.kubernetes_options, token_file=token, ca_file=ca,
                                        allow_loopback_http=args.allow_loopback_api) as client, PrometheusClient(config.prometheus_url, config.prometheus_options) as prometheus:
                collector = TelemetryCollector(prometheus, config.window)
                if ledger is None:
                    binding = await controller_binding(client, config.workload, model, collector, config.service_url,
                        config.traffic, config.controller, traffic_service=config.service, engine_runtime=runtime)
                    ledger = stack.enter_context(TrialLedger(trial_path, binding, space=config.space,
                                                              slo=config.slo, policy=config.objective))
                controller = OnlineController(client, config.workload, model, ledger, operations, collector,
                    config.service_url, config.traffic, config.controller, state / 'requests',
                    traffic_service=config.service, engine_runtime=runtime)
                initial = len(ledger.records)
                await controller.run((), stop=stop, reset_failure_budget=args.reset_failure_budget)
                if args.mode != 'recover':
                    if len(ledger.records) > len(schedule):
                        raise ValueError('Total requested budget is below already-recorded attempts')
                    for record in ledger.records:
                        if record.proposal.context != config.traffic.context(schedule[record.proposal.trial_id - 1]):
                            raise ValueError('The supplied schedule rewrites an already-recorded load context')
                    await controller.run(schedule[len(ledger.records):], stop=stop)
                status = 'stopped' if stop.is_set() else 'recovered' if args.mode == 'recover' else 'complete'
                result: dict[str, object] = {'status': status, 'state_dir': str(state), 'total_attempts': len(ledger.records),
                    'new_attempts': len(ledger.records) - initial, 'observations': len(model.observations),
                    'failed_trials': len(model.failed_trials), 'pending_trial': model.pending.trial_id if model.pending is not None else None,
                    'runtime': asdict(runtime), 'at': time.time()}
                operations.append({'kind': 'cli_session_finished', **result})
                return result
        except BaseException as exc:
            operations.append({'kind': 'cli_session_error', 'at': time.time(), 'error_type': type(exc).__name__,
                               'pending_trial': model.pending.trial_id if model.pending is not None else None})
            raise


async def _run(args: Arguments, config: CampaignConfiguration, campaign: BoundCampaign | None) -> dict[str, object]:
    stop = asyncio.Event()
    with StopSignals(stop):
        return await execute(args, config, stop, campaign)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _arguments(argv)
        config = load_configuration(args.config)
        campaign = _campaign(args, config)
        if args.mode == 'check':
            result: dict[str, object] = {'status': 'configuration_valid', 'scope': 'offline_no_network_no_state',
                'config_sha256': hashlib.sha256(config.canonical_bytes).hexdigest(), 'runtime': asdict(EngineRuntime.discover())}
            if campaign is not None:
                result['campaign'] = campaign.binding()
        else:
            result = asyncio.run(_run(args, config, campaign))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True), flush=True)
        return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'error', 'error_type': type(exc).__name__, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 2
    except BaselineRejected as exc:
        print(json.dumps({'status': 'baseline_rejected', 'error': str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 3
    except Exception as exc:
        print(json.dumps({'status': 'error', 'error_type': type(exc).__name__, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
