from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".tools/python"))
sys.path.insert(0, str(ROOT / "src/optimizer-engine"))
from aiohttp import web
from jvm_optimizer.prometheus import ClientOptions, PrometheusClient, PrometheusDataError, PrometheusError


class PrometheusHttpTests(unittest.IsolatedAsyncioTestCase):
    """Real HTTP protocol tests; a live Prometheus server is checked in infrastructure phase."""

    async def asyncSetUp(self) -> None:
        self.calls = 0
        self.mode = "success"
        self.queries = []

        async def handler(request: web.Request) -> web.Response:
            self.calls += 1
            self.queries.append(dict(request.query))
            if self.mode == "transient" and self.calls == 1:
                return web.Response(status=503, text="warming up")
            if self.mode == "rejected":
                return web.json_response({"status": "error", "errorType": "bad_data"}, status=422)
            if self.mode == "unavailable":
                return web.Response(status=503)
            if self.mode == "slow":
                await asyncio.sleep(0.2)
            if self.mode == "oversized":
                return web.Response(body=b"x" * 1024)
            if self.mode == "invalid_json":
                return web.Response(text="not JSON")
            if request.path.endswith("query_range"):
                result = {"resultType": "matrix", "result": [{"metric": {"pod": "target"}, "values": [[1000, "2"], [1005, "3"], [1010, "4"]]}]}
            else:
                result = {"resultType": "vector", "result": [{"metric": {"pod": "target"}, "value": [1000, "12.5"]}]}
            return web.json_response({"status": "success", "data": result})

        app = web.Application()
        app.router.add_get("/api/v1/query", handler)
        app.router.add_get("/api/v1/query_range", handler)
        self.backend = web.AppRunner(app)
        await self.backend.setup()
        await web.TCPSite(self.backend, "127.0.0.1", 0).start()
        self.url = "http://127.0.0.1:" + str(self.backend.addresses[0][1])

    async def asyncTearDown(self) -> None:
        await self.backend.cleanup()

    async def test_instant_range_and_query_parameters(self) -> None:
        async with PrometheusClient(self.url) as client:
            instant = await client.query('sum(metric{pod="target"})', at=1000)
            matrix = await client.query_range("metric", 1000, 1010, 5)
        self.assertEqual(12.5, instant.series[0].samples[0].value)
        self.assertEqual(3, len(matrix.series[0].samples))
        self.assertEqual('sum(metric{pod="target"})', self.queries[0]["query"])
        self.assertEqual("5", self.queries[1]["step"])

    async def test_transient_errors_retry_and_bad_queries_do_not(self) -> None:
        self.mode = "transient"
        async with PrometheusClient(self.url, ClientOptions(backoff_s=0)) as client:
            result = await client.query("up")
        self.assertEqual(2, self.calls)
        self.assertEqual(1, len(result.series))
        self.mode, self.calls = "rejected", 0
        async with PrometheusClient(self.url, ClientOptions(backoff_s=0)) as client:
            with self.assertRaises(PrometheusError):
                await client.query("bad query")
        self.assertEqual(1, self.calls)

    async def test_retry_budget_and_total_deadline(self) -> None:
        self.mode = "unavailable"
        async with PrometheusClient(self.url, ClientOptions(attempts=3, backoff_s=0)) as client:
            with self.assertRaises(PrometheusError):
                await client.query("up")
        self.assertEqual(3, self.calls)
        self.mode, self.calls = "slow", 0
        started = time.perf_counter()
        options = ClientOptions(request_timeout_s=1, total_timeout_s=0.05)
        async with PrometheusClient(self.url, options) as client:
            with self.assertRaises(PrometheusError):
                await client.query("up")
        self.assertLess(time.perf_counter() - started, 0.18)

    async def test_body_limits_and_invalid_json(self) -> None:
        for mode in ("oversized", "invalid_json"):
            self.mode = mode
            async with PrometheusClient(self.url, ClientOptions(max_response_bytes=128)) as client:
                with self.assertRaises(PrometheusDataError):
                    await client.query("up")

    async def test_lifecycle_and_range_budget_fail_before_request(self) -> None:
        client = PrometheusClient(self.url)
        with self.assertRaises(RuntimeError):
            await client.query("up")
        async with client:
            for start, end, step in ((1, 1, 1), (2, 1, 1), (1, 2, 0), (1, 1000000, 0.001)):
                with self.assertRaises(ValueError):
                    await client.query_range("up", start, end, step)
        self.assertEqual(0, self.calls)


if __name__ == "__main__":
    unittest.main()
