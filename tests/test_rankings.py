"""Offline checks for the weekly OpenRouter rankings collector."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from collectors import rankings


def page():
    entries = [
        ("lab/latest:free", "Latest (free)", "25T"),
        ("lab/latest", "Latest", "2.5T"),
        ("lab/mini", "Mini", "250B"),
        *[(f"other/m{i}", f"Model {i}", f"{11 - i}M") for i in range(4, 11)],
    ]
    metadata = {"@type": "CollectionPage", "url": rankings.URL, "dateModified": "2026-12-23T00:00:00.000Z"}
    board = {
        "@type": "ItemList", "@id": rankings.URL + "#leaderboard",
        "name": "Top LLMs by weekly token usage on OpenRouter",
        "numberOfItems": 10, "itemListElement": [],
    }
    rows = ["<tr><th>Rank</th><th>Model</th><th>Author</th><th>tokens processed</th><th>Change</th></tr>"]
    for i, (route, name, tokens) in enumerate(entries, 1):
        board["itemListElement"].append({
            "@type": "ListItem", "position": i, "name": name, "item": "https://openrouter.ai/" + route,
        })
        rows.append(f'<tr><td>{i}</td><th>{name}</th><td>{route.split("/")[0]}</td>'
                    f'<td>{tokens} tokens</td><td>+1%</td></tr>')
    return (
        f'<script type="application/ld+json">{json.dumps(metadata)}</script>'
        f'<script type="application/ld+json">{json.dumps(board)}</script>'
        '<table><caption>Unrelated</caption><tr><td>1T tokens</td></tr></table>'
        '<table><caption>Model rankings by tokens processed</caption>' + "".join(rows) + "</table>"
    ).encode()


class TestRankings(unittest.TestCase):
    def setUp(self):
        self.raw = {
            "read_on": "2026-12-22",
            "sources": [{"id": "openrouter", "url": rankings.URL, "board_date": "2026-12-22"}],
            "model_specs": {
                "main": {"provider_id": "lab/latest"},
                "small": {"provider_id": "lab/mini"},
                "former": {"provider_id": "lab/old"},
            },
            "scores": {"openrouter_tokens_t": {"former": 9}},
            "openrouter_other": [{"model": "Previous", "tokens_week_t": 1}],
        }

    def test_weekly_turnover_variants_units_and_repeat(self):
        self.assertTrue(rankings.collect(self.raw, lambda url: page()))
        self.assertEqual(self.raw["scores"]["openrouter_tokens_t"], {"main": 2.5, "small": 0.25})
        other = self.raw["openrouter_other"]
        self.assertEqual(len(other), 8)
        self.assertEqual(other[0], {"model": "Latest (free)", "tokens_week_t": 25})
        self.assertEqual(other[-1], {"model": "Model 10", "tokens_week_t": 0.000001})
        self.assertEqual(self.raw["sources"][0]["board_date"], "2026-12-23")
        self.assertEqual(self.raw["read_on"], "2026-12-22")
        self.assertEqual(rankings.collect(self.raw, lambda url: page()), [])
        rankings.collect(self.raw, lambda url: page().replace(b"2.5T", b"2.4T"))
        self.assertEqual(self.raw["scores"]["openrouter_tokens_t"]["main"], 2.4)

    def test_display_footnote_preserves_route_and_does_not_hide_mismatches(self):
        html = page().replace(b"<th>Mini</th>", b"<th>Mini <sup>*</sup></th>")
        rankings.collect(self.raw, lambda url: html)
        self.assertEqual(self.raw["scores"]["openrouter_tokens_t"]["small"], 0.25)
        for label in (b"Max *", b"Mini **", b"Mini +"):
            with self.assertRaisesRegex(ValueError, "identity"):
                rankings.collect(self.raw, lambda url: html.replace(b"Mini <sup>*</sup>", label))

    def test_stale_board_is_ignored(self):
        self.raw["sources"][0]["board_date"] = "2026-12-24"
        before = deepcopy(self.raw)
        self.assertIn("older", rankings.collect(self.raw, lambda url: page())[0])
        self.assertEqual(self.raw, before)

    def test_invalid_snapshot_leaves_inputs_untouched(self):
        before = deepcopy(self.raw)
        for old, new in [
            (b"weekly", b"daily"), (b"dateModified", b"dateCreated"),
            (b"#leaderboard", b"#other"), (b"</table>", b""),
            (b"<th>Mini</th>", b"<th>Other</th>"), (b"<td>lab</td>", b"<td>maker</td>"),
            (b"lab/latest:free", b"lab/latest"), (b"openrouter.ai/lab", b"elsewhere.example/lab"),
            (b"250B", b"250T"), (b"250B", b"250?"), (b"<td>10</td>", b"<td>11</td>"),
        ]:
            with self.subTest(old=old, new=new):
                with self.assertRaises(ValueError):
                    rankings.collect(self.raw, lambda url: page().replace(old, new))
                self.assertEqual(self.raw, before)

    def test_duplicate_provider_id_is_ambiguous(self):
        self.raw["model_specs"]["extra"] = {"provider_id": "lab/latest"}
        with self.assertRaises(ValueError):
            rankings.collect(self.raw, lambda url: page())


if __name__ == "__main__":
    unittest.main()
