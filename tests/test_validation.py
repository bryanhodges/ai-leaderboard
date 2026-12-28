"""Offline preflight checks for the inputs maintained by the daily refresh."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import validate_data as checks


class TestRefresh(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-20", "edition_date": "2026-12-21",
            "models": {"a": {"name": "A", "org": "Lab", "open": False}},
            "scores": {"aa_index": {"a": 75}, "price_in": {"a": 1}, "price_out": {"a": 2}},
            "price_sources": {"a": "OpenRouter"}, "arena_boards": {}, "openrouter_other": [],
            "sources": [{"id": "aa", "name": "AA", "status": "used", "metrics": ["aa_index"],
                         "url": "https://example.com/aa", "board_date": "2026-12-20"},
                        {"id": "openrouter_prices", "name": "Prices", "status": "used", "metrics": [],
                         "url": "https://example.com/prices", "board_date": "2026-12-20"}],
            "news": [{"org": "Lab", "title": "New release", "kind": "launch", "detail": "Details",
                      "source_name": "Lab", "date": "2026-12-21", "url": "https://example.com/news"}],
            "model_specs": {"a": {"provider_id": "maker/a", "inputs": ["text"], "features": [],
                                  "context_tokens": 1000, "checked": "2026-12-22"}},
        }
        self.watch = {"items": [{"key": "b", "model": "B", "org": "Lab", "expected": "Next year",
                                 "expected_by": "", "model_key": "future", "status": "reported",
                                 "added": "2026-12-21", "basis": "A report", "source_name": "Site",
                                 "url": "https://example.com/watch"}]}
        self.history = {"rows": [{"date": "2026-12-19", "id": "retired", "model": "X", "org": "Lab"}]}

    def check(self):
        checks.validate_inputs(self.raw, self.watch, self.history)

    def test_news_and_spec_dates_can_advance_independently_of_scores(self):
        self.check()
        del self.raw["model_specs"]
        self.check()
        self.raw["sources"][0]["board_date"] = self.raw["edition_date"]
        with self.assertRaisesRegex(ValueError, "board_date"):
            self.check()

    def test_source_and_price_consistency(self):
        source = self.raw["sources"][0]
        self.raw["sources"].append(dict(source, id="other"))
        with self.assertRaisesRegex(ValueError, "already belongs"):
            self.check()
        self.raw["sources"] = [self.raw["sources"][1]]
        with self.assertRaisesRegex(ValueError, "no dated source"):
            self.check()
        self.raw["sources"].append(source)
        self.raw["scores"]["typo"] = {}
        with self.assertRaisesRegex(ValueError, "typo"):
            self.check()
        del self.raw["scores"]["typo"]
        self.raw["price_sources"]["a"] = "Unlisted"
        with self.assertRaisesRegex(ValueError, "missing dated price source"):
            self.check()
        self.raw["price_sources"].clear()
        with self.assertRaisesRegex(ValueError, "price_sources"):
            self.check()
        self.raw["scores"]["price_out"].clear()
        with self.assertRaisesRegex(ValueError, "price pairs"):
            self.check()

    def test_editorial_data_and_history(self):
        for item, key, value in [
            (self.raw["news"][0], "url", "https:///missing-host"),
            (self.raw["news"][0], "date", "2026-12-22"),
            (self.raw["news"][0], "kind", "rumor"),
            (self.watch["items"][0], "url", "http://example.com/"),
            (self.watch["items"][0], "status", "maybe"),
            (self.watch["items"][0], "basis", "  "),
            (self.history["rows"][0], "date", "2026-02-30"),
        ]:
            with self.subTest(key=key, value=value):
                original, item[key] = item[key], value
                with self.assertRaises(ValueError):
                    self.check()
                item[key] = original
        self.raw["news"].append(dict(self.raw["news"][0], title="NEW RELEASE "))
        with self.assertRaisesRegex(ValueError, "duplicate news"):
            self.check()

    def test_countdown_needs_a_maker_source_and_explicit_window(self):
        item = self.watch["items"][0]
        item.update(org="OpenAI", expected_by="2027-01-01", window_basis="Launch on January 1")
        for status in ("rumored", "reported"):
            item.update(status=status)
            with self.assertRaisesRegex(ValueError, "countdown"):
                self.check()
        item.update(status="confirmed")
        for host in ("example.com", "openai.com.example.com", "www.anthropic.com", "openai.com@example.com"):
            item.update(url=f"https://{host}/release")
            with self.assertRaises(ValueError):
                self.check()
        item.update(url="https://openai.com/release")
        self.check()
        for basis in (" ", None, 1):
            item.update(window_basis=basis)
            with self.assertRaisesRegex(ValueError, "window_basis"):
                self.check()
        item.update(expected_by="")
        self.check()

    def test_daily_prices_allow_legacy_history_retired_models_and_free_rates(self):
        self.history["meta"] = [{"label": "Days", "value": 1}]
        self.check()
        price = {"price_in": 0, "price_out": 0.15, "source": "Former provider"}
        self.history["meta"].append({"label": "Daily prices", "value": {
            "2026-12-18": {"retired": price},
            "2026-12-19": {"retired": dict(price, source_date=None)},
            "2026-12-20": {},
        }})
        self.check()

    def test_daily_prices_require_valid_snapshots_and_pairs(self):
        day = "2026-12-18"
        price = {"price_in": 1, "price_out": 0, "source": "Lab", "source_date": day}
        entry = {"label": "Daily prices", "value": {day: {"retired": price}}}
        self.history["meta"] = [entry]
        self.check()
        for field in ("price_in", "price_out"):
            for value in (None, True, "1", -1, float("nan"), float("inf")):
                with self.subTest(field=field, value=value):
                    invalid = dict(price)
                    if value is None:
                        del invalid[field]
                    else:
                        invalid[field] = value
                    entry["value"] = {day: {"retired": invalid}}
                    with self.assertRaisesRegex(ValueError, field):
                        self.check()
        for value in (None, [], {"2026-02-30": {}}, {"2026-12-21": {}}, {day: []},
                      {day: {"": price}}, {day: {"retired": None}},
                      {day: {"retired": dict(price, source="")}},
                      {day: {"retired": dict(price, source_date="")}},
                      {day: {"retired": dict(price, source_date="2026-12-19")}}):
            with self.subTest(value=value):
                entry["value"] = value
                with self.assertRaisesRegex(ValueError, "Daily prices"):
                    self.check()
        entry["value"] = {}
        self.history["meta"].append(entry)
        with self.assertRaisesRegex(ValueError, "Daily prices"):
            self.check()

    def test_specs_require_valid_types_and_known_models(self):
        spec = self.raw["model_specs"]["a"]
        for key, value in [("context_tokens", True), ("inputs", "text"), ("features", [7]),
                           ("checked", "2026-25-01"), ("provider_id", "/model")]:
            with self.subTest(key=key):
                self.raw["model_specs"]["a"] = {**spec, key: value}
                with self.assertRaisesRegex(ValueError, key):
                    self.check()
        self.raw["model_specs"] = {"unknown": spec}
        with self.assertRaisesRegex(ValueError, "known model"):
            self.check()

    def test_strict_json_and_build_timestamp(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "models.json"
            for value in ('{"x": 1, "x": 2}', '{"x": NaN}', '{"x": 1e999}'):
                path.write_text(value, encoding="utf-8")
                with self.assertRaises(ValueError):
                    checks.read_json(path)

            def snapshot(built, score):
                path.write_text(json.dumps({"meta": [{"label": "Built", "value": built}],
                                            "rows": [{"score": score}]}), encoding="utf-8")
                return checks.comparable(path)

            self.assertEqual(snapshot("yesterday", 1), snapshot("today", 1))
            self.assertNotEqual(snapshot("yesterday", 1), snapshot("today", 2))
