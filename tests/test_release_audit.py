import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import release_audit as audit


class ReleaseAudit(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-20", "models": {"a": {}, "b": {}},
            "scores": {"aa_index": {"a": 60}, "price_in": {"b": 1}},
            "price_sources": {"b": "Maker"},
            "sources": [{"id": "aa", "url": "https://example.com", "board_date": "2026-12-20",
                         "metrics": ["aa_index"]}],
        }
        self.flags = {}
        self.release = {"methodology_version": "1.0.0", "hashes": dict.fromkeys(audit.METHOD, "sample"),
                        "corrections": [], "exceptions": []}

    def flag(self, group, item):
        self.flags.setdefault(group, []).append(item)

    def test_legacy_values_can_stay_but_changed_values_need_new_evidence(self):
        candidate = deepcopy(self.raw)
        candidate["read_on"] = "2026-12-21"
        audit.compare_inputs(self.raw, candidate, self.flag)
        self.assertEqual(self.flags, {})
        candidate["sources"][0]["board_date"] = "2026-12-21"
        with self.assertRaisesRegex(ValueError, "fresh observations"):
            audit.compare_inputs(self.raw, candidate, self.flag)
        candidate["scores"]["aa_index"]["a"] = 61
        candidate["scores"]["price_in"]["b"] = 1.1
        with self.assertRaisesRegex(ValueError, "aa_index/a, price_in/b"):
            audit.compare_inputs(self.raw, candidate, self.flag)
        self.raw["observations"] = {"aa_index": {"a": {"observed_at": "2026-12-20T12:00:00Z"}}}
        candidate = deepcopy(self.raw)
        candidate["scores"]["aa_index"]["a"] = 70
        with self.assertRaisesRegex(ValueError, "fresh observations"):
            audit.compare_inputs(self.raw, candidate, self.flag)
        candidate["observations"]["aa_index"]["a"]["observed_at"] = "2026-12-20T13:00:00Z"
        audit.compare_inputs(self.raw, candidate, self.flag)
        self.assertIn("large measurements", self.flags)

    def test_changing_model_or_harness_requires_fresh_evidence_and_review(self):
        self.raw["observations"] = {"aa_index": {"a": {
            "observed_at": "2026-12-20T12:00:00Z", "source_id": "aa",
            "source_model": "Alpha v1", "config": "Standard",
        }}}
        for field, value in (("source_model", "Alpha v2"), ("config", "High effort"), ("source_id", "new")):
            with self.subTest(field=field):
                candidate = deepcopy(self.raw)
                receipt = candidate["observations"]["aa_index"]["a"]
                receipt[field] = value
                with self.assertRaisesRegex(ValueError, "fresh observations"):
                    audit.compare_inputs(self.raw, candidate, self.flag)
                self.flags.clear()
                receipt["observed_at"] = "2026-12-20T12:01:00Z"
                audit.compare_inputs(self.raw, candidate, self.flag)
                item, = self.flags["changed measurement identity"]
                self.assertIn(field, item)
                self.assertIn(value, item)
                self.flags.clear()
                receipt[field] = self.raw["observations"]["aa_index"]["a"][field]
                audit.compare_inputs(self.raw, candidate, self.flag)
                self.assertEqual(self.flags, {})

    def test_reusing_a_model_key_requires_review(self):
        self.raw["model_specs"] = {"a": {"provider_id": "lab/alpha-v1"}}
        self.raw["models"]["a"]["name"] = "Alpha"
        candidate = deepcopy(self.raw)
        candidate["model_specs"]["a"]["provider_id"] = "lab/alpha-v2"
        candidate["models"]["a"]["name"] = "Alpha 2"
        audit.compare_inputs(self.raw, candidate, self.flag)
        self.assertEqual(len(self.flags["changed model identities"]), 2)

    def test_dropped_measurements_sources_models_and_observations(self):
        self.raw["observations"] = {"aa_index": {"a": {}}}
        candidate = dict(self.raw, models={"b": {}}, scores={"price_in": {"b": 1}}, observations={}, sources=[])
        audit.compare_inputs(self.raw, candidate, self.flag)
        self.assertEqual(set(self.flags), {"removed models", "removed sources", "removed measurements",
                                           "removed observations"})
        with self.assertRaisesRegex(ValueError, "moved backwards"):
            audit.compare_inputs(self.raw, dict(candidate, read_on="2026-12-19"), self.flag)

    def test_numeric_thresholds_respect_units_and_free_prices(self):
        for metric, before, normal, large in [
            ("price_in", 2, 2.45, 2.5), ("price_out", 0, 0, 0.01), ("aa_minutes_per_task", 4, 3, 2),
            ("arena_text", 1450, 1549, 1550), ("lb_overall", 60, 69, 50),
        ]:
            with self.subTest(metric=metric):
                self.assertFalse(audit.large_change(metric, before, normal))
                self.assertTrue(audit.large_change(metric, before, large))

    def test_leader_changes_rank_loss_large_moves_and_board_expiry(self):
        before = {"models": {"rows": [{"id": "a", "overall_rank": 1, "coding_rank": 8, "open_rank": 3}]},
                  "sources": {"rows": [{"id": "lb", "scored": True}]},
                  "jobs": {"rows": [{"id": "b", "job": "qa", "rank": 2}]}}
        after = {"models": {"rows": [{"id": "a", "overall_rank": 2, "coding_rank": 3}]},
                 "sources": {"rows": [{"id": "lb", "scored": False}]},
                 "jobs": {"rows": [{"id": "b", "job": "qa", "rank": 1}]}}
        audit.compare_outputs(before, after, self.flag)
        self.assertEqual(len(self.flags["leader changes"]), 2)
        self.assertEqual(set(self.flags), {"leader changes", "boards no longer scored", "rank moves", "lost ranks"})

    def test_version_and_append_only_logs(self):
        old = deepcopy(self.release)
        self.release["hashes"]["build.py"] = "new"
        with self.assertRaisesRegex(ValueError, "Bump"):
            audit.check_log(self.release, old)
        self.release["methodology_version"] = "1.1.0"
        audit.check_log(self.release, old)
        with self.assertRaisesRegex(ValueError, "decrease"):
            audit.check_log(old, self.release)
        old["corrections"].append({"subject": "prior"})
        with self.assertRaisesRegex(ValueError, "append-only"):
            audit.check_log(self.release, old)
        self.release["exceptions"].append({"id": "a" * 20, "reason": "", "source_url": "https://example.com"})
        with self.assertRaisesRegex(ValueError, "reason"):
            audit.check_log(self.release, {})

    def test_review_ids_require_exact_new_findings_on_the_same_baseline(self):
        flags = {"removed models": ["a"]}
        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(ValueError, "Unreviewed"):
                audit.review(self.release, {}, flags, "base")
            key = output.getvalue().split()[1]
            self.release["exceptions"].append({"id": key})
            audit.review(self.release, {}, flags, "base")
            for before, changes, base in (({}, flags, "other-base"), ({}, {}, "base"),
                                          ({}, {"removed models": ["b"]}, "base"), (self.release, flags, "base")):
                with self.assertRaisesRegex(ValueError, "Unreviewed"):
                    audit.review(self.release, before, changes, base)

    def test_history_edits_require_correction_but_rolling_expiry_is_allowed(self):
        old = {"rows": [{"id": "a", "date": day} for day in ("2026-12-19", "2026-12-20")], "meta": []}
        new = {"rows": [{"id": "a", "date": day} for day in ("2026-12-20", "2026-12-21")], "meta": []}
        with patch.object(audit.build, "KEEP_DAYS", 2):
            audit.compare_history(old, new, "2026-12-21", self.flag)
            self.assertFalse(self.flags)
            new["rows"][0]["overall_rank"] = 1
            audit.compare_history(old, new, "2026-12-21", self.flag)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "appended correction"):
            audit.review(self.release, {}, self.flags, "base")

    def test_offline_replay_rejects_tampering_without_overwriting_checkout(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in (*audit.METHOD, *audit.INPUTS, audit.RELEASE):
                shutil.copyfile(ROOT / name, root / name)
            manifest = root / audit.RELEASE
            initial = manifest.read_bytes()
            with self.assertRaisesRegex(ValueError, "requires --base"):
                audit.audit(root, write=True)
            with contextlib.redirect_stdout(io.StringIO()):
                audit.audit(root)
            watch = root / "watchlist.json"
            watch.write_text(json.dumps(audit.read_json(watch)) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Stale snapshot"):
                audit.audit(root)
            self.assertEqual(manifest.read_bytes(), initial)
            self.assertFalse((root / "out").exists())
