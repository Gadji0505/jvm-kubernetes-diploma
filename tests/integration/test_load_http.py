from __future__ import annotations

import asyncio
import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".tools/python"))
sys.path.insert(0, str(ROOT / "src/optimizer-engine"))
sys.path.insert(0, str(ROOT / "src/load-generator"))
from aiohttp import web
from jvm_load.runner import RunnerOptions, run_load
from jvm_load.schedule import TrafficStage


class LoadHttpTests(unittest.IsolatedAsyncioTestCase):
    """Real loopback HTTP fault fixtures; these tests make no JVM efficacy claim."""

    async def asyncSetUp(self) -> None:
        self.temp_root = ROOT / "artifacts/test-runs"
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.directory = self.temp_root / str(uuid.uuid4())
        self.directory.mkdir(mode=0o777)
        self.active = 0
        self.peak = 0
        self.received = 0
        self.delay = 0.0
        self.status = 200
        self.body = b'{"ok":true}'

        async def handler(request: web.Request) -> web.Response:
            self.active += 1
            self.received += 1
            self.peak = max(self.active, self.peak)
            try:
                await asyncio.sleep(self.delay)
                return web.Response(status=self.status, body=self.body)
            finally:
                self.active -= 1

        app = web.Application()
        app.router.add_get("/work", handler)
        self.backend = web.AppRunner(app)
        await self.backend.setup()
        site = web.TCPSite(self.backend, "127.0.0.1", 0)
        await site.start()
        self.url = "http://127.0.0.1:" + str(self.backend.addresses[0][1])

    async def asyncTearDown(self) -> None:
        await self.backend.cleanup()
        if not self.directory.resolve().is_relative_to(self.temp_root.resolve()):
            raise RuntimeError("Scratch path escaped the project")
        shutil.rmtree(self.directory)

    async def test_real_http_arrivals_counters_and_complete_raw_log(self) -> None:
        path = self.directory / "requests.jsonl"
        _, summary = await run_load(self.url, [TrafficStage("steady", 0.4, 20, 20)],
                                    RunnerOptions(max_scheduler_lag_s=0.5), path, warmup_s=0)
        self.assertEqual(8, summary.scheduled)
        self.assertEqual(8, summary.succeeded)
        self.assertEqual(8, self.received)
        self.assertEqual(0, summary.failed + summary.dropped)
        self.assertGreater(summary.p99_ms, 0)
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual("header", records[0]["kind"])
        self.assertEqual("summary", records[-1]["kind"])
        self.assertEqual(8, sum(r["kind"] == "request" for r in records))

    async def test_open_loop_overload_drops_instead_of_waiting(self) -> None:
        self.delay = 0.08
        _, summary = await run_load(self.url, [TrafficStage("overload", 0.25, 200, 200)],
                                    RunnerOptions(concurrency=1, max_scheduler_lag_s=0.5),
                                    self.directory / "overload.jsonl", warmup_s=0)
        self.assertEqual(50, summary.scheduled)
        self.assertGreater(summary.dropped, 30)
        self.assertLessEqual(self.peak, 1)
        self.assertEqual(summary.scheduled, summary.started + summary.dropped)
        self.assertEqual(summary.started, summary.succeeded + summary.failed)
        self.assertLess(summary.completion_fraction, 0.2)

    async def test_timeout_and_http_errors_are_failed_arrivals(self) -> None:
        self.delay = 0.1
        _, summary = await run_load(self.url, [TrafficStage("timeout", 0.2, 10, 10)],
                                    RunnerOptions(timeout_s=0.02, max_scheduler_lag_s=0.5),
                                    self.directory / "timeout.jsonl", warmup_s=0)
        self.assertEqual(2, summary.failed)
        self.assertEqual(1, summary.error_fraction)
        self.delay, self.status = 0, 503
        _, failed = await run_load(self.url, [TrafficStage("errors", 0.2, 10, 10)],
                                   RunnerOptions(max_scheduler_lag_s=0.5), self.directory / "errors.jsonl", warmup_s=0)
        self.assertEqual(2, failed.failed)
        self.assertEqual(0, failed.succeeded)

    async def test_response_size_bound_and_warmup_separation(self) -> None:
        self.body = b"x" * 1024
        warmup, measured = await run_load(self.url, [TrafficStage("measure", 0.2, 10, 10)],
                                          RunnerOptions(max_response_bytes=128, max_scheduler_lag_s=0.5),
                                          self.directory / "size.jsonl", warmup_s=0.2)
        self.assertIsNotNone(warmup)
        self.assertEqual(2, warmup.failed)
        self.assertEqual(2, measured.failed)
        self.assertGreaterEqual(measured.started_at, warmup.drain_end_at)
        rows = [json.loads(s) for s in (self.directory / "size.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(4, sum(r.get("outcome") == "response_too_large" for r in rows))

    async def test_invalid_urls_and_existing_log_fail_before_sending(self) -> None:
        path = self.directory / "existing.jsonl"
        path.write_text("retain this evidence", encoding="utf-8")
        for url in ("file:///tmp/data", "http://name:secret@localhost", self.url + "/other"):
            with self.assertRaises(ValueError):
                await run_load(url, [TrafficStage("steady", 1, 1, 1)], RunnerOptions(), path, warmup_s=0)
        with self.assertRaises(FileExistsError):
            await run_load(self.url, [TrafficStage("steady", 1, 1, 1)], RunnerOptions(), path, warmup_s=0)
        self.assertEqual(0, self.received)
        self.assertEqual("retain this evidence", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
