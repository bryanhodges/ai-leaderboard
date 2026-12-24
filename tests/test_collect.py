"""Offline regression tests for the refresh command and its publication boundary."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect


NOW = datetime(2026, 7, 2, 4, tzinfo=timezone.utc)  # 11 pm Central, July 1
CATALOG = b'{"data":[{"id":"lab/a","pricing":{"prompt":"0.000003","completion":"0.000007"}}]}'


class TestCollect(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "raw.json"
        raw = {
            "read_on": "2026-07-01", "edition_date": "2026-07-01", "edition": "Morning",
            "models": {"a": {"name": "A", "org": "Lab", "open": False}},
            "model_specs": {"a": {"provider_id": "lab/a", "inputs": ["text"], "features": [],
                                  "context_tokens": 1000, "checked": "2026-07-01"}},
            "scores": {"price_in": {"a": 1}, "price_out": {"a": 2}},
            "price_sources": {"a": "OpenRouter"}, "arena_boards": {}, "openrouter_other": [], "news": [],
            "sources": [{"id": "openrouter_prices", "name": "Prices", "status": "used", "metrics": [],
                         "url": collect.openrouter.URL, "board_date": "2026-07-01"}],
        }
        self.original = json.dumps(raw).encode()
        self.path.write_bytes(self.original)
        (self.root / "watchlist.json").write_bytes(b'{"items":[]}')
        (self.root / "history.json").write_bytes(b'{"rows":[]}')

    def refresh(self, names=("prices",), now=NOW, **kwargs):
        with redirect_stdout(StringIO()):
            return collect.refresh(self.root, names, now, download=lambda url: CATALOG, **kwargs)

    def test_preview_write_and_noop_across_utc_midnight(self):
        self.assertTrue(self.refresh())
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue(self.refresh(write=True))
        saved = json.loads(self.path.read_bytes())
        self.assertEqual(saved["scores"], {"price_in": {"a": 3}, "price_out": {"a": 7}})
        self.assertEqual(saved["read_on"], "2026-07-02")
        self.assertEqual(saved["sources"][0]["board_date"], "2026-07-02")
        self.assertEqual((saved["edition_date"], saved["edition"]), ("2026-07-01", "Afternoon"))
        with patch.object(Path, "replace") as replace:
            self.assertFalse(self.refresh(write=True))
            replace.assert_not_called()

    def test_second_feed_failure_or_invalid_result_never_publishes_first_feed(self):
        def incomplete(raw, download):
            raw["scores"]["price_out"].clear()
            return []

        for outcome, message in [(ValueError("offline"), "offline"), (incomplete, "price pairs")]:
            with self.subTest(message=message), patch.object(collect.vals, "collect", side_effect=outcome):
                with self.assertRaisesRegex(ValueError, message):
                    self.refresh(("prices", "vals"), write=True)
                self.assertEqual(self.path.read_bytes(), self.original)

    def test_reject_future_and_regressing_board_dates(self):
        def change_date(raw, download):
            raw["sources"][0]["board_date"] = day
            return []

        for day in ("2026-06-30", "2026-07-03"):
            with self.subTest(day=day), patch.object(collect.vals, "collect", change_date):
                with self.assertRaisesRegex(ValueError, "Unexpected date"):
                    self.refresh(("vals",), write=True)
                self.assertEqual(self.path.read_bytes(), self.original)

    def test_reject_clock_rollback_before_download(self):
        # At 04:00 UTC on July 1, only the edition date would roll back.
        with patch.object(collect.openrouter, "collect") as feed:
            with self.assertRaisesRegex(ValueError, "roll back"):
                self.refresh(now=NOW.replace(day=1), write=True)
            feed.assert_not_called()
        self.refresh(write=True)
        # After the refresh, July 1 at 16:00 UTC rolls back only the snapshot.
        with patch.object(collect.openrouter, "collect") as feed:
            with self.assertRaisesRegex(ValueError, "roll back"):
                self.refresh(now=NOW.replace(day=1, hour=16), write=True)
            feed.assert_not_called()

    def test_central_time_without_zoneinfo(self):
        with patch.object(collect, "ZoneInfo", side_effect=collect.ZoneInfoNotFoundError):
            for month, expected in [(1, 10), (7, 11)]:
                local = collect.central_time(NOW.replace(month=month, hour=16))
                self.assertEqual(local.hour, expected)

    def test_fetch_rejects_disallowed_hosts_and_redirects(self):
        with patch.object(collect, "build_opener") as opener:
            for url in ("http://openrouter.ai/", "https://openrouter.ai.example/", "https://other.example/"):
                with self.assertRaisesRegex(ValueError, "Unsupported"):
                    collect.fetch(url)
            opener.assert_not_called()

            def redirect(request, timeout):
                handler, = opener.call_args.args
                return handler.redirect_request(request, None, 302, "", {}, "https://other.example/")

            opener.return_value.open.side_effect = redirect
            with self.assertRaisesRegex(ValueError, "redirect"):
                collect.fetch(collect.openrouter.URL)


if __name__ == "__main__":
    unittest.main()
