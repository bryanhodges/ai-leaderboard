"""Validate optional observations independently of ranked benchmark coverage."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import validate_data as checks


class FieldValidationTests(unittest.TestCase):
    def test_provider_snapshots_are_independent_and_nullable(self):
        route = {"provider": "Lab", "uptime": 100, "latency_ms": None, "tokens_s": 0}
        stats = {"date": "2026-12-22", "routes": [route, {"provider": "Lab (lab/fast)", "uptime": None}]}
        raw = {"read_on": "2026-12-20", "model_specs": {"m": {}}, "provider_stats": {"m": stats}}
        checks.validate_provider_stats(raw)
        for change in ({"date": "2026-02-29"}, {"routes": []}, {"routes": [route, dict(route, provider=" LAB ")]}):
            with self.assertRaises(ValueError):
                checks.validate_provider_stats(dict(raw, provider_stats={"m": {**stats, **change}}))
        with self.assertRaises(ValueError):
            checks.validate_provider_stats(dict(raw, model_specs={}))
        for field, value in [("provider", " "), ("uptime", 101), ("uptime", -0.1),
                             ("latency_ms", -1), ("tokens_s", float("inf")), ("tokens_s", True)]:
            stats["routes"] = [{**route, field: value}]
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                checks.validate_provider_stats(raw)

    def test_task_costs_must_have_scores_and_allow_unavailable_or_zero(self):
        checks.validate_task_costs({"scores": {"aa_index": {"m": 70}}})
        for name in ("programbench", "webapps", "excel"):
            scores = {name: {"m": 80, "unpriced": 0}}
            checks.validate_task_costs({"scores": scores, "task_costs": {name: {"m": 0}}})
            for costs in ({}, {"unknown": {}}, {name: None}, {name: {"x": 1}}, {name: {"m": -0.5}},
                          {name: {"m": False}}, {name: {"m": float("nan")}}):
                with self.subTest(metric=name, costs=costs), self.assertRaisesRegex(ValueError, "task_costs"):
                    checks.validate_task_costs({"scores": scores, "task_costs": costs})

    def test_reference_results_and_provenance(self):
        swe = {"resolved": 78, "pass_at_3": 84, "cost_per_problem": 0, "effort": "high"}
        swt = {"success": 87.8, "coverage_gain": 70}
        ref = {"swe": {"title": "SWE", "date": "2026-12-15", "url": "https://swe-rebench.com/",
                       "tasks": 100, "runs": 3, "results": {"m": swe}},
               "swt": {"title": "SWT", "date": "2026-11-03", "url": "https://swtbench.com/",
                       "harness": "Claude Code", "results": {"m": swt}}}
        raw = {"read_on": "2026-12-16", "models": {"m": {}}, "references": ref}
        checks.validate_references(raw)
        for row, key, value in [
            (ref["swe"], "date", "2026-12-17"), (ref["swt"], "url", "http://example.com/"),
            (ref["swt"], "harness", ""), (ref["swe"], "runs", True), (ref["swe"], "tasks", 0),
            (ref["swt"], "results", {"other": swt}), (swe, "effort", None), (swe, "pass_at_3", 77),
            (swe, "cost_per_problem", -1), (swt, "success", 101), (swt, "coverage_gain", None),
        ]:
            with self.subTest(field=key), self.assertRaisesRegex(ValueError, "references"):
                previous, row[key] = row[key], value
                try:
                    checks.validate_references(raw)
                finally:
                    row[key] = previous
