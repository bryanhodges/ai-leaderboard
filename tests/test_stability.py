"""Recomputed rank ranges and holdout errors on small, known leaderboards."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build
import stability


def fixture(boards):
    scores = {metric: values for metrics in boards.values() for metric, values in metrics.items()}
    keys = sorted({k for values in scores.values() for k in values})
    return {
        "read_on": "2026-12-27",
        "models": {k: {"name": k, "org": "Test", "open": False} for k in keys},
        "sources": [{"id": source, "metrics": list(metrics), "board_date": "2026-12-27"}
                    for source, metrics in boards.items()],
        "scores": scores,
        "arena_boards": {"arena_webdev": {"median": 1500, "cutoff": 1400, "impute": True}},
    }


def refit(raw):
    return build.score(raw, categories_only=True)


class Stability(unittest.TestCase):
    def test_omit_publisher_as_a_unit_and_distinguish_loss_of_eligibility(self):
        raw = fixture({
            "lb": {"lb_reasoning": {"a": 100, "b": 70}},
            "arc": {"arc_agi_2": {"a": 100, "b": 60}, "arc_agi_3": {"a": 100}},
            "hle": {"hle": {"a": 100, "b": 50}},
        })
        raw["sources"][-1]["board_date"] = "2026-09-17"
        result = stability.analyze(raw, build.score(raw), refit, publisher_fn=build.publisher)
        reasoning = result["reasoning"]
        self.assertEqual(reasoning["omissions"], [{"source": "arc", "ranked": 0}, {"source": "lb", "ranked": 1}])
        self.assertEqual(reasoning["models"], {
            "a": {"best": 1, "worst": 1, "eligible": 1, "total": 2},
            "b": {"best": 2, "worst": 2, "eligible": 0, "total": 2},
        })
        empty = {"trials": 0, "mae": None, "median": None, "moved3": 0}
        self.assertEqual(reasoning["holdout"], empty)
        self.assertEqual(result["overall"], {"omissions": [], "models": {}, "holdout": empty})

    def test_holdout_skips_tied_maxima_and_ineligible_models_and_counts_three_places(self):
        raw = fixture({
            "lb": {"lb_coding": {"a": 100, "b": 100, "c": 100, "d": 80, "e": 10}},
            "tbench": {"tbench": {"a": 100, "b": 100, "c": 100, "d": 100}},
        })
        baseline = build.score(raw)
        saved = copy.deepcopy((raw, baseline))
        result = stability.analyze(raw, baseline, refit, publisher_fn=build.publisher)
        coding = result["coding"]
        # Only d's LiveBench result can be hidden. Its composite rises from 90
        # to 100 and joins the three leaders, moving from fourth to first.
        self.assertEqual(coding["holdout"], {"trials": 1, "mae": 10, "median": 10, "moved3": 1})
        self.assertEqual(coding["omissions"], [{"source": "lb", "ranked": 4}, {"source": "vals", "ranked": 5}])
        self.assertEqual(coding["models"]["d"], {"best": 1, "worst": 4, "eligible": 2, "total": 2})
        repeated = stability.analyze(raw, baseline, refit, publisher_fn=build.publisher)
        self.assertEqual(json.dumps(result, allow_nan=False), json.dumps(repeated, allow_nan=False))
        self.assertEqual((raw, baseline), saved)

    def test_arena_is_omitted_but_never_masked_as_a_missing_top_list_entry(self):
        raw = fixture({
            "lb": {"lb_coding": {"a": 100, "b": 100}},
            "arena_webdev": {"arena_webdev": {"a": 1600, "b": 1500, "c": 1400}},
        })
        calls = []

        def observe(sample):
            calls.append(set(sample["scores"]))
            return refit(sample)

        coding = stability.analyze(raw, build.score(raw), observe, publisher_fn=build.publisher)["coding"]
        self.assertEqual(calls, [{"lb_coding"}, {"arena_webdev"}])
        self.assertEqual(coding["omissions"], [{"source": "arena", "ranked": 2}, {"source": "lb", "ranked": 3}])
        self.assertEqual(coding["holdout"]["trials"], 0)


if __name__ == "__main__":
    unittest.main()
