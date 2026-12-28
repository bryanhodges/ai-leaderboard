"""Collect the public Vals AI leaderboard tables and their dataset dates."""
import json
import math
import re
from datetime import date
from html.parser import HTMLParser

from provenance import record

VALS_URL = "https://www.vals.ai/benchmarks/vals_index"
TBENCH_URL = "https://www.vals.ai/benchmarks/terminal-bench-4-1"

# Exact /models/ slugs. A display name can refer to several different runs.
# In particular Mistral Large 4 Preview and the open release are separate rows.
MODEL_IDS = {
    "alibaba_qwen4-max": "qwen4-max",
    "anthropic_claude-fable-5-2": "fable-5.2",
    "anthropic_claude-haiku-5-5": "haiku-5.5",
    "anthropic_claude-opus-5-5": "opus-5.5",
    "anthropic_claude-opus-5-6": "opus-5.6",
    "anthropic_claude-sonnet-5-5": "sonnet-5.5",
    "anthropic_claude-sonnet-5-6": "sonnet-5.6",
    "baseten_nemotron-3.5-super-vl-120b-a12b": "nemotron-3.5-super-vl",
    "deepseek_deepseek-v4.1-flash-1017": "deepseek-v4.1-flash-1017",
    "deepseek_deepseek-v4.1-flash-1214": "deepseek-v4.1-flash-1214",
    "google_gemini-4-carbon": "gemini-4-carbon",
    "google_gemini-4-hydrogen": "gemini-4-hydrogen",
    "google_gemini-4-neon": "gemini-4-neon",
    "google_gemini-helium": "gemini-helium",
    "kimi_kimi-k3.1-pro": "kimi-k3.1-pro",
    "meta_muse-ember-1-1": "muse-ember-1.1",
    "meta_muse-glimmer-1.5-30b": "muse-glimmer-1.5",
    "meta_muse-wonder": "muse-wonder",
    "meta_muse-wonder-full": "muse-wonder-full",
    "minimax_minimax-m3.1-flash": "minimax-m3.1-flash",
    "minimax_minimax-m4": "minimax-m4",
    "mistralai_mistral-5-flash": "mistral-5-flash",
    "mistralai_mistral-5-nano": "mistral-5-nano",
    "mistralai_mistral-large-4-oss": "mistral-large-4",
    "openai_gpt-6.1-sol": "gpt-6.1-sol",
    "openai_gpt-6.1-terra": "gpt-6.1-terra",
    "openai_gpt-6.2-astra": "gpt-6.2-astra",
    "openai_gpt-6.2-sol": "gpt-6.2-sol",
    "openai_gpt-6.3-astra": "gpt-6.3-astra",
    "stepfun_step-5-preview": "step-5",
    "tencent_hy4": "tencent-hy4",
    "thinkingmachines_inkling-2-mini": "inkling-2-mini",
    "thinkingmachines_inkling-2-small": "inkling-2-small",
    "zai_glm-5.3-flash": "glm-5.3-flash",
    "zai_glm-5.4": "glm-5.4",
}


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
        key = MODEL_IDS.get(slug)
        run = date.min
        # The undated Ergo entry is an older, separate run. Never fall back to it.
        ergo = re.fullmatch(r"amazon_ergo-1\.0-(\d{4}-\d{2}-\d{2})", slug)
        if ergo:
            key = "amazon-ergo"
            run = date.fromisoformat(ergo[1])
            if run > updated:
                raise ValueError("Vals Ergo run is newer than the dataset")
        if key not in models:
            continue
        if url == TBENCH_URL and fields["Harness"] != "Mini-SWE-agent":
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
        config = "Terminal-Bench 4.1 · Mini-SWE-agent" if source["id"] == "tbench" else "Vals Index"
        for name, scores in metrics.items():
            if changed:
                raw["scores"][name].update(scores)
            record(raw, fetch, name, slugs, config)
    return messages
