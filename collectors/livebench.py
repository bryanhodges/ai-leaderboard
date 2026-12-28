"""Collect the public LiveBench 2.0 release tables from https://livebench.ai/."""
import csv
import io
import json
import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from provenance import record

URL = "https://livebench.ai/"
SUITES = {
    "long_agentic": "lb_agentic", "reasoning": "lb_reasoning", "coding": "lb_coding",
    "browser": "lb_browser", "data_analysis": "lb_data", "research": "lb_research",
    "design": "lb_design",
}
ALIASES = {
    "claude-fable-5.2": "fable-5.2",
    "claude-haiku-5.5": "haiku-5.5",
    "claude-opus-5.5": "opus-5.5",
    "claude-opus-5.6": "opus-5.6",
    "claude-sonnet-5.5": "sonnet-5.5",
    "claude-sonnet-5.6": "sonnet-5.6",
    "ergo-1.0": "amazon-ergo",
    "muse-wonder-1.0": "muse-wonder",
    "mistral-large-4-0": "mistral-large-4",
    "nemotron-super-vl-3.5": "nemotron-3.5-super-vl",
}


def _release(fetch):
    # The public app lists the releases in a JSON array. Never run downloaded JS
    # or follow arbitrary URLs from the page.
    html = fetch(URL).decode("utf-8")
    scripts = re.findall(r'src="(?:\./|/)?(static/js/main\.[a-f0-9]+\.js)"', html)
    if len(scripts) != 1:
        raise ValueError("Expected one LiveBench app bundle")
    app = fetch(URL + scripts[0]).decode("utf-8")
    arrays = re.findall(r'\["[0-9]{8}"(?:,\s*"[0-9]{8}")*\]', app)
    if len(arrays) != 1:
        raise ValueError("Expected one LiveBench release list")
    dates = [datetime.strptime(d, "%Y%m%d").date() for d in json.loads(arrays[0])]
    opened = set(re.findall(r'"([\w.-]+)":\{displayName:[^{}]*?,openweight:!0(?=[,}])', app))
    return max(dates), opened


def _weights(data):
    categories = json.loads(data, parse_int=float)
    if not isinstance(categories, dict):
        raise ValueError("Invalid LiveBench categories")
    weights = categories.pop("_overall_weights", None)
    if not isinstance(weights, dict) or weights.keys() - categories.keys():
        raise ValueError("Invalid LiveBench weights")
    result = {}
    for label, columns in categories.items():
        weight = weights.get(label, 1.0)
        if not isinstance(weight, float) or not 0 < weight < math.inf:
            raise ValueError("Invalid LiveBench weight")
        if not isinstance(columns, list) or len(columns) != 1 or not isinstance(columns[0], str):
            raise ValueError("Unexpected LiveBench suite format")
        result[columns[0]] = weight
    if len(categories) != len(SUITES) or result.keys() != SUITES.keys():
        raise ValueError("LiveBench suites changed")
    return result


def _table(data, *, cost=False):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
    required = {"model", *SUITES}
    if cost:
        required.update("nq_" + name for name in SUITES)
    rows = {}
    try:
        fields = reader.fieldnames or []
        if not required.issubset(fields) or len(fields) != len(set(fields)):
            raise ValueError("Unexpected LiveBench CSV columns")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("Incomplete LiveBench row")
            slug = row["model"]
            if slug in rows or not re.fullmatch(r"[a-zA-Z0-9._-]+", slug):
                raise ValueError("Duplicate or invalid LiveBench model ID")
            rows[slug] = row
    except csv.Error as exc:
        raise ValueError("Invalid LiveBench CSV") from exc
    return rows


def _fixed(value, precision):
    # Match the board's JavaScript toFixed, including rounding ties upward.
    try:
        return float(Decimal.from_float(value).quantize(Decimal(precision), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:
        raise ValueError("Invalid LiveBench result") from exc


def _metrics(row, cost, weights):
    scores = {name: float(row[name]) for name in weights}
    spend = [float(cost[name]) for name in weights]
    counts = [float(cost["nq_" + name]) for name in weights]
    if not all(0 <= score <= 100 for score in scores.values()):
        raise ValueError("Invalid LiveBench percentage")
    if not all(0 <= value < math.inf for value in spend):
        raise ValueError("Invalid LiveBench cost")
    if not math.isfinite(sum(counts)) or not all(q.is_integer() and q > 0 for q in counts):
        raise ValueError("Invalid LiveBench question count")
    # Overall uses suite weights. Cost per question instead uses actual question
    # counts and is divided by the two-decimal success rate before display.
    mean = sum(scores[k] * w for k, w in weights.items()) / sum(weights.values())
    overall = _fixed(mean, "0.01")
    if not 0 < overall <= 100:
        raise ValueError("Invalid LiveBench overall")
    result = {SUITES[k]: _fixed(v, "0.1") for k, v in scores.items()}
    result["lb_overall"] = _fixed(overall, "0.1")
    result["lb_cost_per_success"] = _fixed(sum(spend) / sum(counts) / overall * 100, "0.001")
    return result


def collect(raw, fetch):
    """Stage a complete release, including additions to the current release."""
    source = next(s for s in raw["sources"] if s["id"] == "lb")
    if source["url"] != URL:
        raise ValueError("LiveBench source changed")
    previous = date.fromisoformat(source["board_date"])
    updated, opened = _release(fetch)
    if updated < previous:
        return [f"lb: ignored older board ({updated}, have {previous})"]
    base = URL + f"data/{updated:%Y%m%d}/"
    weights = _weights(fetch(base + "categories.json"))
    table = _table(fetch(base + "table.csv"))
    costs = _table(fetch(base + "cost.csv"), cost=True)
    if table.keys() != costs.keys():
        raise ValueError("LiveBench score and cost tables disagree")
    results, slugs, untracked, check_open = {}, {}, [], []
    for slug, row in table.items():
        matches = {slug, ALIASES.get(slug)} & raw["models"].keys()
        if len(matches) > 1:
            raise ValueError(f"Ambiguous LiveBench model {slug}")
        if not matches:
            untracked.append(slug)
            continue
        key = matches.pop()
        if key in results:
            raise ValueError(f"Multiple LiveBench results for {key}")
        if slug in opened and not raw["models"][key]["open"]:
            check_open.append(key)
        slugs[key] = slug
        results[key] = _metrics(row, costs[slug], weights)
    if not results:
        raise ValueError("No tracked LiveBench models")
    changed = 0
    for name in (*SUITES.values(), "lb_overall", "lb_cost_per_success"):
        old = raw["scores"][name]
        missing = old.keys() - results.keys()
        if missing:
            raise ValueError(f"{name} missing tracked results for {sorted(missing)}")
        changed += sum(old.get(key) != result[name] for key, result in results.items())
    messages = []
    if changed or updated > previous:
        for key, result in results.items():
            for name, value in result.items():
                raw["scores"][name][key] = value
        source.update(board_date=updated.isoformat(), read_how="fetch", status="used",
                      note="Seven suites, weighted Overall and cost per successful task from LiveBench 2.0.")
        messages.append(f"lb: {updated}, {changed} changed values")
    for name in (*SUITES.values(), "lb_overall", "lb_cost_per_success"):
        record(raw, fetch, name, slugs, "LiveBench 2.0 · seven-suite release " + updated.isoformat())
    if check_open:
        messages.append(f"lb: review open weights for {', '.join(sorted(check_open))}")
    if untracked:
        messages.append(f"lb: skipped untracked IDs {', '.join(sorted(untracked))}")
    return messages
