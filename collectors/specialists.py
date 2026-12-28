"""Import individual Vals AI task scores and the corresponding test costs."""
from datetime import date
import re

from collectors import vals
from provenance import record

BOARDS = {
    "webapps": {
        "name": "Vibe Code Bench v1.1.1",
        "url": "https://www.vals.ai/benchmarks/vibe-code-v1-1-1",
        "used_for": "Web and UI building",
        "note": "Vals AI web app scores using OpenHands. Costs are USD per test.",
    },
    "programbench": {
        "name": "ProgramBench",
        "url": "https://www.vals.ai/benchmarks/programbench",
        "used_for": "Coding agents, Test automation and QA",
        "note": "Vals AI measures how accurately a model reproduces program behavior. Costs are USD per test where reported.",
    },
    "excel": {
        "name": "Excel Modeling Benchmark v1.1",
        "url": "https://www.vals.ai/benchmarks/emb-v1-1",
        "used_for": "Data analysis",
        "note": "Vals AI financial modeling tasks in Excel. Costs are USD per test.",
    },
}

# Some specialist boards include additional models. Keep versions explicit.
MODEL_IDS = {
    **vals.MODEL_IDS,
    "anthropic_claude-fable-5-1": "fable-5.1",
    "anthropic_claude-opus-4-7": "opus-4.7",
    "google_gemini-3.8-flash": "gemini-3.8-flash",
    "google_gemini-4-argon": "gemini-4-argon",
    "grok_grok-4.7": "grok-4.7",
    "meta_muse_spark_1_3": "muse-spark-1.3",
    "openai_gpt-6-astra": "gpt-6-astra",
    "openai_gpt-6-luna": "gpt-6-luna",
    "xiaomi_mimo-v2.6-pro": "mimo-v2.6-pro",
}


def _read(data, name, models):
    page = vals.Leaderboard(BOARDS[name]["url"])
    page.feed(data.decode("utf-8"))
    page.close()
    if not page.complete or len(page.rows) < 2 or len(page.dates) != 1 or not isinstance(page.dates[0], str):
        raise ValueError(f"Missing complete {name} leaderboard or dataset date")
    updated = date.fromisoformat(page.dates[0])
    if updated.isoformat() != page.dates[0]:
        raise ValueError(f"Invalid {name} dataset date")
    headers = page.rows[0][1]
    metric = "Score" if name == "webapps" else "Accuracy"
    required = {"Model", metric, "Cost / Test"}
    if name == "webapps":
        required.add("Harness")
    if not required.issubset(headers) or len(set(headers)) != len(headers):
        raise ValueError(f"Unexpected {name} columns")

    runs, slugs, scores, costs = {}, {}, {}, {}
    for slug, cells in page.rows[1:]:
        if not slug or len(cells) != len(headers):
            raise ValueError(f"Incomplete {name} row")
        key = MODEL_IDS.get(slug)
        run = date.min
        # As on the Vals Index, use only the latest dated Ergo result.
        ergo = re.fullmatch(r"amazon_ergo-1\.0-(\d{4}-\d{2}-\d{2})", slug)
        if ergo:
            key = "amazon-ergo"
            run = date.fromisoformat(ergo[1])
            if run > updated:
                raise ValueError(f"Ergo run postdates {name}")
        if key not in models:
            continue
        fields = dict(zip(headers, cells))
        if name == "webapps" and fields["Harness"] != "OpenHands":
            raise ValueError(f"Unexpected {name} harness for {key}")
        if run in runs.setdefault(key, set()):
            raise ValueError(f"Duplicate {name} result for {key}")
        runs[key].add(run)
        if run < max(runs[key]):
            continue
        slugs[key] = slug
        scores[key] = vals._number(fields[metric], "%")
        # A dash means Vals did not publish a price, even for a measured zero.
        if fields["Cost / Test"] == "-":
            costs.pop(key, None)
        else:
            costs[key] = vals._number(fields["Cost / Test"], "$")
    if not scores:
        raise ValueError(f"No tracked {name} measurements")
    return updated.isoformat(), slugs, scores, costs


def collect(raw, fetch, name):
    """Stage one board. Do not overwrite another specialist's data or dates."""
    spec = BOARDS[name]
    sources = [s for s in raw["sources"] if s["id"] == name]
    source = sources[0] if sources else None
    if len(sources) > 1 or source and (source["url"] != spec["url"] or source["metrics"] != [name]):
        raise ValueError(f"Review changed {name} source before collecting")
    updated, slugs, scores, costs = _read(fetch(spec["url"]), name, raw["models"])
    if source and updated < source["board_date"]:
        return [f"{name}: ignored older board ({updated}, have {source['board_date']})"]

    previous = raw["scores"].get(name, {})
    old_costs = raw.get("task_costs", {}).get(name, {})
    missing = (previous.keys() - scores.keys()) | (old_costs.keys() - costs.keys())
    if missing:
        raise ValueError(f"{name} missing tracked results or costs for {sorted(missing)}")
    unchanged = source and updated == source["board_date"] and scores == previous and costs == old_costs

    if source is None:
        source = {"id": name, **spec, "metrics": [name]}
        raw["sources"].append(source)
    if not unchanged:
        source.update(board_date=updated, status="used", read_how="fetch")
        raw["scores"][name] = scores
        raw.setdefault("task_costs", {})[name] = costs
    config = spec["name"] + (" · OpenHands" if name == "webapps" else "")
    record(raw, fetch, name, slugs, config)
    if costs:
        record(raw, fetch, name + "_cost_per_test", {k: slugs[k] for k in costs}, config)
    if unchanged:
        return []
    return [f"{name}: {updated}, {len(scores)} scores, {len(costs)} costs"]
