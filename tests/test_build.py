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

    def test_scores_use_only_measured_boards(self):
        raw = load_raw()
        res = build.score(raw)
        stale = build.stale_metrics(raw)
        sc = {m: v for m, v in raw["scores"].items() if m not in stale}
        w = build.COMBOS["reasoning"]["weights"]
        for k, v in res["combined"]["reasoning"].items():
            have = [m for m in w if m in sc and k in sc[m]]
            normed = {m: build.norm(m, sc[m], raw["arena_boards"]) for m in have}
            expect = sum(w[m] * normed[m][k] for m in have) / sum(w[m] for m in have)
            self.assertAlmostEqual(v["score"], expect, places=6, msg=k)
        # A model missing a board is never given a score for it, and the gap widens its margin.
        for k, v in res["combined"]["coding"].items():
            if v["missing"]:
                full = [x for x in res["combined"]["coding"].values() if not x["missing"]]
                self.assertGreater(v["se"], min(x["se"] for x in full))

    def test_missing_board_does_not_inflate_weaker_models(self):
        res = build.score(load_raw())
        ov = {k: v["score"] for k, v in res["combined"]["overall"].items()}
        # A quarter or more of the weight missing keeps a model out of the ranking
        # rather than letting it skip a hard board.
        self.assertIn("deepseek-v4.1-flash-1214", ov)
        for v in res["combined"]["overall"].values():
            self.assertGreaterEqual(v["cover"], 0.75 - 1e-9)
        self.assertNotIn("muse-spark-1.3", ov)  # LiveBench and an old Arena copy only
        # Without ARC-AGI-3 a model's Reasoning place is too uncertain to rank.
        self.assertNotIn("opus-5.5", res["combined"]["reasoning"])
        self.assertEqual(res["ranks"]["reasoning"]["gpt-6.3-astra"], 1)

    def test_trust_weights_favor_hard_to_game_boards(self):
        for name, c in build.COMBOS.items():
            self.assertAlmostEqual(sum(c["weights"].values()), 1.0, places=9, msg=name)
        ow = build.COMBOS["overall"]["weights"]
        ob = build.COMBOS["overall"]["base"]
        # LiveBench (fresh) gains weight and the AA index (public tests) loses it.
        self.assertGreater(ow["lb_overall"] / ob["lb_overall"], ow["aa_index"] / ob["aa_index"])
        self.assertGreater(ow["lb_overall"], ow["aa_index"])

    def test_close_models_share_a_rank(self):
        res = {"a": {"score": 90.0, "se": 1.0}, "b": {"score": 89.0, "se": 1.0},
               "c": {"score": 80.0, "se": 1.0}, "d": {"score": 79.5, "se": 10.0}}
        ranks, pos = build.stat_rank(res)
        self.assertEqual(ranks["a"], 1)
        self.assertEqual(ranks["b"], 1)
        self.assertEqual(ranks["c"], 3)
        self.assertGreaterEqual(ranks["d"], ranks["c"])  # never above a higher-scored model
        self.assertEqual([k for k in sorted(pos, key=pos.get)], ["a", "b", "c", "d"])

    def test_usage_is_not_mixed_into_scores(self):
        raw = load_raw()
        base = build.score(raw)
        r = copy.deepcopy(raw)
        r["scores"]["openrouter_tokens_t"] = {k: 1.0 for k in r["scores"]["openrouter_tokens_t"]}
        r["scores"].pop("openrouter_coding_share", None)
        res = build.score(r)
        for n in ("overall", "coding", "reasoning"):
            self.assertEqual({k: v["score"] for k, v in base["combined"][n].items()},
                             {k: v["score"] for k, v in res["combined"][n].items()})

    def test_jobs_coverage_counts_real_boards_only(self):
        raw = load_raw()
        res = build.score(raw)
        webdev_real = set(raw["scores"]["arena_webdev"])
        for job in ("agents", "frontend"):
            for k, v in res["jobs"][job].items():
                if k not in webdev_real:
                    self.assertLess(round(v["cover"] * 100), 100, f"{job}:{k} should not report 100% coverage")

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

    def test_models_newer_than_an_arena_snapshot_show_a_gap(self):
        res = build.score(load_raw())
        coding = {k: v["score"] for k, v in res["combined"]["coding"].items()}
        # Opus 5.6 & Sonnet 5.6 launched Dec 21, after the Dec 15 WebDev snapshot, so they
        # couldn't have been on it: a gap, not "not in top 15".
        for k in ("opus-5.6", "sonnet-5.6"):
            self.assertNotIn(k, res["below_cutoff"]["arena_webdev"])
            self.assertIn("arena_webdev", res["measured"]["coding"][k]["missing"])
            self.assertGreater(coding[k], coding[k.replace("5.6", "5.5")])
        # Older models absent from its top 15 say so, and still get no made-up score.
        self.assertIn("gpt-6.1-terra", res["below_cutoff"]["arena_webdev"])
        part, = [p for p in res["breakdowns"]["coding"]["gpt-6.1-terra"]["parts"] if p["metric"] == "arena_webdev"]
        self.assertIsNone(part["value"])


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
                                "expected_by": raw["edition_date"]}]}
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
            for dataset in (news, upcoming):
                self.assertIn({"label": "Date", "value": raw["edition_date"]}, dataset["meta"])
            self.assertEqual({h["date"] for h in history["rows"]}, {raw["read_on"]})

    def test_popularity_moves_among_tracked_models_survive_rebuild(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            raw = self._popularity_raw()
            (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
            res = self._run_build(tdp)
            self.assertEqual(res.returncode, 0, res.stderr)

            raw["read_on"] = "2026-12-21"
            raw["scores"]["openrouter_tokens_t"]["c"] = 8.5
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
                    "arena_text": {"median": 1500, "cutoff": 1490},
                    "arena_webdev": {"median": 1750, "cutoff": 1720},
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

    def test_leader_changes_tell_a_sole_first_place_from_a_shared_one(self):
        raw = {
            "models": {k: {"name": k.upper(), "org": "Lab", "open": False} for k in ("a", "b", "c")},
            "sources": [{"id": "lb", "name": "LB", "board_date": "2026-12-20",
                         "metrics": ["lb_reasoning", "arc_agi_2"]}],
            "arena_boards": {},
        }
        days = [  # scores for a, b, c on the two Reasoning boards, then the leader line expected
            ((95, 60, 50), None),
            ((60, 95, 50), "B replaced A"),
            ((94, 95, 50), "A now shares #1 with B"),
            ((94, 95, 95), "C now shares #1 with A, B"),
            ((60, 95, 50), "B now holds #1 alone, ahead of A, C"),
            ((60, 95, 50), None),
        ]
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            for i, (scores, line) in enumerate(days):
                raw["read_on"] = f"2026-12-{20 + i}"
                values = dict(zip("abc", scores))
                raw["scores"] = {"lb_reasoning": values, "arc_agi_2": values}
                (tdp / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
                res = self._run_build(tdp)
                self.assertEqual(res.returncode, 0, res.stderr)
                printed = [x for x in res.stdout.splitlines() if x.startswith("LEADER CHANGE: Reasoning")]
                self.assertEqual(printed, [f"LEADER CHANGE: Reasoning - {line}"] if line else [], raw["read_on"])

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
