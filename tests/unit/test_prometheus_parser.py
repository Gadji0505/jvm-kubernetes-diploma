from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".tools/python"))
sys.path.insert(0, str(ROOT / "src/optimizer-engine"))
from jvm_optimizer.prometheus import ClientOptions, PrometheusDataError, PrometheusError, parse_result


def envelope(result, kind="vector", **extra):
    return {"status": "success", "data": {"resultType": kind, "result": result}, **extra}


class PrometheusParserTests(unittest.TestCase):
    def test_vector_and_empty_results_are_distinct_from_zero(self) -> None:
        result = parse_result(envelope([{"metric": {"pod": "target-1"}, "value": [1000, "0"]}]), "vector")
        self.assertEqual("target-1", result.series[0].label("pod"))
        self.assertEqual(0, result.series[0].samples[0].value)
        self.assertEqual((), parse_result(envelope([]), "vector").series)

    def test_matrix_preserves_timestamps_and_labels(self) -> None:
        result = parse_result(envelope([{"metric": {"pod": "target-1"}, "values": [[1, "-1"], [2, "3.5"]]}], "matrix"), "matrix")
        self.assertEqual((1, 2), tuple(s.timestamp for s in result.series[0].samples))
        self.assertEqual((-1, 3.5), tuple(s.value for s in result.series[0].samples))

    def test_nan_infinity_and_invalid_sample_types_fail_closed(self) -> None:
        for sample in ([1, "NaN"], [1, "+Inf"], [1, "-Inf"], [1, 3], [True, "1"], ["1", "1"], [1]):
            with self.subTest(sample=sample), self.assertRaises(PrometheusDataError):
                parse_result(envelope([{"metric": {}, "value": sample}]), "vector")

    def test_partial_result_warnings_are_rejected_by_default(self) -> None:
        payload = envelope([], warnings=["partial result"], infos=["query info"])
        with self.assertRaises(PrometheusDataError):
            parse_result(payload, "vector")
        allowed = parse_result(payload, "vector", reject_warnings=False)
        self.assertEqual(("partial result",), allowed.warnings)
        self.assertEqual(("query info",), allowed.infos)

    def test_error_envelopes_and_wrong_kinds(self) -> None:
        with self.assertRaises(PrometheusError):
            parse_result({"status": "error", "errorType": "execution"}, "vector")
        for payload in (envelope([], "scalar"), {"status": "success"}, envelope([{"metric": {"pod": 2}, "value": [1, "1"]}])):
            with self.assertRaises(PrometheusDataError):
                parse_result(payload, "vector")

    def test_native_histograms_require_explicit_projection(self) -> None:
        with self.assertRaises(PrometheusDataError):
            parse_result(envelope([{"metric": {}, "histogram": [1, {}]}]), "vector")

    def test_duplicate_series_and_unsorted_timestamps_rejected(self) -> None:
        series = {"metric": {"pod": "target"}, "value": [1, "1"]}
        with self.assertRaises(PrometheusDataError):
            parse_result(envelope([series, series]), "vector")
        for values in ([[2, "1"], [1, "1"]], [[1, "1"], [1, "2"]]):
            with self.assertRaises(PrometheusDataError):
                parse_result(envelope([{"metric": {}, "values": values}], "matrix"), "matrix")

    def test_client_options_validate_bounds(self) -> None:
        for kwargs in ({"attempts": 0}, {"request_timeout_s": 0}, {"backoff_s": -1}):
            with self.assertRaises(ValueError):
                ClientOptions(**kwargs)


if __name__ == "__main__":
    unittest.main()
