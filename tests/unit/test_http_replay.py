import io
import json
import unittest

from research.replay_http_traces import compare, replay


class HttpReplayTests(unittest.TestCase):
    def setUp(self):
        self.header = dict(kind="header", schema=1, warmup_s=160,
                           options=dict(seed=42, arrival_process="deterministic"),
                           stages=[dict(profile="CPU", cpu_iterations=2000000,
                                        duration_s=120, start_rps=250, end_rps=250)])
        self.event = dict(kind="request", sequence=0, phase="warmup", scheduled_at=1,
                          started_at=1.001, finished_at=1.006, latency_ms=6,
                          status=200, outcome="success")

    def read(self, *rows):
        replay(io.BytesIO(b"".join(json.dumps(x).encode() + b"\n" for x in (self.header, *rows))))

    def test_bad_workload(self):
        self.header["warmup_s"] = 159
        with self.assertRaisesRegex(ValueError, "workload"):
            self.read()

    def test_duplicate_or_wrong_phase(self):
        for row in (self.event, dict(self.event, phase="measure", sequence=1)):
            with self.assertRaisesRegex(ValueError, "phase or sequence"):
                self.read(self.event, row)

    def test_bad_spacing(self):
        with self.assertRaisesRegex(ValueError, "schedule"):
            self.read(self.event, dict(self.event, sequence=1, scheduled_at=1.005))

    def test_status_and_delay(self):
        for key, value, reason in (("status", 500, "outcome"), ("started_at", None, "drop"),
                                   ("latency_ms", 5, "latency"), ("latency_ms", float("nan"), "latency")):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, reason):
                self.read(dict(self.event, **{key: value}))

    def test_changed_summary(self):
        for key in ("p95_ms", "p99_ms", "failed", "dropped", "started", "succeeded", "scheduled"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "mismatch"):
                compare({"measure": {key: 1}}, {"measure": {key: 2}})
