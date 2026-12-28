"""Offline tests of the OpenRouter price feed and its update boundary."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import openrouter


class TestOpenRouter(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-21",
            "sources": [{"id": "openrouter_prices", "board_date": "2026-12-14",
                         "name": "OpenRouter via BenchLM", "url": "https://benchlm.ai/hosts/openrouter",
                         "note": "Old prices", "used_for": "Cost calculator"}],
            "model_specs": {"a": {"provider_id": "org/base"}, "b": {"provider_id": "org/mini"},
                            "c": {"provider_id": "org/direct"}},
            "price_sources": {"a": "OpenRouter", "b": "OpenRouter", "c": "Anthropic"},
            "scores": {"price_in": {"a": 1, "b": 0.3, "c": 2}, "price_out": {"a": 2, "b": 3, "c": 8}},
        }
        self.catalog = {"data": [
            {"id": "org/base", "pricing": {"prompt": "0.000001425", "completion": "4.275e-6",
                                           "input_cache_read": "0"}},
            {"id": "org/mini", "pricing": {"prompt": "0", "completion": "0.00000002475"}},
            {"id": "org/direct", "pricing": {"prompt": "-1", "completion": "-1"}},
        ]}

    def fetch(self, url):
        self.assertEqual(url, "https://openrouter.ai/api/v1/models")
        return json.dumps(self.catalog).encode()

    def test_newly_assigned_route_needs_no_placeholder_prices(self):
        for metric in ("price_in", "price_out"):
            del self.raw["scores"][metric]["b"]
        openrouter.collect(self.raw, self.fetch, "2026-12-22")
        self.assertEqual(self.raw["scores"]["price_in"]["b"], 0)
        self.assertEqual(self.raw["scores"]["price_out"]["b"], 0.02475)

    def test_prices_and_provenance_only(self):
        messages = openrouter.collect(self.raw, self.fetch, "2026-12-22")
        self.assertTrue(messages)
        self.assertEqual(self.raw["scores"]["price_in"], {"a": 1.425, "b": 0, "c": 2})
        self.assertEqual(self.raw["scores"]["price_out"], {"a": 4.275, "b": 0.02475, "c": 8})
        self.assertEqual(self.raw["read_on"], "2026-12-21")
        source = self.raw["sources"][0]
        self.assertEqual(source["board_date"], "2026-12-22")
        self.assertEqual(source["url"], openrouter.URL)
        self.assertEqual(source["used_for"], "Cost calculator")
        self.assertNotIn("BenchLM", source["name"])
        self.assertIn("retrieved", source["note"])

    def test_repeat_check_same_day_correction_and_date_only_update(self):
        openrouter.collect(self.raw, self.fetch, "2026-12-22")
        before = deepcopy(self.raw)
        self.assertEqual(openrouter.collect(self.raw, self.fetch, "2026-12-22"), [])
        self.assertEqual(self.raw, before)
        self.catalog["data"][0]["pricing"]["prompt"] = "0.000003"
        self.assertTrue(openrouter.collect(self.raw, self.fetch, "2026-12-22"))
        self.assertEqual(self.raw["scores"]["price_in"]["a"], 3)
        self.assertTrue(openrouter.collect(self.raw, self.fetch, "2026-12-23"))
        self.assertEqual(self.raw["sources"][0]["board_date"], "2026-12-23")
        self.assert_rejected("2026-12-22")

    def assert_rejected(self, today="2026-12-22"):
        before = deepcopy(self.raw)
        with self.assertRaises(ValueError):
            openrouter.collect(self.raw, self.fetch, today)
        self.assertEqual(self.raw, before)

    def test_bad_quotes_never_publish_partial_updates(self):
        for field in ("prompt", "completion"):
            for value in (None, False, "-1", "-0.1", "NaN", "Infinity", "1e999", "1e-999", "bad"):
                with self.subTest(field=field, value=value):
                    self.catalog["data"][1]["pricing"] = {"prompt": "0", "completion": "0", field: value}
                    self.assert_rejected()
        self.catalog["data"][1].pop("pricing")
        self.assert_rejected()

    def test_exact_unique_routes_required(self):
        row = self.catalog["data"][1]
        self.catalog["data"].append(row)
        self.assert_rejected()
        self.catalog["data"].pop()
        row.update(id="org/mini:free", name="org/mini", canonical_slug="org/mini")
        self.assert_rejected()
        row["id"] = "org/mini"
        self.raw["model_specs"]["b"]["provider_id"] = "org/base"
        self.assert_rejected()
        self.raw["model_specs"]["b"].clear()
        self.assert_rejected()

    def test_invalid_catalog(self):
        for catalog in (None, [], {}, {"data": {}}, {"data": []}, {"data": [{}]}):
            with self.subTest(catalog=catalog):
                self.catalog = catalog
                self.assert_rejected()
        with self.assertRaisesRegex(ValueError, "Duplicate field"):
            openrouter.collect(self.raw, lambda _: b'{"data":[],"data":[]}', "2026-12-22")


if __name__ == "__main__":
    unittest.main()
