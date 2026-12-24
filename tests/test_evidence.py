"""Score explanations must reconstruct the published scores without moving ranks."""
import json
import math
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import build  # noqa: E402


class ScoreEvidence(unittest.TestCase):
    def test_parts_reconstruct_every_model_and_job_score(self):
        raw = json.loads((REPO / "raw.json").read_text(encoding="utf-8"))
        scored = build.score(raw)
        # Categories also explain models that aren't ranked yet; jobs list ranked models only.
        for group, details in (("measured", "breakdowns"), ("jobs", "job_breakdowns")):
            for category, results in scored[group].items():
                self.assertEqual(results.keys(), scored[details][category].keys())
                for key, result in results.items():
                    with self.subTest(group=group, category=category, model=key):
                        explanation = scored[details][category][key]
                        parts = explanation["parts"]
                        self.assertAlmostEqual(sum(p["weight"] for p in parts), 100, places=5)
                        self.assertAlmostEqual(sum(p["contribution"] or 0 for p in parts), result["score"], places=6)
                        self.assertAlmostEqual(sum(p["default_weight"] for p in parts), 100, places=5)
                        measured = [p for p in parts if p["status"] in ("measured", "derived")]
                        gaps = [p for p in parts if p["status"] == "missing"]
                        self.assertEqual(len(measured), result["n"])
                        self.assertEqual({p["metric"] for p in gaps}, set(result["missing"]))
                        self.assertEqual(explanation["coverage"], round(100 * result["cover"]))
                        self.assertAlmostEqual(sum(p["default_weight"] for p in measured), 100 * result["cover"], places=5)
                        self.assertEqual(explanation["ranked"], result["ranked"])
                        for part in parts:
                            if part in measured:
                                self.assertAlmostEqual(part["contribution"], part["value"] * part["weight"] / 100, places=6)
                                self.assertGreaterEqual(part["se"], 0)
                            else:  # no measurement, so no score of any kind
                                self.assertIn(part["status"], ("missing", "stale", "unavailable"))
                                self.assertEqual(part["weight"], 0)
                                self.assertIsNone(part["value"])
                                self.assertIsNone(part["contribution"])
                        # The published margin follows from the parts, so the page can redo it.
                        se2 = sum((p["weight"] / 100 * p["se"]) ** 2 for p in measured)
                        se2 += sum((p["default_weight"] / 100 * p["gap_sd"]) ** 2 for p in gaps)
                        self.assertAlmostEqual(math.sqrt(se2), result["se"], places=5)

    def test_export_shares_ranks_explains_gaps_and_guesses_nothing(self):
        today = "2026-12-23"
        models = {k: {"name": k, "org": "Test", "open": False} for k in ("a", "b", "c", "d", "e")}
        models["d"]["released"] = today
        all_scores = {"a": 100, "b": 100, "c": 80, "d": 70}
        scores = {m: dict(all_scores) for m in ("aa_index", "lb_overall", "vals_index", "lb_coding",
                                                "tbench", "lb_agentic", "lb_reasoning", "arc_agi_2", "hle")}
        scores["lb_overall"]["e"] = 90  # one board only: explained, never ranked
        sources = [{"id": m, "name": m, "board_date": "2026-09-01" if m == "hle" else "2026-12-20",
                    "metrics": [m]} for m in (*scores, "arena_text", "arena_webdev")]
        sources.append({"id": "openrouter_prices", "name": "Prices", "board_date": today})
        raw = {
            "read_on": today, "models": models, "sources": sources,
            "model_specs": {"a": {"provider_id": "test/a", "context_tokens": 8192,
                                  "inputs": ["text"], "features": ["Tools"], "checked": today}},
            "scores": {**scores, "arena_text": {"a": 1500, "b": 1500}, "arena_webdev": {"a": 1500, "b": 1500},
                       "price_in": {"a": 1, "b": 2}, "price_out": {"a": 2, "b": 4}},
            "price_sources": {"a": "OpenRouter", "b": "OpenRouter"},
            "arena_boards": {m: {"median": 1500, "cutoff": 1500} for m in ("arena_text", "arena_webdev")},
        }
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td)
            (path / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            subprocess.run([sys.executable, "-I", str(REPO / "build.py")], cwd=td, check=True, capture_output=True)
            data = json.loads((path / "out" / "models.json").read_text(encoding="utf-8"))
            jobs = json.loads((path / "out" / "jobs.json").read_text(encoding="utf-8"))["rows"]
            history = json.loads((path / "history.json").read_text(encoding="utf-8"))["rows"]
        rows = data["rows"]

        self.assertEqual([(r["id"], r["overall"], r["overall_rank"], r["overall_tied"]) for r in rows],
                         [("a", 100, 1, True), ("b", 100, 1, True), ("c", 80, 3, False), ("d", 70, 4, False),
                          ("e", None, None, False)])
        self.assertIn({"label": "Ranking rule", "value": build.RULE}, data["meta"])
        self.assertEqual(rows[0]["specs"], raw["model_specs"]["a"])
        self.assertNotIn("specs", rows[1])
        by_model = {r["id"]: r for r in rows}
        by_job = {r["key"]: r["breakdown"] for r in jobs}

        def part(breakdown, metric):
            return next(p for p in breakdown["parts"] if p["metric"] == metric)

        c = by_model["c"]["breakdowns"]
        weights = build.COMBOS["overall"]["weights"]
        have = 1 - weights["arena_text"]
        self.assertEqual(c["overall"]["coverage"], round(100 * have))
        self.assertEqual(part(c["overall"], "arena_text")["status"], "missing")
        self.assertAlmostEqual(part(c["overall"], "aa_index")["weight"], 100 * weights["aa_index"] / have, places=5)
        self.assertEqual(part(c["reasoning"], "hle")["status"], "stale")
        self.assertEqual(part(c["reasoning"], "arc_agi_3")["status"], "unavailable")
        # On the board's top list or not, launched before or after it: a missing score stays missing.
        for key in ("c", "d"):
            web = part(by_model[key]["breakdowns"]["coding"], "arena_webdev")
            self.assertEqual((web["status"], web["value"], web["weight"]), ("missing", None, 0))
        self.assertTrue(by_model["c"]["arena_webdev_below_cutoff"])
        self.assertFalse(by_model["d"]["arena_webdev_below_cutoff"])

        e = by_model["e"]
        self.assertEqual(e["overall_unranked_reason"], "Only one board measured")
        self.assertFalse(e["breakdowns"]["overall"]["ranked"])
        self.assertNotIn("e", {h["id"] for h in history})
        self.assertFalse(any(j["id"] == "e" for j in jobs if j["job"] == "bulk"))

        bulk = by_job["bulk:a"]
        self.assertEqual(part(bulk, "overall")["status"], "derived")
        self.assertEqual(part(bulk, "cheap")["source"], "openrouter_prices")
        self.assertEqual(part(bulk, "cheap")["date"], today)
        self.assertEqual(part(by_job["bulk:b"], "cheap")["value"], 0)


if __name__ == "__main__":
    unittest.main()
