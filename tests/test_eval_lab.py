"""Offline fixtures only. These responses are not public model results."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval_lab import run


FIXTURE = {
    "qa": {"boundary": "end", "tests": [
        ["A", 9, 10, False], ["A", 20, 22, False], ["A", 18, 21, True],
        ["B", 10, 20, False], ["A", 1, 5, False],
    ]},
    "coding": {"rules": [
        {"domestic": True, "hold": False, "tier": "plus"},
        {"domestic": True, "hold": False, "subtotal_min": 5000},
        {"domestic": True, "hold": False, "nonprofit": True, "subtotal_min": 2500},
    ]},
    "data": {"net_cents": {"east": 6860, "west": 1638}, "events": 5},
}


def sample(rounds=1):
    trial = run.template(rounds)
    trial.update(model="fixture", settings="unit test")
    for rows in trial["trials"].values():
        for key, row in rows.items():
            row["answer"] = copy.deepcopy(FIXTURE[key])
    return trial


class EvalLabTests(unittest.TestCase):
    def test_templates_and_prompts(self):
        self.assertEqual(run.PROMPTS.keys(), run.GRADERS.keys())
        output = subprocess.check_output([sys.executable, "-I", "eval_lab/run.py", "template", "2"], cwd=ROOT)
        self.assertEqual(json.loads(output), run.template(2))
        with self.assertRaises(ValueError):
            run.grade(run.template(1))
        result = run.grade(sample())
        self.assertEqual((result["attempts"], result["passed"]), (3, 3))
        for field in ("repeat_tasks", "repeat_passed", "mean_seconds", "cost_per_success_usd"):
            self.assertIsNone(result[field])

    def test_repeat_and_cost_include_failures(self):
        trial = sample(2)
        trial["trials"]["2"]["qa"]["answer"] = None
        for rows in trial["trials"].values():
            for row in rows.values():
                row.update(cost_usd=0.10, seconds=2)
        trial["trials"]["2"]["qa"]["seconds"] = 8
        result = run.grade(trial)
        self.assertEqual(result["pass_rate"], 5 / 6)
        self.assertEqual(result["by_task"], {"qa": 1, "coding": 2, "data": 2})
        self.assertEqual((result["repeat_passed"], result["repeat_tasks"]), (2, 3))
        self.assertAlmostEqual(result["cost_per_success_usd"], 0.12)
        self.assertEqual(result["mean_seconds"], 3)
        trial["trials"]["2"]["data"].update(cost_usd=None, seconds=None)
        result = run.grade(trial)
        self.assertIsNone(result["cost_per_success_usd"])
        self.assertIsNone(result["mean_seconds"])

    def test_failed_answers_and_missing_rows(self):
        trial = sample()
        for row in trial["trials"]["1"].values():
            row.update(answer="malformed", cost_usd=1)
        result = run.grade(trial)
        self.assertEqual(result["passed"], 0)
        self.assertIsNone(result["cost_per_success_usd"])
        trial["trials"]["1"].pop("data")
        with self.assertRaises(ValueError):
            run.grade(trial)

    def test_bad_metrics_and_duplicate_trial(self):
        for invalid in (False, -1, "free", float("nan"), float("inf")):
            trial = sample()
            trial["trials"]["1"]["coding"]["cost_usd"] = invalid
            with self.assertRaises(ValueError):
                run.grade(trial)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            json.loads('{"trials": {"1": {}, "1": {}}}', object_pairs_hook=run.unique)

    def test_qa_requires_independent_valid_controls(self):
        qa = copy.deepcopy(FIXTURE["qa"])
        self.assertFalse(run.qa({**qa, "boundary": "start"}))
        self.assertFalse(run.qa({**qa, "tests": qa["tests"][:-1]}))
        qa["tests"][0][-1] = 0
        self.assertFalse(run.qa(qa))
        qa["tests"][0] = ["B", 2, 10, False]
        self.assertFalse(run.qa(qa))

    def test_rules_are_semantic_and_cover_inclusive_edges(self):
        answer = copy.deepcopy(FIXTURE["coding"])
        answer["rules"].reverse()
        self.assertTrue(run.coding(answer))
        answer["rules"][0]["subtotal_min"] += 1
        self.assertFalse(run.coding(answer))
        answer["rules"][0] = {"python": "raise Exception()"}
        self.assertFalse(run.coding(answer))

    def test_ledger_requires_net_totals_and_count(self):
        self.assertFalse(run.data({**FIXTURE["data"], "events": 6}))
        self.assertFalse(run.data({"events": 5, "net_cents": {"east": 6860, "west": 3038}}))
