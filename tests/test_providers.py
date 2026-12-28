"""Exercise route identity, measurement semantics and failure isolation offline."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import providers


def response(model="org/a", **fields):
    endpoint = {"provider_name": "Host", "model_id": model, "uptime_last_1d": 99.125, **fields}
    return {"data": {"id": model, "endpoints": [endpoint]}}


class TestProviders(unittest.TestCase):
    def setUp(self):
        self.raw = {"read_on": "2026-12-25", "model_specs": {"a": {"provider_id": "org/a"}}}
        self.payload = response()

    def fetch(self, url):
        self.assertEqual(url, "https://openrouter.ai/api/v1/models/org/a/endpoints")
        return json.dumps(self.payload).encode()

    def test_medians_variant_routes_and_idempotence(self):
        self.payload = response(tag="host/fast", uptime_last_1d=0, uptime_last_30m=100,
                                latency_last_30m={"p50": 405.1, "p99": 950},
                                throughput_last_30m={"p50": 24, "p90": 60})
        routes = self.payload["data"]["endpoints"]
        routes.extend(response(tag="host", latency_last_30m=None)["data"]["endpoints"])
        providers.collect(self.raw, self.fetch, "2026-12-26")
        self.assertEqual(self.raw["read_on"], "2026-12-25")
        self.assertEqual(self.raw["provider_stats"]["a"], {
            "date": "2026-12-26",
            "routes": [
                {"provider": "Host", "uptime": 99.125, "latency_ms": None, "tokens_s": None},
                {"provider": "Host (host/fast)", "uptime": 0, "latency_ms": 405.1, "tokens_s": 24},
            ]})
        routes.reverse()
        self.assertEqual(providers.collect(self.raw, self.fetch, "2026-12-26"), [])
        with self.assertRaisesRegex(ValueError, "predates"):
            providers.collect(self.raw, self.fetch, "2026-12-25")

    def test_unavailable_distributions_are_unknown(self):
        self.payload = response(uptime_last_1d=None, uptime_last_5m=100, throughput_last_30m={"p90": 65})
        providers.collect(self.raw, self.fetch, "2026-12-25")
        row = self.raw["provider_stats"]["a"]["routes"][0]
        self.assertEqual(row, {"provider": "Host", "uptime": None, "latency_ms": None, "tokens_s": None})

    def test_independent_failures_keep_original_date(self):
        providers.collect(self.raw, self.fetch, "2026-12-25")
        original = deepcopy(self.raw["provider_stats"]["a"])
        self.raw["model_specs"].update(b={"provider_id": "org/b"}, c={"provider_id": "org/c"})

        def fetch(url):
            if url.endswith("org/a/endpoints"):
                raise TimeoutError("offline")
            if url.endswith("org/b/endpoints"):
                return b'{"data": "missing routes"}'
            return json.dumps(response("org/c")).encode()

        messages = providers.collect(self.raw, fetch, "2026-12-26")
        self.assertIn("1/3 models checked", messages[0])
        self.assertEqual(messages[1], "a: offline")
        self.assertIn("b: unmatched model", messages[2])
        snapshots = self.raw["provider_stats"]
        self.assertEqual(snapshots["a"], original)
        self.assertNotIn("b", snapshots)
        self.assertEqual(snapshots["c"]["date"], "2026-12-26")

    def test_unmatched_or_malformed_payload_cannot_replace_snapshot(self):
        providers.collect(self.raw, self.fetch, "2026-12-25")
        before = deepcopy(self.raw)
        duplicate = response()
        duplicate["data"]["endpoints"] *= 2
        for invalid in (None, [], response("org/a:free"), response(model_id="org/b"), duplicate,
                        response(provider_name=None), response(throughput_last_30m={"p50": -1}),
                        response(latency_last_30m=True), response(latency_last_30m={"p50": float("inf")}),
                        *(response(uptime_last_1d=v) for v in (-1, 101, False, "99", float("nan")))):
            with self.subTest(payload=invalid):
                self.payload = invalid
                with self.assertRaisesRegex(ValueError, "No provider snapshots"):
                    providers.collect(self.raw, self.fetch, "2026-12-26")
                self.assertEqual(self.raw, before)

    def test_invalid_paths_and_expired_run_never_start_a_fetch(self):
        def unexpected(_):
            self.fail("unexpected request")

        with patch.object(providers, "monotonic", side_effect=[0, 121]):
            with self.assertRaisesRegex(ValueError, "time budget exhausted"):
                providers.collect(self.raw, unexpected, "2026-12-25")
        for value in ("../foo", "org/a?query", "org/a/endpoints", "org/a%20"):
            self.raw["model_specs"]["a"]["provider_id"] = value
            with self.assertRaisesRegex(ValueError, "Invalid OpenRouter provider_id"):
                providers.collect(self.raw, unexpected, "2026-12-25")
        self.raw["model_specs"] = {k: {"provider_id": "org/a"} for k in ("a", "b")}
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            providers.collect(self.raw, unexpected, "2026-12-25")


if __name__ == "__main__":
    unittest.main()
