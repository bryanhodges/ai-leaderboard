"""Offline checks for the fixed, final SWE-rebench task window."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import swerebench


def fixture():
    rows = ["<tr>" + "".join(f"<th>{h}</th>" for h in swerebench.HEADERS) + "</tr>"]
    for n, name in enumerate(swerebench.ROUTES, 1):
        rows.append(f"<tr><td>{n}</td><td>{name}</td><td><b>32.0%</b><span>± 1.04%</span></td>"
                    "<td>59.0%</td><td>$1.23</td><td>10,000</td></tr>")
    rows.append("<tr><td>11</td><td>Old Agent</td>" + "<td>N/A</td>" * 4 + "</tr>")
    return ("<h2>final SWE-rebench leaderboard update</h2>From 01/07/2026 To 01/11/2026 "
            "100 problems from 91 repositories<table>" + "".join(rows) +
            "</table><b>[2026-12-15]:</b>Added 100 tasks from July-October 2026. "
            "Each model was run 3 times.")


class TestSWERebench(unittest.TestCase):
    def setUp(self):
        self.page = fixture()
        self.raw = {"model_specs": {
            "neon": {"provider_id": "google/gemini-4-neon"},
            "opus": {"provider_id": "anthropic/claude-opus-5.5"},
            "newer": {"provider_id": "anthropic/claude-opus-5.6"},
            "v1": {"provider_id": "deepseek/deepseek-v4.1-flash-1017"},
            "v2": {"provider_id": "deepseek/deepseek-v4.1-flash-1214"},
        }}

    def snapshot(self, page):
        def fetch(url):
            self.assertEqual(url, "https://swe-rebench.com/")
            return page.encode("utf-8")

        return swerebench.snapshot(self.raw, fetch)

    def test_exact_route_only_and_no_mutation(self):
        before = deepcopy(self.raw)
        board = self.snapshot(self.page)
        self.assertEqual(self.raw, before)
        self.assertEqual((board["date"], board["tasks"], board["runs"]), ("2026-12-15", 100, 3))
        self.assertEqual(set(board["results"]), {"neon", "opus"})
        self.assertEqual(board["results"]["neon"], {
            "resolved": 32, "pass_at_3": 59, "cost_per_problem": 1.23, "effort": "high",
        })

    def test_rejects_duplicate_local_route(self):
        self.raw["model_specs"]["other"] = self.raw["model_specs"]["opus"]
        with self.assertRaisesRegex(ValueError, "Ambiguous provider"):
            self.snapshot(self.page)

    def test_wrong_window_or_cohort_and_invalid_measurements(self):
        for old, new in [
            ("01/07/2026", "01/06/2026"), ("2026-12-15", "2026-12-14"),
            ("100 problems", "90 problems"), ("3 times", "2 times"),
            ("[high] Model", "[high] Agent"), ("Gemini Gemini", "Unknown Gemini"),
            ("OpenAI GPT-6.3 Astra", "Gemini Gemini 4 Neon"),
            ("Pass@3 (%)", "Pass@5 (%)"), ("$1.23", "-$1.23"),
            ("59.0%", "102.0%"), ("32.0%", "60.0%"), ("32.0%", "NaN%"),
        ]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                self.snapshot(self.page.replace(old, new, 1))

    def test_rejects_truncated_cohort(self):
        page = self.page.split("<tr><td>10</td>")[0] + "</table>" + self.page.split("</table>")[1]
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.snapshot(page)


if __name__ == "__main__":
    unittest.main()
