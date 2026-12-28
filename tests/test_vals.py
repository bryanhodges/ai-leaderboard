"""Offline fixtures for the accessible tables published by Vals AI."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import vals


def page(url, rows, updated="2026-12-22"):
    dataset = {"@type": "Dataset", "url": url, "dateModified": updated}
    headers = ["Accuracy", "Cost / Test"] if url == vals.VALS_URL else ["Harness", "Score"]
    heading = "".join(f"<th>{name}</th>" for name in ["Model", *headers])
    body = "".join(
        f'<tr><th><a href="/models/{slug}">Name</a></th><td>{a}</td><td>{b}</td></tr>'
        for slug, a, b in rows
    )
    return (
        f'<script type="application/ld+json">{json.dumps([dataset])}</script>'
        '<table aria-labelledby="benchmark-leaderboard-title">'
        f"<thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table>"
        "<table><tr><td>Unrelated</td></tr></table>"
    ).encode()


class TestVals(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-21",
            "models": {k: {} for k in ("muse-wonder", "muse-wonder-full", "amazon-ergo", "mistral-large-4")},
            "sources": [
                {"id": "vals", "url": vals.VALS_URL, "board_date": "2026-12-21"},
                {"id": "tbench", "url": vals.TBENCH_URL, "board_date": "2026-12-21"},
            ],
            "scores": {
                "vals_index": {"muse-wonder": 56}, "vals_cost_per_test": {"muse-wonder": 2},
                "tbench": {"muse-wonder-full": 70},
            },
        }
        self.pages = {
            vals.VALS_URL: page(vals.VALS_URL, [
                ("meta_muse-wonder", "60.01%", "$0.00"),
                ("amazon_ergo-1.0-2026-12-11", "55.32%", "$3.14"),
                ("amazon_ergo-1.0-2026-12-05", "66%", "$1"),
                ("amazon_ergo-1.0", "77%", "$2"),
                ("mistralai_mistral-large-4-preview", "90%", "-"),
            ]),
            vals.TBENCH_URL: page(vals.TBENCH_URL, [
                ("meta_muse-wonder-full", "Mini-SWE-agent", "0%"),
            ]),
        }

    def test_exact_models_latest_run_and_repeat(self):
        self.assertEqual(len(vals.collect(self.raw, self.pages.__getitem__)), 2)
        self.assertEqual(self.raw["scores"], {
            "vals_index": {"muse-wonder": 60.01, "amazon-ergo": 55.32},
            "vals_cost_per_test": {"muse-wonder": 0, "amazon-ergo": 3.14},
            "tbench": {"muse-wonder-full": 0},
        })
        self.assertEqual(self.raw["read_on"], "2026-12-21")
        for source in self.raw["sources"]:
            self.assertEqual(source["board_date"], "2026-12-22")
        self.assertEqual(vals.collect(self.raw, self.pages.__getitem__), [])

    def test_older_date_is_skipped_same_date_corrections_are_allowed(self):
        self.raw["sources"][0]["board_date"] = "2026-12-23"
        self.raw["sources"][1]["board_date"] = "2026-12-22"
        messages = vals.collect(self.raw, self.pages.__getitem__)
        self.assertIn("older", messages[0])
        self.assertEqual(self.raw["sources"][0]["board_date"], "2026-12-23")
        self.assertEqual(self.raw["scores"]["vals_index"], {"muse-wonder": 56})
        self.assertEqual(self.raw["scores"]["tbench"], {"muse-wonder-full": 0})

    def test_lost_coverage_or_bad_page_does_not_partially_mutate(self):
        before = deepcopy(self.raw)
        terminal = self.pages[vals.TBENCH_URL]
        for old, new in [
            (b"muse-wonder-full", b"muse-wonder"),
            (b"Mini-SWE-agent", b"Different harness"),
            (b"0%", b"101%"),
            (b"Score", b"Other"),
            (b"/models/", b"/wrong/"),
            (b"2026-12-22", b"2026-13-22"),
            (b"terminal-bench-4-1", b"terminal-bench-5-0"),
            (b"</tbody></table>", b""),
        ]:
            with self.subTest(old=old):
                self.pages[vals.TBENCH_URL] = terminal.replace(old, new)
                with self.assertRaises(ValueError):
                    vals.collect(self.raw, self.pages.__getitem__)
                self.assertEqual(self.raw, before)

    def test_terminal_and_index_can_succeed_independently(self):
        del self.pages[vals.TBENCH_URL]
        vals.collect(self.raw, self.pages.__getitem__, "vals")
        self.assertEqual(self.raw["scores"]["tbench"], {"muse-wonder-full": 70})
        self.assertEqual(self.raw["scores"]["vals_index"]["muse-wonder"], 60.01)

    def test_bad_cost_and_duplicate_run(self):
        index = self.pages[vals.VALS_URL]
        for invalid in (index.replace(b"$0.00", b"-"), index.replace(b"12-05", b"12-11")):
            self.pages[vals.VALS_URL] = invalid
            with self.assertRaises(ValueError):
                vals.collect(self.raw, self.pages.__getitem__)


if __name__ == "__main__":
    unittest.main()
