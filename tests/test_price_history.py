"""Price records are independent from the ranked-model history."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build


class TestDailyPrices(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-23", "edition_date": "2026-12-24",
            "models": {"a": {"name": "A", "org": "Lab", "open": False}},
            "arena_boards": {},
            "sources": [{"id": "openrouter_prices", "board_date": "2026-12-18"}],
            "scores": {"price_in": {"a": 0}, "price_out": {"a": 0.125}},
            "price_sources": {"a": "OpenRouter"},
        }

    def test_only_complete_pairs_including_free_rates(self):
        snapshot = build.price_snapshot(self.raw)
        self.assertEqual(snapshot, {"a": {
            "price_in": 0, "price_out": 0.125, "source": "OpenRouter", "source_date": "2026-12-18",
        }})
        self.raw["sources"].clear()
        self.assertIsNone(build.price_snapshot(self.raw)["a"]["source_date"])
        self.raw["scores"].pop("price_out")
        self.assertEqual(build.price_snapshot(self.raw), {})

    def test_same_day_replaces_all_prices_and_retention_counts_snapshots(self):
        first = build.daily_prices(self.raw, None)
        self.raw["read_on"] = "2026-12-26"
        self.raw["scores"]["price_in"]["a"] = 0.5
        second = build.daily_prices(self.raw, first)
        self.assertEqual(second["2026-12-23"]["a"]["price_in"], 0)
        self.assertEqual(second["2026-12-26"]["a"]["price_in"], 0.5)
        self.assertNotIn("2026-12-24", second)
        self.raw["scores"].clear()
        corrected = build.daily_prices(self.raw, second)
        self.assertEqual(corrected["2026-12-26"], {})
        with patch.object(build, "KEEP_DAYS", 2):
            self.raw["read_on"] = "2026-12-27"
            self.assertEqual(list(build.daily_prices(self.raw, corrected)), ["2026-12-26", "2026-12-27"])

    def test_price_only_build_preserves_legacy_ranks_and_uses_snapshot_date(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old = {"date": "2026-12-21", "id": "past", "model": "Past", "org": "Lab", "overall_rank": 16}
            (root / "history.json").write_text(json.dumps({"rows": [old]}), encoding="utf-8")
            (root / "raw.json").write_text(json.dumps(self.raw), encoding="utf-8")
            for _ in range(2):
                subprocess.run([sys.executable, "-I", str(ROOT / "build.py")], cwd=root,
                               check=True, stdout=subprocess.DEVNULL)
                history = json.loads((root / "history.json").read_text(encoding="utf-8"))
                self.assertEqual(history["rows"], [old])
                daily = next(m["value"] for m in history["meta"] if m["label"] == "Daily prices")
                self.assertEqual(daily, {"2026-12-23": build.price_snapshot(self.raw)})
                self.assertEqual((root / "history.json").read_bytes(), (root / "out/history.json").read_bytes())
