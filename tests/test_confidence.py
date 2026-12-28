"""Confidence reflects distinct publishers and actual observations, even during an outage."""
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import build

TODAY = "2026-12-27"


def part(source, metric, weight, status="measured", day=TODAY):
    return {"metric": metric, "source": source, "default_weight": weight, "weight": weight,
            "status": status, "date": day}


class EvidenceRating(unittest.TestCase):
    def test_direct_weight_and_age_boundaries(self):
        for weight, oldest, level in ((80, "2026-11-27", "High"), (80, "2026-11-26", "Moderate"),
                                      (79, TODAY, "Moderate"), (60, TODAY, "Moderate"), (59, TODAY, "Limited")):
            with self.subTest(weight=weight, oldest=oldest):
                parts = [part("lb", "lb_overall", 30), part("aa", "aa_index", weight - 30, day=oldest),
                         part("vals", "vals_index", 100 - weight, "estimated", "2026-11-20")]
                self.assertEqual(build.evidence_rating(parts, TODAY), {
                    "level": level, "direct": weight, "publishers": ["aa", "lb"], "oldest": oldest})

    def test_multiple_suites_do_not_multiply_independent_publishers(self):
        for source, pairs in (
            ("vals", [("vals", "vals_index"), ("tbench", "tbench"), ("webapps", "webapps"),
                      ("programbench", "programbench"), ("excel", "excel")]),
            ("arc", [("arc", "arc_agi_2"), ("arc", "arc_agi_3")]),
            ("lb", [("lb", "lb_coding"), ("lb", "lb_browser")]),
        ):
            with self.subTest(source=source):
                parts = [part(sid, metric, 100 / len(pairs)) for sid, metric in pairs]
                self.assertEqual(build.evidence_rating(parts, TODAY), {
                    "level": "Limited", "direct": 100, "publishers": [source], "oldest": TODAY})

    def test_cutoff_estimates_and_unavailable_inputs_have_no_direct_support(self):
        parts = [part(source, metric, 20, status) for source, metric, status in (
            ("arena_webdev", "arena_webdev", "cutoff"), ("aa", "aa_index", "estimated"),
            ("lb", "lb_coding", "stale"), ("vals", "vals_index", "missing"), ("arc", "arc_agi_2", "unavailable"))]
        self.assertEqual(build.evidence_rating(parts, TODAY), {
            "level": "Limited", "direct": 0, "publishers": [], "oldest": None})

    def test_bulk_inherits_overall_measurements_and_prices_contribute_no_publisher(self):
        overall = {"confidence": {"level": "Moderate", "direct": 60,
                                  "publishers": ["aa", "lb"], "oldest": "2026-12-10"}}
        parts = [part(None, "overall", 45, "derived"), part("openrouter_prices", "cheap", 55)]
        self.assertEqual(build.evidence_rating(parts, TODAY, overall), {
            "level": "High", "direct": 82, "publishers": ["aa", "lb"], "oldest": "2026-12-10"})
        parts[1]["date"] = "2026-11-25"
        self.assertEqual(build.evidence_rating(parts, TODAY, overall), {
            "level": "Moderate", "direct": 82, "publishers": ["aa", "lb"], "oldest": "2026-11-25"})

    def test_price_cannot_qualify_a_model_even_when_it_is_the_only_active_input(self):
        raw = json.loads((ROOT / "raw.json").read_text(encoding="utf-8"))
        for metric in build.JOBS["qa"]["weights"]:
            if metric != "cheap":
                raw["scores"][metric] = {}
        self.assertTrue(raw["scores"]["price_in"])
        self.assertEqual(build.score(raw)["jobs"]["qa"], {})

    def test_livebench_outage_keeps_jobs_without_inflating_coverage(self):
        raw = json.loads((ROOT / "raw.json").read_text(encoding="utf-8"))
        expired = date.fromisoformat(raw["read_on"]) - timedelta(days=build.STALE_DAYS + 1)
        for source in raw["sources"]:
            if source["id"] == "lb":
                source["board_date"] = expired.isoformat()
            elif source["id"] in ("excel", "programbench", "webapps", "arena_webdev", "tbench"):
                source["board_date"] = raw["read_on"]
        raw["models"]["price-only"] = {"name": "Price only", "org": "Fixture", "open": False}
        raw["price_sources"]["price-only"] = "OpenRouter"
        for metric in ("price_in", "price_out"):
            raw["scores"][metric]["price-only"] = 1
        scored = build.score(raw)
        for job in ("qa", "data", "frontend", "agents"):
            rows = scored["jobs"][job]
            self.assertTrue(rows, job)
            self.assertNotIn("price-only", rows)
            weights = build.JOBS[job]["weights"]
            for model, (_, cover) in rows.items():
                with self.subTest(job=job, model=model):
                    breakdown = scored["job_breakdowns"][job][model]
                    expected = sum(w for metric, w in weights.items() if not metric.startswith("lb_")
                                   and model in raw["scores"]["price_in" if metric == "cheap" else metric])
                    self.assertAlmostEqual(cover, expected / sum(weights.values()))
                    self.assertEqual(breakdown["coverage"], round(100 * cover))
                    confidence = breakdown["confidence"]
                    self.assertEqual(confidence["direct"], breakdown["coverage"])
                    self.assertNotIn("lb", confidence["publishers"])
                    self.assertNotEqual(confidence["level"], "High")
                    for p in breakdown["parts"]:
                        if p["metric"].startswith("lb_"):
                            self.assertEqual(p["status"], "stale")
                            self.assertEqual(p["weight"], 0)


if __name__ == "__main__":
    unittest.main()
