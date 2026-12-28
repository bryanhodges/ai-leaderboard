"""Unit tests for build.py and make_docs.py (standard library only)."""
import copy
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import build  # noqa: E402


def load_raw():
    return json.loads((REPO / "raw.json").read_text(encoding="utf-8"))


class TestBuildScoring(unittest.TestCase):
    def test_stale_boards_do_not_crash(self):
        raw = load_raw()
        for src_id in ("aa", "lb", "vals", "tbench", "arc", "arena_text", "arena_webdev", "openrouter"):
            r = copy.deepcopy(raw)
            for s in r["sources"]:
                if s["id"] == src_id:
                    s["board_date"] = "2026-01-01"
            res = build.score(r)
            if src_id == "aa":
                self.assertEqual(res["speed"], {})
                self.assertIn("aa_cost_per_task", res["stale"])
                self.assertIn("aa_minutes_per_task", res["stale"])
            if src_id == "lb":
                self.assertEqual(res["ranks"]["open"], {})
                self.assertIn("lb_cost_per_success", res["stale"])
            if src_id == "openrouter":
                self.assertEqual(res["ranks"]["popularity"], {})

    def test_zero_cost_and_zero_score_do_not_crash(self):
        raw = load_raw()
        for metric in ("aa_cost_per_task", "lb_cost_per_success", "vals_cost_per_test"):
            r = copy.deepcopy(raw)
            first_k = next(iter(r["scores"][metric]))
            r["scores"][metric][first_k] = 0
            res = build.score(r)
            self.assertIn("value", res)

        r = copy.deepcopy(raw)
        r["scores"]["vals_index"]["gpt-6.3-astra"] = 0
        res = build.score(r)
        self.assertIn("value", res)

    def test_missing_board_does_not_inflate_weaker_models(self):
        res = build.score(load_raw())
        ov = {k: v[0] for k, v in res["combined"]["overall"].items()}
        reas = {k: v[0] for k, v in res["combined"]["reasoning"].items()}
        # DeepSeek 1214 beats 1017 on every shared board; missing aa_index must not flip them.
        self.assertGreater(ov["deepseek-v4.1-flash-1214"], ov["deepseek-v4.1-flash-1017"])
        # Muse Wonder beats Muse Spark 1.3 on every shared board.
        self.assertGreater(ov["muse-wonder"], ov["muse-spark-1.3"])
        # Claude Opus 5.6 & GPT-6.3 Astra lead Reasoning; Carbon beats Hydrogen.
        self.assertIn(res["ranks"]["reasoning"]["gpt-6.3-astra"], (1, 2))
        self.assertGreater(reas["gemini-4-carbon"], reas["gemini-4-hydrogen"])

    def test_jobs_coverage_counts_real_boards_only(self):
        raw = load_raw()
        res = build.score(raw)
        webdev_real = set(raw["scores"]["arena_webdev"])
        for job in ("agents", "frontend"):
            for k, (_val, cover) in res["jobs"][job].items():
                if k not in webdev_real:
                    self.assertLess(round(cover * 100), 100, f"{job}:{k} should not report 100% coverage")

    def test_validation_rejects_bad_inputs(self):
        raw = load_raw()

        bad_date = copy.deepcopy(raw)
        bad_date["read_on"] = "2026-13-99"
        with self.assertRaises(SystemExit):
            build.validate_raw(bad_date)

        bad_model = copy.deepcopy(raw)
        bad_model["scores"]["aa_index"]["nonexistent-model"] = 50
        with self.assertRaises(SystemExit):
            build.validate_raw(bad_model)

        over_100 = copy.deepcopy(raw)
        over_100["scores"]["lb_overall"]["gpt-6.3-astra"] = 105.0
        with self.assertRaises(SystemExit):
            build.validate_raw(over_100)

        neg_val = copy.deepcopy(raw)
        neg_val["scores"]["aa_index"]["gpt-6.3-astra"] = -1
        with self.assertRaises(SystemExit):
            build.validate_raw(neg_val)

        bool_val = copy.deepcopy(raw)
        bool_val["scores"]["aa_index"]["gpt-6.3-astra"] = True
        with self.assertRaises(SystemExit):
            build.validate_raw(bool_val)

        bad_ed_date = copy.deepcopy(raw)
        bad_ed_date["edition_date"] = "2026-99-99"
        with self.assertRaises(SystemExit):
            build.validate_raw(bad_ed_date)

        bad_ed = copy.deepcopy(raw)
        bad_ed["edition"] = "Midnight"
        with self.assertRaises(SystemExit):
            build.validate_raw(bad_ed)

        bad_rel = copy.deepcopy(raw)
        bad_rel["models"]["opus-5.6"]["released"] = "2026-99-01"
        with self.assertRaises(SystemExit):
            build.validate_raw(bad_rel)

    def test_post_snapshot_models_skip_arena_cutoff_penalty(self):
        raw = load_raw()
        res = build.score(raw)
        coding = {k: v[0] for k, v in res["combined"]["coding"].items()}
        # Opus 5.6 & Sonnet 5.6 launched Dec 21 (after Dec 15 WebDev snapshot):
        # they must not be flagged below WebDev's top-15 cutoff, and beat 5.5.
        self.assertNotIn("opus-5.6", res["imputed"]["arena_webdev"])
        self.assertNotIn("sonnet-5.6", res["imputed"]["arena_webdev"])
        self.assertGreater(coding["opus-5.6"], coding["opus-5.5"])
        self.assertGreater(coding["sonnet-5.6"], coding["sonnet-5.5"])
        # Pre-snapshot models absent from WebDev top 15 still receive the cutoff floor.
        self.assertIn("gpt-6.1-terra", res["imputed"]["arena_webdev"])
        self.assertGreater(coding["gpt-6.2-sol"], coding["gpt-6.1-terra"])


