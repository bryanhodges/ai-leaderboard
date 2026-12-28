"""Import individual Vals AI task scores and the corresponding test costs."""
from datetime import date

from benchmark_sources import BOARDS, WEBAPPS_HARNESS, config, vals_model
from collectors import vals
from provenance import record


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
        key, run = vals_model(slug, updated, specialist=True)
        if key not in models:
            continue
        fields = dict(zip(headers, cells))
        if name == "webapps" and fields["Harness"] != WEBAPPS_HARNESS:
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
    settings = config(name, updated)
    record(raw, fetch, name, slugs, settings)
    if costs:
        record(raw, fetch, name + "_cost_per_test", {k: slugs[k] for k in costs}, settings)
    if unchanged:
        return []
    return [f"{name}: {updated}, {len(scores)} scores, {len(costs)} costs"]
