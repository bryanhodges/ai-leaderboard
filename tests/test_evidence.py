"""Score explanations must reconstruct the published scores without moving ranks."""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import build  # noqa: E402
import provenance


class ScoreEvidence(unittest.TestCase):
    def test_parts_reconstruct_every_model_and_job_score(self):
        raw = json.loads((REPO / "raw.json").read_text(encoding="utf-8"))
        scored = build.score(raw)
        for group, details in (("combined", "breakdowns"), ("jobs", "job_breakdowns")):
            for category, results in scored[group].items():
                self.assertEqual(results.keys(), scored[details][category].keys())
                for key, (score, support) in results.items():
                    with self.subTest(group=group, category=category, model=key):
                        explanation = scored[details][category][key]
                        parts = explanation["parts"]
                        self.assertAlmostEqual(sum(p["weight"] for p in parts), 100)
                        self.assertAlmostEqual(sum(p["contribution"] or 0 for p in parts), score)
                        measured = [p for p in parts if p["status"] in ("measured", "derived")]
                        self.assertEqual(explanation["coverage"], round(sum(p["default_weight"] for p in measured)))
                        if group == "jobs":
                            self.assertEqual(explanation["coverage"], round(support * 100))
                        else:
                            self.assertEqual(len(measured), support)
                        for part in parts:
                            if part["status"] in ("missing", "stale", "unavailable"):
                                self.assertEqual(part["weight"], 0)
                                self.assertIsNone(part["value"])
                                self.assertIsNone(part["contribution"])
                            else:
                                self.assertAlmostEqual(part["contribution"], part["value"] * part["weight"] / 100)

    def test_export_preserves_ties_and_explains_omissions_and_estimates(self):
        today = "2026-12-23"
        models = {k: {"name": k, "org": "Test", "open": False} for k in ("a", "b", "c", "d")}
        models["d"]["released"] = today
        all_scores = {"a": 100, "b": 100, "c": 80, "d": 70}
        scores = {m: all_scores for m in ("aa_index", "lb_overall", "vals_index", "lb_coding",
                                          "tbench", "lb_agentic", "lb_reasoning", "arc_agi_2", "hle")}
        sources = [{"id": m, "name": m, "board_date": "2026-09-01" if m == "hle" else "2026-12-20",
                    "metrics": [m]} for m in (*scores, "arena_text", "arena_webdev")]
        url = provenance.PRICE_URLS["OpenRouter"]
        sources.append({"id": "openrouter_prices", "name": "Prices", "board_date": today, "url": url})
        raw = {
            "read_on": today, "models": models, "sources": sources,
            "model_specs": {"a": {"provider_id": "test/a", "context_tokens": 8192,
                                  "inputs": ["text"], "features": ["Tools"], "checked": today}},
            "scores": {**scores, "arena_text": {"a": 1500, "b": 1500}, "arena_webdev": {"a": 1500, "b": 1500},
                       "price_in": {"a": 1, "b": 2}, "price_out": {"a": 2, "b": 4}},
            "price_sources": {"a": "OpenRouter", "b": "OpenRouter"},
            "arena_boards": {m: {"median": 1500, "cutoff": 1500, "impute": m == "arena_webdev"}
                             for m in ("arena_text", "arena_webdev")},
        }
        raw["model_specs"]["b"] = dict(raw["model_specs"]["a"], provider_id="test/b")
        raw["observations"] = {
            m: {k: {"source_id": "openrouter_prices", "source_url": url, "board_date": today,
                    "observed_at": today + "T12:00:00Z", "source_model": "test/" + k,
                    "value": v, "config": provenance.PRICE_CONFIG} for k, v in raw["scores"][m].items()}
            for m in provenance.PRICE_METRICS
        }
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td)
            (path / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            subprocess.run([sys.executable, "-I", str(REPO / "build.py")], cwd=td, check=True, capture_output=True)
            rows = json.loads((path / "out" / "models.json").read_text(encoding="utf-8"))["rows"]
            jobs = json.loads((path / "out" / "jobs.json").read_text(encoding="utf-8"))["rows"]

        self.assertEqual([(r["id"], r["overall"], r["overall_rank"]) for r in rows],
                         [("a", 100, 1), ("b", 100, 1), ("c", 80, 3), ("d", 70, 4)])
        self.assertEqual(rows[0]["specs"], raw["model_specs"]["a"])
        self.assertNotIn("specs", rows[2])
        by_model = {r["id"]: r["breakdowns"] for r in rows}
        by_job = {r["key"]: r["breakdown"] for r in jobs}

        def part(breakdown, metric):
            return next(p for p in breakdown["parts"] if p["metric"] == metric)

        c = by_model["c"]
        self.assertEqual(c["overall"]["coverage"], 85)
        self.assertEqual(part(c["overall"], "arena_text")["status"], "missing")
        self.assertAlmostEqual(part(c["overall"], "aa_index")["weight"], 100 * 30 / 85)
        self.assertEqual(part(c["reasoning"], "hle")["status"], "stale")
        self.assertEqual(part(c["reasoning"], "arc_agi_3")["status"], "unavailable")
        for key, status in (("c", "cutoff"), ("d", "estimated")):
            for breakdown in (by_model[key]["coding"], by_job["agents:" + key]):
                web = part(breakdown, "arena_webdev")
                self.assertEqual(web["status"], status)
                self.assertEqual(web["date"], "2026-12-20")
                self.assertIsNotNone(web["value"])
        bulk = by_job["bulk:a"]
        self.assertEqual(part(bulk, "overall")["status"], "derived")
        self.assertEqual(part(bulk, "cheap")["source"], "openrouter_prices")
        self.assertEqual(part(bulk, "cheap")["date"], today)
        self.assertEqual(part(by_job["bulk:b"], "cheap")["value"], 0)
        self.assertNotIn("qa:c", by_job)
        self.assertEqual(by_model["a"]["overall"]["tier"], "supported")
        self.assertIn("stability", by_model["a"]["overall"])
        raw.pop("observations")
        self.assertEqual(build.score(raw)["jobs"]["bulk"], {})
