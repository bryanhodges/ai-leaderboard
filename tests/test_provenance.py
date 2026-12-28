"""Timestamps, quote identity, and atomic observation updates, without network access."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import livebench, openrouter, providers, rankings, specialists, vals
import benchmark_sources
import provenance
import test_livebench
from test_providers import response
from test_rankings import page as rankings_page
from test_specialists import page as specialist_page
from test_vals import page as vals_page

NOW = datetime(2026, 12, 24, 12, 15, 11, tzinfo=timezone.utc)


def snapshot():
    return {
        "read_on": "2026-12-24",
        "models": {"a": {"org": "Lab"}, "b": {"org": "Anthropic"}},
        "model_specs": {"a": {"provider_id": "lab/latest"}, "b": {"provider_id": "anthropic/b"}},
        "sources": [{"id": "openrouter_prices", "board_date": "2026-12-22",
                     "url": "https://benchlm.ai/hosts/openrouter"},
                    {"id": "anthropic_prices", "board_date": "2026-12-24",
                     "url": provenance.PRICE_URLS["Anthropic"]}],
        "price_sources": {"a": "OpenRouter", "b": "Anthropic"},
        "scores": {"price_in": {"a": 1, "b": 2}, "price_out": {"a": 3, "b": 4}},
    }


def collect_prices(raw, now=NOW):
    data = b'{"data":[{"id":"lab/latest","pricing":{"prompt":"0","completion":"0.000003"}}]}'
    fetch = provenance.RecordingFetch(lambda _: data, now)
    openrouter.collect(raw, fetch, now.date().isoformat())


class TestQuoteVerification(unittest.TestCase):
    def test_legacy_missing_checks_conflicting_release_and_stale(self):
        raw = snapshot()
        provenance.validate(raw)
        q = provenance.prices(raw)["a"]
        self.assertEqual(q["status"], "unverified")
        self.assertIsNone(q["observed_at"])
        self.assertIsNone(q["route"])
        self.assertEqual(q["source_url"], raw["sources"][0]["url"])
        raw["models"]["a"]["released"] = "2026-12-23"
        self.assertEqual(provenance.prices(raw)["a"]["status"], "conflict")
        collect_prices(raw)
        raw["read_on"] = "2027-02-07"  # 45 days
        self.assertEqual(provenance.prices(raw)["a"]["status"], "verified")
        raw["read_on"] = "2027-02-08"
        self.assertEqual(provenance.prices(raw)["a"]["status"], "stale")

    def test_zero_rate_is_a_verified_measurement_only_for_the_retrieved_route(self):
        raw = snapshot()
        collect_prices(raw)
        provenance.validate(raw)
        self.assertEqual(provenance.observation(raw, "price_in", "a")["value"], 0)
        self.assertIsNone(provenance.observation(raw, "price_in", "b"))
        quote = provenance.prices(raw)["a"]
        self.assertEqual(quote["status"], "verified")
        self.assertEqual(quote["observed_at"], "2026-12-24T12:15:11Z")
        self.assertEqual(quote["route"], "lab/latest")
        self.assertEqual(quote["config"], provenance.PRICE_CONFIG)
        self.assertEqual(quote["source_url"], openrouter.URL)
        self.assertEqual(provenance.prices(raw)["b"]["status"], "unverified")
        collect_prices(raw, NOW.replace(hour=15))
        self.assertEqual(provenance.prices(raw)["a"]["observed_at"], "2026-12-24T15:15:11Z")

    def test_price_receipts_reject_changed_values_routes_sources_and_times(self):
        raw = snapshot()
        collect_prices(raw)
        for field, bad in (("value", False), ("value", 2), ("source_model", "lab/latest:free"),
                           ("source_url", "https://benchlm.ai/hosts/openrouter"), ("source_id", "lb"),
                           ("config", "Subscription"), ("board_date", "2026-12-23"),
                           ("observed_at", "2026-12-24"), ("observed_at", "2026-12-24T12:15:10Z"),
                           ("observed_at", "2026-12-25T00:00:00Z")):
            with self.subTest(field=field, bad=bad):
                sample = deepcopy(raw)
                sample["observations"]["price_in"]["a"][field] = bad
                with self.assertRaises(ValueError):
                    provenance.validate(sample)
                self.assertIsNone(provenance.prices(sample)["a"]["observed_at"])
        raw["model_specs"]["a"]["provider_id"] = "lab/alias"
        with self.assertRaises(ValueError):
            provenance.validate(raw)
        self.assertIsNone(provenance.prices(raw)["a"]["route"])

    def test_manual_price_pair_needs_native_model_vendor_and_both_rates(self):
        raw = snapshot()
        raw["model_specs"]["b"]["native_id"] = "Model B"
        for metric in provenance.PRICE_METRICS:
            provenance.record(raw, provenance.RecordingFetch(None, NOW), metric, {"b": "Model B"},
                              "Standard rates per million tokens")
        provenance.validate(raw)
        self.assertEqual(provenance.prices(raw)["b"]["status"], "verified")
        raw["models"]["b"]["org"] = "Other"
        self.assertEqual(provenance.prices(raw)["b"]["status"], "unverified")
        raw["models"]["b"]["org"] = "Anthropic"
        del raw["observations"]["price_in"]
        with self.assertRaisesRegex(ValueError, "price pair"):
            provenance.validate(raw)


class TestBenchmarkObservations(unittest.TestCase):
    def test_terminal_receipt_cannot_relabel_model_harness_or_source(self):
        raw = {"read_on": "2026-12-24", "models": {"gpt-6.3-astra": {}, "opus-5.6": {}},
               "sources": [{"id": "tbench", "url": vals.TBENCH_URL, "board_date": "2026-12-20",
                            "metrics": ["tbench"]}], "scores": {"tbench": {}}}
        page = vals_page(vals.TBENCH_URL, [("openai_gpt-6.3-astra", "Mini-SWE-agent", "71.72%"),
                                         ("anthropic_claude-opus-5-6", "Mini-SWE-agent", "67.17%")])
        vals.collect(raw, provenance.RecordingFetch(lambda _: page, NOW), "tbench")
        provenance.validate(raw)
        for field, bad in (("source_model", "anthropic_claude-opus-5-6"),
                           ("source_model", "openai_gpt-6.3-astra-preview"),
                           ("config", "Terminal-Bench 4.1 · OpenHands"),
                           ("source_url", vals.VALS_URL), ("source_id", "vals")):
            with self.subTest(field=field, bad=bad):
                sample = deepcopy(raw)
                sample["observations"]["tbench"]["gpt-6.3-astra"][field] = bad
                if field in ("source_url", "source_id"):
                    sample["sources"][0][field.removeprefix("source_")] = bad
                with self.assertRaisesRegex(ValueError, "tbench"):
                    provenance.validate(sample)

    def test_manual_records_need_an_independent_model_and_variant_mapping(self):
        raw = {"read_on": "2026-12-24", "models": {"one": {}},
               "sources": [{"id": "aa", "url": "https://example.org/aa", "board_date": "2026-12-20",
                            "metrics": ["aa_index"]}], "scores": {"aa_index": {"one": 20}}}
        provenance.validate(raw)  # unchanged legacy scores are permitted
        provenance.record(raw, provenance.RecordingFetch(None, NOW), "aa_index", {"one": "Model One"}, "high")
        with self.assertRaisesRegex(ValueError, "aa_index"):
            provenance.validate(raw)
        pins = {("aa_index", "one"): ("aa", "https://example.org/aa", "Model One", "high")}
        with patch.dict(benchmark_sources.MANUAL_RECORDS, pins):
            provenance.validate(raw)
            raw["observations"]["aa_index"]["one"]["config"] = "low"
            with self.assertRaisesRegex(ValueError, "aa_index"):
                provenance.validate(raw)

    def test_livebench_aliases_and_idempotence(self):
        fixture = test_livebench.TestLiveBench()
        fixture.setUp()
        raw = fixture.raw
        raw["read_on"] = "2026-12-24"
        raw["sources"][0]["metrics"] = list(raw["scores"])
        fetch = provenance.RecordingFetch(fixture.pages.__getitem__, NOW)
        livebench.collect(raw, fetch)
        provenance.validate(raw)
        self.assertEqual(raw["observations"].keys(), raw["scores"].keys())
        for metric, values in raw["scores"].items():
            row = raw["observations"][metric]["opus-5.6"]
            self.assertEqual(row["source_model"], "claude-opus-5.6")
            self.assertEqual(row["value"], values["opus-5.6"])
            self.assertEqual(row["board_date"], "2026-12-16")
        before = deepcopy(raw)
        livebench.collect(raw, fetch)
        self.assertEqual(raw, before)
        for field, bad in (("source_model", "ergo-1.0"), ("source_model", "opus-5.6"),
                           ("config", "LiveBench 2.0 · seven-suite release 2026-12-15")):
            with self.subTest(field=field, bad=bad):
                sample = deepcopy(raw)
                sample["observations"]["lb_coding"]["opus-5.6"][field] = bad
                with self.assertRaisesRegex(ValueError, "lb_coding"):
                    provenance.validate(sample)
        raw["scores"]["lb_overall"]["opus-5.6"] += 1
        with self.assertRaisesRegex(ValueError, "lb_overall"):
            provenance.validate(raw)

    def test_capture_exact_run_harness_and_cost_while_ignoring_older_sources(self):
        raw = {"read_on": "2026-12-24", "models": {"amazon-ergo": {}}, "sources": [],
               "scores": {"tbench": {}}}
        slug = "amazon_ergo-1.0-2026-12-11"
        raw["sources"].append({"id": "tbench", "url": vals.TBENCH_URL, "board_date": "2026-12-20",
                               "metrics": ["tbench"]})
        terminal = vals_page(vals.TBENCH_URL, [(slug, "Mini-SWE-agent", "37%")])
        vals.collect(raw, provenance.RecordingFetch(lambda _: terminal, NOW), "tbench")
        data = specialist_page("webapps", [(slug, "40%", "$0"),
                                          ("amazon_ergo-1.0-2026-12-01", "30%", "$15")])
        specialists.collect(raw, provenance.RecordingFetch(lambda _: data, NOW), "webapps")
        provenance.validate(raw)
        self.assertIn("Mini-SWE-agent", raw["observations"]["tbench"]["amazon-ergo"]["config"])
        test = raw["observations"]["webapps_cost_per_test"]["amazon-ergo"]
        self.assertEqual(test["source_model"], slug)
        self.assertIn("OpenHands", test["config"])
        self.assertEqual(test["value"], 0)
        self.assertEqual(test["board_date"], "2026-12-22")
        for field, bad in (("source_model", "amazon_ergo-1.0"),
                           ("source_model", "amazon_ergo-1.0-2026-12-23"),
                           ("source_model", "amazon_ergo-1.0-2026-12-01"),
                           ("config", "Vibe Code Bench v1.1.1 · Other")):
            with self.subTest(field=field, bad=bad):
                sample = deepcopy(raw)
                sample["observations"]["webapps_cost_per_test"]["amazon-ergo"][field] = bad
                with self.assertRaisesRegex(ValueError, "webapps"):
                    provenance.validate(sample)
        earlier = data.replace(b"2026-12-22", b"2026-12-19")
        saved = deepcopy(raw)
        fetch = provenance.RecordingFetch(lambda _: earlier, NOW.replace(hour=19))
        specialists.collect(raw, fetch, "webapps")
        self.assertEqual(raw, saved)

    def test_top_ten_replacement_drops_previous_receipt(self):
        raw = snapshot()
        raw["sources"].append({"id": "openrouter", "url": rankings.URL, "board_date": "2026-12-22",
                               "metrics": ["openrouter_tokens_t"]})
        raw["scores"]["openrouter_tokens_t"] = {"b": 1}
        raw["openrouter_other"] = []
        raw["observations"] = {"openrouter_tokens_t": {"b": {}}}
        rankings.collect(raw, provenance.RecordingFetch(lambda _: rankings_page(), NOW))
        provenance.validate(raw)
        records = raw["observations"]["openrouter_tokens_t"]
        self.assertEqual(set(records), {"a"})
        self.assertEqual(records["a"]["source_model"], "lab/latest")
        self.assertEqual(records["a"]["value"], 2.5)

    def test_partial_provider_refresh_keeps_failed_models_original_timestamp(self):
        raw = snapshot()

        def fetch(url):
            if url.endswith("anthropic/b/endpoints"):
                if offline:
                    raise OSError("offline")
                return json.dumps(response("anthropic/b")).encode()
            return json.dumps(response("lab/latest")).encode()

        offline = False
        providers.collect(raw, provenance.RecordingFetch(fetch, NOW), "2026-12-24")
        offline = True
        providers.collect(raw, provenance.RecordingFetch(fetch, NOW.replace(day=25)), "2026-12-25")
        provenance.validate(raw)
        checks = raw["observations"]["provider_stats"]
        self.assertEqual(checks["a"]["observed_at"], "2026-12-25T12:15:11Z")
        self.assertEqual(checks["b"]["observed_at"], "2026-12-24T12:15:11Z")
        raw["provider_stats"]["a"]["routes"][0]["uptime"] = 42
        with self.assertRaises(ValueError):
            provenance.validate(raw)


if __name__ == "__main__":
    unittest.main()
