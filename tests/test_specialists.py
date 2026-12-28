"""Offline Vals specialist fixtures, using the same columns as the public tables."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import specialists


def page(name, rows, day="2026-12-22"):
    dataset = {"@type": "Dataset", "url": specialists.BOARDS[name]["url"], "dateModified": day}
    fields = ["Harness", "Score"] if name == "webapps" else ["Accuracy"]
    header = "".join(f"<th>{field}</th>" for field in ["Model", *fields, "Cost / Test"])
    harness = "<td>OpenHands</td>" if name == "webapps" else ""
    body = "".join(f'<tr><th><a href="/models/{slug}">Model</a></th>'
                   f'{harness}<td>{score}</td><td>{cost}</td></tr>'
                   for slug, score, cost in rows)
    return (f'<script type="application/ld+json">{json.dumps(dataset)}</script>'
            f'<table aria-labelledby="benchmark-leaderboard-title"><tr>{header}</tr>{body}</table>').encode()


class TestSpecialists(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-21",
            "models": {k: {} for k in ("fable-5.1", "opus-4.7", "grok-4.7", "muse-spark-1.3", "amazon-ergo")},
            "sources": [{"id": "vals"}], "scores": {"vals_index": {"grok-4.7": 70}},
        }
        self.rows = [("anthropic_claude-fable-5-1", "72.41%", "$1.62"),
                     ("grok_grok-4.7", "18%", "$0.00")]

    def load(self, name, payload):
        url = specialists.BOARDS[name]["url"]
        return specialists.collect(self.raw, {url: payload}.__getitem__, name)

    def test_independent_boards_first_import_and_repeat(self):
        for name in ("webapps", "programbench", "excel"):
            data = page(name, self.rows)
            self.assertTrue(self.load(name, data))
            self.assertEqual(self.load(name, data), [])
            self.assertEqual(self.raw["scores"][name], {"fable-5.1": 72.41, "grok-4.7": 18})
            self.assertEqual(self.raw["task_costs"][name], {"fable-5.1": 1.62, "grok-4.7": 0})
            source = self.raw["sources"][-1]
            self.assertEqual((source["id"], source["metrics"], source["board_date"]), (name, [name], "2026-12-22"))
        self.assertEqual(len(self.raw["sources"]), 4)
        self.assertEqual(self.raw["scores"]["vals_index"], {"grok-4.7": 70})
        self.assertEqual(self.raw["read_on"], "2026-12-21")

    def test_exact_variants_missing_cost_and_latest_dated_ergo(self):
        data = page("programbench", [
            ("meta_muse_spark_1_3_max", "11%", "$1"),
            ("anthropic_claude-opus-4-7", "0.00%", "-"),
            ("amazon_ergo-1.0", "14%", "$4"),
            ("amazon_ergo-1.0-2026-12-05", "16%", "$2"),
            ("amazon_ergo-1.0-2026-12-11", "13%", "$3"),
        ])
        self.load("programbench", data)
        self.assertEqual(self.raw["scores"]["programbench"], {"opus-4.7": 0, "amazon-ergo": 13})
        self.assertEqual(self.raw["task_costs"]["programbench"], {"amazon-ergo": 3})

    def test_same_date_correction_and_older_snapshot(self):
        self.load("excel", page("excel", self.rows))
        self.assertTrue(self.load("excel", page("excel", self.rows).replace(b"$1.62", b"$1.44")))
        self.assertIn("older", self.load("excel", page("excel", self.rows, "2026-12-19"))[0])
        self.assertEqual(self.raw["task_costs"]["excel"]["fable-5.1"], 1.44)

    def test_partial_rows_or_schema_drift_leave_all_boards_untouched(self):
        data = page("webapps", self.rows)
        self.load("webapps", data)
        before = deepcopy(self.raw)
        for bad in [
            data.replace(b"OpenHands", b"Other"), data.replace(b"Score", b"Accuracy"),
            data.replace(b"72.41%", b"101%"), data.replace(b"$1.62", b"-"),
            data.replace(b"$1.62", b"-2.75"), data.replace(b"</table>", b""),
            data.replace(b"2026-12-22", b"2026-13-22"), page("webapps", self.rows[:1]),
            page("webapps", self.rows * 2), page("excel", self.rows),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.load("webapps", bad)
            self.assertEqual(self.raw, before)


if __name__ == "__main__":
    unittest.main()
