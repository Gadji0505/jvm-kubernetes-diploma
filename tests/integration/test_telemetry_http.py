from __future__ import annotations

import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in (".tools/python", "src/optimizer-engine", "src/load-generator"):
    sys.path.insert(0, str(ROOT / directory))
from aiohttp import web
from jvm_load.runner import LoadSummary
from jvm_optimizer.prometheus import PrometheusClient, range_grid
from jvm_optimizer.telemetry import MetricScope, PodIdentity, RuntimeWindow, TelemetryCollector, TelemetryError, WindowPolicy


class TelemetryHttpTests(unittest.IsolatedAsyncioTestCase):
    """Known protocol datasets validate aggregation; no synthetic JVM result claims."""

    async def asyncSetUp(self) -> None:
        self.pods = tuple(PodIdentity("target-" + str(i), f"00000000-0000-0000-0000-{i+1:012d}",
                                      "run-" + str(i), "containerd://" + str(i) * 64) for i in range(2))
        self.scope = MetricScope("research", "target", self.pods, 7)
        self.load = LoadSummary("measure", 1000, 1060, 1060.2, 1000, 1000, 1000, 0, 0, 100, 150,
                                1000 / 60, 1000 / 60, 0, 1, 4)
        self.runtime = RuntimeWindow(999, 1061, self.pods, self.pods, 0, 0)
        self.policy = WindowPolicy(step_s=30)
        self.mode = "normal"
        self.calls = []
        self.roles = TelemetryCollector(PrometheusClient("http://127.0.0.1"), self.policy).queries(self.scope)

        async def handler(request: web.Request) -> web.Response:
            expression = request.query["query"]
            self.calls.append(expression)
            if request.path.endswith("query_range"):
                role = next(k for k, q in self.roles.items() if q == expression)
                records = []
                for index, pod in enumerate(self.pods):
                    if self.mode == "missing_pod" and role == "memory" and index == 1:
                        continue
                    metric = {"pod": pod.name}
                    if role == "identity":
                        metric.update({"pod_uid": pod.uid, "jvm_run_id": pod.jvm_run_id, "instance": pod.name + ":8080"})
                        if self.mode == "wrong_uid":
                            metric["pod_uid"] = "different-uid"
                    values = []
                    offset = .123 if self.mode == "rounded_utc" else 0
                    for step, timestamp in enumerate((1000 + offset, 1030 + offset, 1060 + offset)):
                        if self.mode == "missing_step" and role == "memory" and index == 1 and step == 1:
                            continue
                        number = (0.2 if index == 0 else 0.3) if role == "cpu" else 0.1 if role == "throttle" else 1
                        if role == "memory":
                            number = ((100, 200, 100) if index == 0 else (200, 100, 300))[step] * 1024 ** 2
                        if role == "heap":
                            number = ((10, 20, 30) if index == 0 else (30, 20, 10))[step] * 1024 ** 2
                        if role.endswith("_age") and self.mode == "stale":
                            number = 99
                        if role == "throttle" and self.mode == "invalid_throttle":
                            number = 1.1
                        values.append([timestamp + (0.1 if self.mode == "unaligned" else 0), str(number)])
                    records.append({"metric": metric, "values": values})
                if self.mode == "duplicate_instance" and role == "identity":
                    records.append({"metric": {**records[0]["metric"], "instance": "duplicate:8080"}, "values": records[0]["values"]})
                data = {"resultType": "matrix", "result": records}
            else:
                records = []
                timestamp = 1060.123 if self.mode == "rounded_utc" else 1060
                for i, pod in enumerate(self.pods):
                    count = 0 if self.mode == "zero_gc" else (i + 1) * 10
                    if "_bucket" in expression:
                        for bound, proportion in (("0.01", 0.5), ("0.1", 1), ("+Inf", 1)):
                            value = count * proportion
                            if self.mode == "inconsistent_gc" and bound == "+Inf":
                                value += 1
                            records.append({"metric": {"pod": pod.name, "le": bound}, "value": [timestamp, str(value)]})
                    elif self.mode != "missing_gc":
                        records.append({"metric": {"pod": pod.name}, "value": [timestamp, str(count)]})
                data = {"resultType": "vector", "result": records}
            return web.json_response({"status": "success", "data": data})

        app = web.Application()
        app.router.add_get("/api/v1/query", handler)
        app.router.add_get("/api/v1/query_range", handler)
        self.backend = web.AppRunner(app)
        await self.backend.setup()
        await web.TCPSite(self.backend, "127.0.0.1", 0).start()
        self.url = "http://127.0.0.1:" + str(self.backend.addresses[0][1])

    async def asyncTearDown(self) -> None:
        await self.backend.cleanup()

    async def collect(self, runtime=None, load=None):
        async with PrometheusClient(self.url) as client:
            return await TelemetryCollector(client, self.policy).collect(self.scope, load or self.load, runtime or self.runtime)

    async def test_independent_aggregation_and_gc_quantile(self) -> None:
        report = await self.collect()
        value = report.measurement
        self.assertAlmostEqual(0.5, value.cpu_mean_cores)
        self.assertEqual(400, value.memory_peak_mib)  # max of cohort sums, not sum of separate peaks (500).
        self.assertEqual(40, value.heap_peak_mib)
        self.assertAlmostEqual(98.2, value.gc_pause_p99_ms)
        self.assertEqual(1, value.coverage_fraction)
        self.assertEqual(3, report.complete_steps)
        self.assertEqual(12, len(report.results))

    async def test_projected_query_boundaries_preserve_load_duration(self) -> None:
        from scripts.audit_prometheus_window import verify

        load = replace(self.load, started_at=999.9, offered_end_at=1059.9)
        async with PrometheusClient(self.url) as client:
            collector = TelemetryCollector(client, self.policy)
            report = await collector.collect(self.scope, load, self.runtime, query_window_utc=(1000, 1060))
            with self.assertRaisesRegex(TelemetryError, 'ordered UTC'):
                await collector.collect(self.scope, load, self.runtime, query_window_utc=(1060, 1000))
        self.assertEqual((999.9, 1059.9), (report.measurement.started_at, report.measurement.ended_at))
        self.assertEqual((1000, 1060), report.query_window_utc)
        self.assertEqual(3, report.complete_steps)
        import json
        verify(json.loads(json.dumps(asdict(report))), 30, .002, 15)

    async def test_projected_range_counts_rounded_endpoint(self) -> None:
        import json

        from scripts.audit_prometheus_window import verify

        self.mode = "rounded_utc"
        async with PrometheusClient(self.url) as client:
            collector = TelemetryCollector(client, self.policy)
            report = await collector.collect(self.scope, self.load, self.runtime,
                                             query_window_utc=(1000.12349, 1060.12301))
        self.assertEqual(3, report.expected_steps)
        self.assertEqual(3, report.complete_steps)
        verify(json.loads(json.dumps(asdict(report))), 30, .002, 15)

    def test_grid_replays_live_prometheus_response(self) -> None:
        import json

        receipt = ROOT / "docs/evidence/clock-offset-diagnostic/prometheus-millisecond-grid.json"
        cases = json.loads(receipt.read_bytes())["cases"]
        self.assertEqual(4, len(cases))
        for case in cases:
            first, interval, count = range_grid(float(case["start"]), float(case["end"]), float(case["step"]))
            timestamps = [timestamp for timestamp, _ in case["response"]["data"]["result"][0]["values"]]
            self.assertEqual(timestamps, [(first + i * interval) / 1000 for i in range(count)])

    async def test_missing_samples_reduce_common_coverage(self) -> None:
        self.mode = "missing_step"
        report = await self.collect()
        self.assertAlmostEqual(2 / 3, report.measurement.coverage_fraction)
        self.assertEqual(2, report.complete_steps)

    async def test_missing_entire_pod_and_stale_windows_are_not_zero(self) -> None:
        for mode in ("missing_pod", "stale", "wrong_uid", "duplicate_instance", "unaligned", "invalid_throttle"):
            self.mode = mode
            with self.subTest(mode=mode), self.assertRaises(TelemetryError):
                await self.collect()

    async def test_zero_gc_is_valid_only_with_observed_counters(self) -> None:
        self.mode = "zero_gc"
        self.assertEqual(0, (await self.collect()).measurement.gc_pause_p99_ms)
        self.assertFalse(any("_bucket" in q for q in self.calls))
        self.mode = "missing_gc"
        with self.assertRaises(TelemetryError):
            await self.collect()

    async def test_gc_distribution_totals_must_match_counters(self) -> None:
        self.mode = "inconsistent_gc"
        with self.assertRaises(TelemetryError):
            await self.collect()

    async def test_changed_runtime_and_missing_latency_block_before_queries(self) -> None:
        changed_pod = replace(self.pods[0], container_id="containerd://" + "f" * 64)
        changed = replace(self.runtime, after=(changed_pod, self.pods[1]))
        for runtime in (changed, replace(self.runtime, observed_after=1060)):
            with self.assertRaises(TelemetryError):
                await self.collect(runtime=runtime)
        with self.assertRaises(TelemetryError):
            await self.collect(load=replace(self.load, p95_ms=None))
        self.assertEqual([], self.calls)


if __name__ == "__main__":
    unittest.main()