class TestBuildEndToEnd(unittest.TestCase):
    def _run_build(self, workdir):
        return subprocess.run(
            [sys.executable, "-I", str(REPO / "build.py")],
            cwd=workdir,
            capture_output=True,
            text=True,
        )

    def test_same_day_rebuild_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            for fn in ("raw.json", "history.json", "watchlist.json"):
                shutil.copy(REPO / fn, tdp / fn)

            r1 = self._run_build(tdp)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            c1 = json.loads((tdp / "out" / "changes.json").read_text(encoding="utf-8"))
            h1 = json.loads((tdp / "history.json").read_text(encoding="utf-8"))

            r2 = self._run_build(tdp)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            c2 = json.loads((tdp / "out" / "changes.json").read_text(encoding="utf-8"))
            h2 = json.loads((tdp / "history.json").read_text(encoding="utf-8"))

            self.assertEqual(c1, c2)
            self.assertEqual(h1, h2)
            board_changes = [x for x in c2["rows"] if x["kind"] == "board"]
            self.assertGreaterEqual(len(board_changes), 1)
            m1 = json.loads((tdp / "out" / "models.json").read_text(encoding="utf-8"))
            raw = load_raw()
            self.assertEqual(m1["rows"][0]["edition_date"], raw.get("edition_date") or raw["read_on"])
            self.assertEqual(m1["rows"][0]["edition"], (raw.get("edition") or "").strip().capitalize())

    def _popularity_raw(self):
        return {
            "read_on": "2026-12-20",
            "models": {k: {"name": k.upper(), "org": "Lab", "open": False} for k in ("a", "b", "c")},
            "sources": [{"id": "openrouter", "name": "OpenRouter", "board_date": "2026-12-20",
                         "metrics": ["openrouter_tokens_t"]}],
            "scores": {"openrouter_tokens_t": {"a": 10, "b": 8, "c": 6}},
            "openrouter_other": [{"model": "Untracked", "tokens_week_t": 9}],
            "arena_boards": {},
        }

    def test_news_only_refresh_uses_edition_date_and_preserves_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            raw = self._popularity_raw()
            raw["edition_date"] = "2026-12-21"
            raw["news"] = [
                {"date": date, "title": date, "url": "https://example.com/news"}
                for date in ("2026-11-20", "2026-12-21", "2026-12-22")
            ]
            watch = {"items": [{"key": "next", "model": "Next", "url": "https://example.com/next",
                                "expected_by": raw["edition_date"]},
                               {"key": "beta", "model": "Beta", "url": "https://example.com/beta",
                                "expected": "Beta planned", "expected_by": ""}]}
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            (tdp / "watchlist.json").write_text(json.dumps(watch), encoding="utf-8")
            res = self._run_build(tdp)
            self.assertEqual(res.returncode, 0, res.stderr)

            news = json.loads((tdp / "out" / "news.json").read_text(encoding="utf-8"))
            upcoming = json.loads((tdp / "out" / "upcoming.json").read_text(encoding="utf-8"))
            history = json.loads((tdp / "history.json").read_text(encoding="utf-8"))
            self.assertEqual([n["date"] for n in news["rows"]], [raw["edition_date"]])
            self.assertEqual(upcoming["rows"][0]["days_left"], 0)
            self.assertFalse(upcoming["rows"][0]["overdue"])
            self.assertIsNone(upcoming["rows"][1]["days_left"])
            self.assertFalse(upcoming["rows"][1]["overdue"])
            for dataset in (news, upcoming):
                self.assertIn({"label": "Date", "value": raw["edition_date"]}, dataset["meta"])
            self.assertEqual({h["date"] for h in history["rows"]}, {raw["read_on"]})

    def test_popularity_ties_only_equal_token_totals(self):
        raw = self._popularity_raw()
        raw["scores"]["openrouter_tokens_t"] = {"a": 6.841, "b": 6.841, "c": 6.84}
        self.assertEqual(build.score(raw)["ranks"]["popularity"], {"a": 1, "b": 1, "c": 3})

    def test_popularity_moves_among_tracked_models_survive_rebuild(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            raw = self._popularity_raw()
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            res = self._run_build(tdp)
            self.assertEqual(res.returncode, 0, res.stderr)

            raw["read_on"] = "2026-12-21"
            # Both totals round to 6.8T, but C overtakes B by 90 billion tokens.
            raw["scores"]["openrouter_tokens_t"].update(b=6.76, c=6.85)
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            for _ in range(2):
                res = self._run_build(tdp)
                self.assertEqual(res.returncode, 0, res.stderr)
                changes = json.loads((tdp / "out" / "changes.json").read_text(encoding="utf-8"))
                self.assertCountEqual(
                    [(c["model_id"], c["kind"], c["from_value"], c["to_value"])
                     for c in changes["rows"] if c["category"] == "Popularity"],
                    [("b", "down", 2, 3), ("c", "up", 3, 2)],
                )
                models = json.loads((tdp / "out" / "models.json").read_text(encoding="utf-8"))
                self.assertEqual(
                    {r["id"]: (r["popularity_rank_prev"], r["popularity_move"]) for r in models["rows"]},
                    {"a": (1, 0), "b": (2, -1), "c": (3, 1)},
                )

    def test_unranked_prices_reach_calculator_without_affecting_rankings(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            raw = self._popularity_raw()
            raw["models"]["priced"] = {"name": "Priced", "org": "Other lab", "open": True}
            raw["scores"].update(price_in={"priced": 0.30}, price_out={"priced": 0.90})
            raw["price_sources"] = {"priced": "OpenRouter"}
            watch = {"items": [{"key": "next", "model": "Priced", "model_key": "priced",
                                "url": "https://example.com/next"}]}
            (tdp / "watchlist.json").write_text(json.dumps(watch), encoding="utf-8")
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            res = self._run_build(tdp)
            self.assertEqual(res.returncode, 0, res.stderr)

            def rows(name):
                return json.loads((tdp / "out" / f"{name}.json").read_text(encoding="utf-8"))["rows"]

            priced, = [r for r in rows("models") if r["id"] == "priced"]
            self.assertEqual((priced["price_in"], priced["price_out"], priced["price_source"]),
                             (0.30, 0.90, "OpenRouter"))
            self.assertIsNone(priced["first_seen"])
            self.assertFalse(any(priced[c + "_rank"] for c in build.CATS))
            self.assertNotIn("priced", {r["id"] for r in rows("history")})
            self.assertNotIn("Other lab", {r["org"] for r in rows("labs")})
            self.assertEqual([r["model"] for r in rows("upcoming")], ["Priced"])

    def test_tied_leaders_do_not_fire_spurious_leader_change(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            raw = {
                "read_on": "2026-12-20",
                "sources": [
                    {"id": "aa", "name": "AA", "url": "https://example.com/aa", "board_date": "2026-12-20",
                     "read_how": "fetch", "used_for": "Overall", "status": "used", "note": "",
                     "metrics": ["aa_index"]},
                    {"id": "lb", "name": "LB", "url": "https://example.com/lb", "board_date": "2026-12-20",
                     "read_how": "fetch", "used_for": "Overall, Coding", "status": "used", "note": "",
                     "metrics": ["lb_overall", "lb_coding"]},
                ],
                "models": {
                    "a-model": {"name": "A Model", "org": "OrgA", "open": False},
                    "z-model": {"name": "Z Model", "org": "OrgZ", "open": False},
                },
                "scores": {
                    # z-model leads Overall (#1) while a-model is #2, so rows[] puts z-model first,
                    # whereas history.json sorts by id (a-model first). Both tie at #1 in Coding.
                    "aa_index": {"a-model": 50, "z-model": 60},
                    "lb_overall": {"a-model": 70, "z-model": 80},
                    "lb_coding": {"a-model": 80, "z-model": 80},
                },
                "arena_boards": {
                    "arena_text": {"median": 1500, "cutoff": 1490, "impute": False},
                    "arena_webdev": {"median": 1750, "cutoff": 1720, "impute": False},
                },
                "news": [],
            }
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(self._run_build(tdp).returncode, 0)

            raw["read_on"] = "2026-12-21"
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            res = self._run_build(tdp)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn("LEADER CHANGE:", res.stdout)
            changes = json.loads((tdp / "out" / "changes.json").read_text(encoding="utf-8"))["rows"]
            self.assertFalse(any(c["kind"] == "leader" for c in changes))

    def test_upcoming_hides_only_ranked_models_and_writes_empty_without_watchlist(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            # Keep muse-glimmer-1.5 in raw["models"] with only an aa_index score, so it stays
            # unranked whatever the daily data says -> it should remain upcoming.
            raw = load_raw()
            for metric, vals in raw["scores"].items():
                if metric != "aa_index":
                    vals.pop("muse-glimmer-1.5", None)
            raw["price_sources"].pop("muse-glimmer-1.5", None)
            for metric, records in list(raw.get("observations", {}).items()):
                if metric != "aa_index":
                    records.pop("muse-glimmer-1.5", None)
                    if not records:
                        del raw["observations"][metric]
            (tdp / "raw.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
            watch = {
                "items": [
                    {
                        "key": "glimmer", "model": "Muse Glimmer 1.5", "org": "Meta",
                        "expected": "Dec 2026", "expected_by": "2026-12-31", "status": "confirmed",
                        "basis": "Unranked yet.", "source_name": "Test", "url": "https://example.com/1",
                        "model_key": "muse-glimmer-1.5", "added": "2026-12-20",
                    },
                    {
                        "key": "astra", "model": "GPT-6.3 Astra", "org": "OpenAI",
                        "expected": "Dec 2026", "expected_by": "2026-12-31", "status": "confirmed",
                        "basis": "Ranked.", "source_name": "Test", "url": "https://example.com/2",
                        "model_key": "gpt-6.3-astra", "added": "2026-12-20",
                    },
                ]
            }
            (tdp / "watchlist.json").write_text(json.dumps(watch), encoding="utf-8")
            self.assertEqual(self._run_build(tdp).returncode, 0)
            up = json.loads((tdp / "out" / "upcoming.json").read_text(encoding="utf-8"))["rows"]
            self.assertEqual([u["key"] for u in up], ["glimmer"])

            # Removing watchlist.json overwrites out/upcoming.json with an empty list.
            (tdp / "watchlist.json").unlink()
            self.assertEqual(self._run_build(tdp).returncode, 0)
            up2 = json.loads((tdp / "out" / "upcoming.json").read_text(encoding="utf-8"))["rows"]
            self.assertEqual(up2, [])


class TestMakeDocs(unittest.TestCase):
    def _run_make_docs(self, workdir, *args):
        return subprocess.run(
            [sys.executable, "-I", str(REPO / "make_docs.py"), *args],
            cwd=workdir,
            capture_output=True,
            text=True,
        )

    def test_help_does_not_create_directory(self):
        with tempfile.TemporaryDirectory() as td:
            res = self._run_make_docs(td, "--help")
            self.assertEqual(res.returncode, 0)
            self.assertFalse((pathlib.Path(td) / "--help").exists())

    def test_rejects_unknown_flag_and_prefers_cwd_index(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            shutil.copy(REPO / "raw.json", tdp / "raw.json")
            (tdp / "index.html").write_text("<!-- custom cwd page -->", encoding="utf-8")

            bad = self._run_make_docs(tdp, "docs_out", "--pages")
            self.assertNotEqual(bad.returncode, 0)

            empty = self._run_make_docs(tdp, "docs_out")
            self.assertNotEqual(empty.returncode, 0)

            ok = self._run_make_docs(tdp, "docs_out", "models=/_blob/abc", "--page")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            idx = json.loads((tdp / "docs_out" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(idx["text"], "<!-- custom cwd page -->")


class TestBuildWeb(unittest.TestCase):
    def test_build_web_outputs_standalone_html_and_datasets(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            shutil.copy(REPO / "index.html", tdp / "index.html")
            shutil.copytree(REPO / "out", tdp / "out")

            res = subprocess.run(
                [sys.executable, "-I", str(REPO / "build_web.py")],
                cwd=tdp,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            dist_html = (tdp / "dist" / "index.html").read_text(encoding="utf-8")
            self.assertTrue(dist_html.startswith("<!DOCTYPE html>"))
            self.assertIn('name="color-scheme" content="light dark"', dist_html)
            self.assertIn("window.dash =", dist_html)
            self.assertNotIn('name="dash-one-writer"', dist_html)
            self.assertNotIn('name="dash-form"', dist_html)
            self.assertNotIn("__DATA_VER__", dist_html)
            self.assertIn("./out/${name}.json?v=", dist_html)
            self.assertIn('rel="icon"', dist_html)
            self.assertIn("Popularity among tracked models", dist_html)
            self.assertIn('data-field="popularity_move"', dist_html)
            for name in ("models", "sources", "history", "changes", "labs", "jobs", "news", "upcoming"):
                p = tdp / "dist" / "out" / f"{name}.json"
                self.assertTrue(p.is_file())
                self.assertIn("rows", json.loads(p.read_text(encoding="utf-8")))

    def test_vercel_json_is_valid_and_matches_dist(self):
        cfg = json.loads((REPO / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["outputDirectory"], "dist")
        self.assertIn("build.py", cfg["buildCommand"])
        self.assertIn("build_web.py", cfg["buildCommand"])


if __name__ == "__main__":
    unittest.main()
