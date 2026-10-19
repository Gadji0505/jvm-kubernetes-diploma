"""Real kind/Prometheus/JVM functional acceptance; not a performance comparison."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/python'))
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
sys.path.insert(0, str(ROOT / 'src/load-generator'))
from jvm_load.runner import RunnerOptions, run_load
from jvm_load.schedule import TrafficStage
from jvm_optimizer.kubernetes import KubernetesClient, RuntimeReader, WorkloadRef
from jvm_optimizer.prometheus import PrometheusClient
from jvm_optimizer.telemetry import MetricScope, TelemetryCollector


async def verify(args: argparse.Namespace) -> None:
    ref = WorkloadRef('jvm-opt', 'jvm-platform-target', 'target',
                      'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target')
    run_id = uuid.uuid4().hex[:12]
    evidence_dir = ROOT / 'docs/evidence'
    raw = evidence_dir / f'phase-5-live-requests-{run_id}.jsonl'
    output = evidence_dir / f'phase-5-live-telemetry-{run_id}.json'
    report: dict[str, object] = {'status': 'STARTED', 'run_id': run_id,
        'scope': 'Functional real Kubernetes telemetry. kubectl service port-forward selects one backend; no algorithm comparison or cluster throughput claim.',
        'raw_requests': str(raw.relative_to(ROOT)), 'started_at': time.time()}
    try:
        async with KubernetesClient(args.kubernetes, allow_loopback_http=True) as kube, PrometheusClient(args.prometheus) as prom:
            reader = RuntimeReader(kube, ref)
            before = await reader.snapshot()
            report['before'] = asdict(before)
            for pod in before.pods:
                if pod.applied_resources is None or pod.applied_resources != pod.desired_resources:
                    raise AssertionError('Target container resources must be actually applied before acceptance')
            scope = MetricScope(ref.namespace, ref.container, before.identities, trial_id=1)
            collector = TelemetryCollector(prom)
            print('Real cohort verified: ' + ', '.join(p.identity.name for p in before.pods), flush=True)
            warmup, measured = await run_load(args.target, [TrafficStage('kubernetes-acceptance', args.duration, 20, 20,
                allocation_kib=4096, block_kib=64, cpu_iterations=50000)],
                RunnerOptions(concurrency=16, timeout_s=3, max_scheduler_lag_s=0.5), raw, warmup_s=args.warmup)
            report['warmup'], report['load'] = asdict(warmup) if warmup else None, asdict(measured)
            after = await reader.snapshot()
            report['after'] = asdict(after)
            runtime = before.window_to(after)
            # Wait only for actual scrape ingestion after traffic, never to alter historic samples.
            await asyncio.sleep(6)
            telemetry = await collector.collect(scope, measured, runtime)
            report['telemetry'] = asdict(telemetry)
            if telemetry.measurement.coverage_fraction != 1 or telemetry.measurement.max_staleness_s > 15:
                raise AssertionError('Actual cohort telemetry lacks complete fresh coverage')
            if measured.succeeded != measured.scheduled or measured.failed or measured.dropped:
                raise AssertionError('Functional acceptance requires every offered arrival to complete')
            if telemetry.measurement.cpu_mean_cores <= 0 or telemetry.measurement.heap_peak_mib <= 0:
                raise AssertionError('No actual CPU/heap observations')
            report['status'] = 'PASS'
            print(json.dumps({'status': 'PASS', 'measurement': asdict(telemetry.measurement),
                              'complete_steps': telemetry.complete_steps, 'expected_steps': telemetry.expected_steps}, indent=2), flush=True)
    except BaseException as exc:
        report['status'], report['error_type'], report['error'] = 'FAIL', type(exc).__name__, str(exc)
        raise
    finally:
        report['finished_at'] = time.time()
        with output.open('x', encoding='utf-8') as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
        print('Evidence: ' + str(output.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kubernetes', default='http://127.0.0.1:18001')
    parser.add_argument('--prometheus', default='http://127.0.0.1:19090')
    parser.add_argument('--target', default='http://127.0.0.1:18080')
    parser.add_argument('--duration', type=float, default=40)
    parser.add_argument('--warmup', type=float, default=35,
                        help='At least one 30-second CPU rate window for steady acceptance')
    asyncio.run(verify(parser.parse_args()))
