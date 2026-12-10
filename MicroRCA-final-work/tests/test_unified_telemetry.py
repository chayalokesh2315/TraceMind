import unittest

import numpy as np

from microrca.unified_telemetry import UnifiedTelemetrySource


class FakeUnifiedSource(UnifiedTelemetrySource):
    def __init__(self):
        super().__init__("http://prom", "http://loki", "http://tempo",
                         ["frontend", "checkout", "payment"],
                         [["frontend", "checkout"]], step=10,
                         baseline_s=40, recent_s=20, settle_s=0)
        self.window_start = None

    def _json_get(self, base, path, params=None):
        params = params or {}
        if base == "http://prom":
            query = params["query"]
            start = float(params["start"])
            self.window_start = start
            val = 0.01 if "error_rate" in query else (120.0 if "duration" in query else 10.0)
            return {"status": "success", "data": {"result": [
                {"values": [[str(start + step * 10), str(val if step < 4 else val * 3)]
                            for step in range(6)]}
            ]}}
        if base == "http://loki":
            # A valid empty response is meaningful: no matching errors/warnings in this window.
            return {"status": "success", "data": {"result": []}}
        if base == "http://tempo" and path == "/api/search":
            return {"traces": [{"traceID": "trace-1"}]}
        if base == "http://tempo" and path == "/api/traces/trace-1":
            base = self.window_start
            def span(service, span_id, parent, start, end, code=1):
                return {"spanId": span_id, "parentSpanId": parent,
                        "startTimeUnixNano": str(int(start * 1e9)),
                        "endTimeUnixNano": str(int(end * 1e9)),
                        "status": {"code": code}}
            return {"batches": [
                {"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "checkout"}}]},
                 "scopeSpans": [{"spans": [span("checkout", "a", "", base + 45, base + 45.2)]}]},
                {"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "payment"}}]},
                 "scopeSpans": [{"spans": [{**span("payment", "b", "a", base + 45.01, base + 45.15, 2)}]}]}
            ]}
        raise AssertionError((base, path, params))


class UnifiedTelemetryTests(unittest.TestCase):
    def test_fetch_aligns_metrics_logs_traces_and_runtime_edges(self):
        source = FakeUnifiedSource()
        source.fetch = source.fetch  # explicit: keep the real adapter fetch path
        inc = source.fetch()
        self.assertEqual(inc["metrics"].shape, (6, 3, 3))
        self.assertEqual(inc["logs"].shape, (6, 3, 2))
        self.assertEqual(inc["traces"].shape, (6, 3, 2))
        self.assertEqual(inc["missing"], ["api"])
        self.assertEqual(inc["A"][0, 1], 1)
        self.assertEqual(inc["A"][1, 2], 1)  # observed checkout -> payment span relationship
        self.assertGreater(inc["traces"][:, 2, 1].max(), 0)
        self.assertTrue(source.status()["signals"]["logs"]["ok"])

    def test_missing_backends_are_reported_not_fabricated_as_available(self):
        source = FakeUnifiedSource()
        def broken(*args, **kwargs):
            raise RuntimeError("backend unavailable")
        source._json_get = broken
        inc = source.fetch()
        self.assertIn("metrics", inc["missing"])
        self.assertIn("logs", inc["missing"])
        self.assertIn("traces", inc["missing"])
        self.assertFalse(source.status()["signals"]["metrics"]["ok"])
        self.assertTrue(np.isfinite(inc["metrics"]).all())


if __name__ == "__main__":
    unittest.main()
