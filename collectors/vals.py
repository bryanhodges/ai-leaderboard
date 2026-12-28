"""Collect the public Vals AI leaderboard tables and their dataset dates."""
import json
import math
import re
from datetime import date
from html.parser import HTMLParser

from benchmark_sources import TBENCH_HARNESS, TBENCH_URL, VALS_URL, config, vals_model
from provenance import record


class Leaderboard(HTMLParser):
    """Read just the accessible leaderboard and its matching JSON-LD Dataset."""
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.dates = []
        self.rows = []
        self.in_table = self.complete = False
        self.script = self.cell = None
        self.row = self.slug = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.script = ""
        if tag == "table" and attrs.get("aria-labelledby") == "benchmark-leaderboard-title":
            if self.complete or self.in_table:
                raise ValueError("Multiple Vals leaderboard tables")
            self.in_table = True
        if not self.in_table:
            return
        if tag == "tr":
            if self.row is not None:
                raise ValueError("Unclosed Vals row")
            self.row = []
            self.slug = None
        elif tag in ("td", "th"):
            if self.row is None or self.cell is not None:
                raise ValueError("Malformed Vals cell")
            self.cell = ""
        elif tag == "a" and (attrs.get("href") or "").startswith("/models/"):
            if self.slug or self.cell is None:
                raise ValueError("Ambiguous Vals model link")
            self.slug = attrs["href"].removeprefix("/models/").lower()

    def handle_data(self, text):
        if self.script is not None:
            self.script += text
        elif self.cell is not None:
            self.cell += text

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            items = json.loads(self.script)
            self.script = None
            for item in items if isinstance(items, list) else [items]:
                if isinstance(item, dict) and item.get("@type") == "Dataset" and item.get("url") == self.url:
                    self.dates.append(item.get("dateModified"))
        if not self.in_table:
            return
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join(self.cell.split()))
            self.cell = None
        elif tag == "tr":
            if self.row is None or self.cell is not None:
                raise ValueError("Malformed Vals row")
            self.rows.append((self.slug, self.row))
            self.row = None
        elif tag == "table":
            if self.row is not None:
                raise ValueError("Unclosed Vals row")
            self.in_table = False
            self.complete = True


def _number(text, unit):
    pattern = r"([0-9]+(?:\.[0-9]+)?)"
    match = re.fullmatch(pattern + "%" if unit == "%" else r"\$" + pattern, text)
    if not match or not math.isfinite(value := float(match[1])) or (unit == "%" and value > 100):
        raise ValueError(f"Invalid Vals {unit} value")
    return value


def _read(data, url, models):
    page = Leaderboard(url)
    page.feed(data.decode("utf-8"))
    page.close()
    if not page.complete or len(page.rows) < 2 or len(page.dates) != 1 or not isinstance(page.dates[0], str):
        raise ValueError(f"Missing complete leaderboard or dataset date at {url}")
    updated = date.fromisoformat(page.dates[0])
    if updated.isoformat() != page.dates[0]:
        raise ValueError("Invalid Vals dataset date")
    headers = page.rows[0][1]
    required = {"Model", "Accuracy", "Cost / Test"} if url == VALS_URL else {"Model", "Harness", "Score"}
    if not required.issubset(headers) or len(set(headers)) != len(headers):
        raise ValueError(f"Unexpected Vals leaderboard columns at {url}")
    runs, slugs = {}, {}
    for slug, cells in page.rows[1:]:
        if len(cells) != len(headers) or not slug:
            raise ValueError(f"Incomplete Vals leaderboard row at {url}")
        fields = dict(zip(headers, cells))
        key, run = vals_model(slug, updated)
        if key not in models:
            continue
        if url == TBENCH_URL and fields["Harness"] != TBENCH_HARNESS:
            raise ValueError(f"Unexpected Terminal-Bench harness for {key}")
        if key in runs:
            if runs[key][0] == run:
                raise ValueError(f"Duplicate Vals result for {key}")
            if runs[key][0] > run:
                continue
        runs[key] = (run, fields)
        slugs[key] = slug
    if not runs:
        raise ValueError(f"No tracked models at {url}")
    if url == TBENCH_URL:
        return updated, slugs, {"tbench": {k: _number(r["Score"], "%") for k, (_, r) in runs.items()}}
    return updated, slugs, {
        "vals_index": {k: _number(r["Accuracy"], "%") for k, (_, r) in runs.items()},
        "vals_cost_per_test": {k: _number(r["Cost / Test"], "$") for k, (_, r) in runs.items()},
    }


def collect(raw, fetch, only=None):
    """Stage the selected board, or the pair for callers requesting an atomic import."""
    sources = {s["id"]: s for s in raw["sources"]}
    changes, messages = [], []
    for sid, url in (("vals", VALS_URL), ("tbench", TBENCH_URL)):
        if only and sid != only:
            continue
        source = sources[sid]
        if source["url"] != url:
            raise ValueError(f"{sid} source changed. Review the benchmark version before collecting.")
        updated, slugs, metrics = _read(fetch(url), url, raw["models"])
        previous = date.fromisoformat(source["board_date"])
        if updated < previous:
            messages.append(f"{sid}: ignored older board ({updated}, have {previous})")
            continue
        changed = 0
        for name, scores in metrics.items():
            old = raw["scores"][name]
            missing = old.keys() - scores.keys()
            if missing:
                raise ValueError(f"{name} missing tracked results for {sorted(missing)}")
            changed += sum(old.get(k) != v for k, v in scores.items())
        if changed or updated > previous:
            messages.append(f"{sid}: {updated}, {changed} changed values")
        changes.append((source, updated, metrics, slugs, changed or updated > previous))
    for source, updated, metrics, slugs, changed in changes:
        if changed:
            source.update(board_date=updated.isoformat(), status="used", read_how="fetch")
        for name, scores in metrics.items():
            if changed:
                raw["scores"][name].update(scores)
            record(raw, fetch, name, slugs, config(source["id"], updated.isoformat()))
    return messages
