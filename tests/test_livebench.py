"""Small offline LiveBench 2.0 release fixtures."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import livebench


HOME = livebench.URL
APP = HOME + "static/js/main.012abc.js"
DATA = HOME + "data/20261216/"
TABLE, COSTS, CATEGORIES = (DATA + name for name in ("table.csv", "cost.csv", "categories.json"))


class TestLiveBench(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-10",
            "sources": [{"id": "lb", "url": HOME, "board_date": "2026-11-06"}],
            "models": {"opus-5.6": {"open": False}, "amazon-ergo": {"open": False}},
            "scores": {name: {} for name in (*livebench.SUITES.values(), "lb_overall", "lb_cost_per_success")},
        }
        self.raw["scores"]["lb_overall"]["opus-5.6"] = 45
        columns = b"long_agentic,reasoning,coding,browser,data_analysis,research,design"
        self.pages = {
            HOME: b'<script defer src="./static/js/main.012abc.js"></script>',
            APP: (b'const versions=["20261106","20261216"];'
                  b'const models={"ergo-1.0":{displayName:"Ergo",openweight:!0}}'),
            CATEGORIES: (
                b'{"Long Agentic":["long_agentic"],"Reasoning":["reasoning"],"Coding":["coding"],'
                b'"Browser":["browser"],"Data Analysis":["data_analysis"],"Research":["research"],'
                b'"Design":["design"],"_overall_weights":{"Long Agentic":2,"Coding":1.5,"Design":1.5}}'
            ),
            TABLE: b"model," + columns + b"\nclaude-opus-5.6,80,70,60,50,40,30,20\nergo-1.0,50,50,50,0,50,50,50\n",
            COSTS: (b"model," + columns + b",nq_" + columns.replace(b",", b",nq_")
                    + b"\nergo-1.0,1,1,1,1,1,1,1,2,2,2,2,2,2,2\n"
                    + b"claude-opus-5.6,5,5,5,5,5,5,5,3,2,2,2,2,2,1\n"),
        }

    def test_weighted_scores_costs_and_open_weight_review(self):
        messages = livebench.collect(self.raw, self.pages.__getitem__)
        self.assertEqual(self.raw["read_on"], "2026-12-10")
        self.assertEqual(self.raw["sources"][0]["board_date"], "2026-12-16")
        self.assertEqual({k: v["opus-5.6"] for k, v in self.raw["scores"].items()}, {
            "lb_agentic": 80, "lb_reasoning": 70, "lb_coding": 60, "lb_browser": 50,
            "lb_data": 40, "lb_research": 30, "lb_design": 20,
            "lb_overall": 52.2, "lb_cost_per_success": 4.787,  # ($35 / 14 questions) / 52.22%
        })
        self.assertEqual(self.raw["scores"]["lb_browser"]["amazon-ergo"], 0)
        self.assertIn("amazon-ergo", " ".join(messages))
        self.assertFalse(self.raw["models"]["amazon-ergo"]["open"])

    def test_same_release_correction_ignores_untracked_variant_then_repeats_cleanly(self):
        self.raw["sources"][0]["board_date"] = "2026-12-16"
        for url in (TABLE, COSTS):
            self.pages[url] = self.pages[url].replace(b"ergo-1.0", b"ergo-1.0-other")
        messages = livebench.collect(self.raw, self.pages.__getitem__)
        self.assertIn("ergo-1.0-other", " ".join(messages))
        self.assertEqual(self.raw["scores"]["lb_overall"], {"opus-5.6": 52.2})
        before = deepcopy(self.raw)
        livebench.collect(self.raw, self.pages.__getitem__)
        self.assertEqual(self.raw, before)

    def test_old_release_is_skipped(self):
        self.raw["sources"][0]["board_date"] = "2026-12-17"
        before = deepcopy(self.raw)
        self.assertIn("older", livebench.collect(self.raw, self.pages.__getitem__)[0])
        self.assertEqual(self.raw, before)

    def test_ambiguous_variant_is_rejected(self):
        self.raw["models"]["ergo-1.0"] = {"open": False}
        before = deepcopy(self.raw)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            livebench.collect(self.raw, self.pages.__getitem__)
        self.assertEqual(self.raw, before)

    def test_partial_or_invalid_release_keeps_entire_snapshot(self):
        before = deepcopy(self.raw)
        for url, old, new in (
            (HOME, b"./static", b"https://example.org/static"),
            (APP, b"20261216", b"20261316"),
            (CATEGORIES, b'"Design":1.5', b'"Design":-1'),
            (CATEGORIES, b'"design"', b'"another_suite"'),
            (TABLE, b"coding", b"reasoning"),
            (TABLE, b"ergo-1.0", b"claude-opus-5.6"),
            (TABLE, b",50,0,", b",50,NaN,"),
            (TABLE, b",50,0,", b",50,101,"),
            (COSTS, b"ergo-1.0", b"other"),
            (COSTS, b",3,2,", b",0,2,"),
            (COSTS, b",3,2,", b",1.5,2,"),
            (COSTS, b",5,5,", b",inf,5,"),
        ):
            with self.subTest(url=url, new=new):
                pages = {**self.pages, url: self.pages[url].replace(old, new)}
                with self.assertRaises(ValueError):
                    livebench.collect(self.raw, pages.__getitem__)
                self.assertEqual(self.raw, before)

    def test_lost_coverage_or_colliding_aliases_block_the_release(self):
        before = deepcopy(self.raw)
        for replacement in (b"other", b"amazon-ergo"):
            pages = dict(self.pages)
            for url in (TABLE, COSTS):
                pages[url] = pages[url].replace(b"claude-opus-5.6", replacement)
            with self.assertRaises(ValueError):
                livebench.collect(self.raw, pages.__getitem__)
            self.assertEqual(self.raw, before)
