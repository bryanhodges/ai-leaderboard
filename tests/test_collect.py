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
        def incomplete(raw, download, name):
            raw["scores"]["price_out"].clear()
            return []

        for outcome, message in [(ValueError("offline"), "offline"), (incomplete, "price pairs")]:
            with self.subTest(message=message), patch.object(collect.vals, "collect", side_effect=outcome):
                with self.assertRaisesRegex(ValueError, message):
                    self.refresh(("prices", "vals"), write=True)
                self.assertEqual(self.path.read_bytes(), self.original)

    def test_keep_going_discards_partial_and_invalid_feeds(self):
        def partial(raw, download, name):
            raw["models"]["a"]["name"] = "discard"
            raise ValueError("missing row")

        def invalid(raw, download):
            raw["scores"]["price_in"]["a"] = -5
            return []

        with patch.object(collect.vals, "collect", partial), patch.object(collect.rankings, "collect", invalid):
            with self.assertRaisesRegex(ValueError, "No selected feed"):
                self.refresh(("vals", "rankings"), write=True, keep_going=True)
            self.assertEqual(self.path.read_bytes(), self.original)
            self.refresh(("vals", "prices", "rankings"), write=True, keep_going=True)
        result = json.loads(self.path.read_bytes())
        self.assertEqual(result["models"]["a"]["name"], "A")
        self.assertEqual(result["scores"]["price_in"]["a"], 3)

    def test_unexpected_parser_failure_isolated_but_interrupts_still_stop(self):
        with patch.object(collect.vals, "collect", side_effect=TypeError("changed upstream schema")):
            with self.assertRaises(TypeError):
                self.refresh(("vals", "prices"))
            self.assertTrue(self.refresh(("vals", "prices"), keep_going=True))
        with patch.object(collect.vals, "collect", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.refresh(("prices", "vals"), keep_going=True, write=True)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_provider_only_refresh_leaves_rank_date_alone(self):
        def populate(raw, download, today):
            raw["provider_stats"] = {"a": {"date": today, "routes": [
                {"provider": "Lab", "uptime": 90, "latency_ms": None, "tokens_s": None}]}}
            return []
        with patch.object(collect.providers, "collect", populate):
            self.refresh(("providers",), write=True)
        result = json.loads(self.path.read_bytes())
        self.assertEqual(result["read_on"], "2026-07-01")
        self.assertEqual(result["provider_stats"]["a"]["date"], "2026-07-02")

    def test_credentials_are_sent_only_to_openrouter_provider_endpoints(self):
        with patch.dict(collect.os.environ, {"OPENROUTER_API_KEY": "fixture"}), patch.object(collect, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"test"
            for url in (collect.vals.VALS_URL, collect.openrouter.URL, collect.rankings.URL):
                collect.fetch(url)
                self.assertFalse(opener.return_value.open.call_args.args[0].has_header("Authorization"))
            collect.fetch(collect.openrouter.URL + "/lab/model/endpoints")
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture")
            self.assertFalse(request.headers.get("Authorization"))

    def test_reject_future_and_regressing_board_dates(self):
        def change_date(raw, download, name):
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
