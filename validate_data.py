"""Offline preflight for a refresh. Optionally rebuild and compare committed data."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))  # Allow python -I, matching the build commands.
import build
import build_web
import provenance


def read_json(path):
    """Reject duplicate keys (silently overwritten by json.load) and non-finite numbers."""
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate key {key!r}")
            obj[key] = value
        return obj

    def finite(s):
        number = float(s)
        if not build.is_number(number):
            raise ValueError(f"non-finite number {s}")
        return number

    try:
        obj = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique,
                         parse_constant=finite, parse_float=finite)
    except ValueError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name}: expected a JSON object")
    return obj


def records(data, key, filename):
    items = data.get(key)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError(f"{filename}: {key} must be a list of objects")
    return items


def require_text(row, where, *keys):
    for key in keys:
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"{where}: missing or invalid {key}")


def check_url(row, where):
    require_text(row, where, "url")
    url = row["url"]
    try:
        parts = urlsplit(url)
        if (not url.startswith("https://") or not parts.hostname or parts.username is not None
                or any(c.isspace() for c in url) or "\\" in url or parts.port == 0):
            raise ValueError
    except ValueError:
        raise ValueError(f"{where}: expected a valid HTTPS URL") from None


def check_date(value, where, latest=None):
    parsed = build.parse_date(value)
    if parsed is None or parsed.date().isoformat() != value:
        raise ValueError(f"{where}: invalid YYYY-MM-DD date {value!r}")
    if latest and value > latest:
        raise ValueError(f"{where}: {value} is later than {latest}")


def validate_specs(raw):
    specs = raw.get("model_specs", {})
    if not isinstance(specs, dict):
        raise ValueError("raw.json: model_specs must be an object")
    for key, spec in specs.items():
        where = f"raw.json model_specs[{key}]"
        if key not in raw["models"] or not isinstance(spec, dict):
            raise ValueError(f"{where}: expected specs for a known model")
        require_text(spec, where, "provider_id")
        parts = spec["provider_id"].split("/")
        if len(parts) != 2 or not all(parts) or any(c.isspace() for c in spec["provider_id"]):
            raise ValueError(f"{where}: provider_id must be maker/model")
        if type(spec.get("context_tokens")) is not int or spec["context_tokens"] <= 0:
            raise ValueError(f"{where}: context_tokens must be a positive integer")
        for name in ("inputs", "features"):
            if not isinstance(spec.get(name), list) or not all(isinstance(v, str) and v.strip() for v in spec[name]):
                raise ValueError(f"{where}: {name} must be a list of strings")
        check_date(spec.get("checked"), f"{where} checked")


def check_number(value, where, maximum=None):
    if not build.is_number(value) or value < 0 or (maximum is not None and value > maximum):
        raise ValueError(f"{where}: invalid measurement {value!r}")


def validate_provider_stats(raw):
    stats = raw.get("provider_stats", {})
    if not isinstance(stats, dict):
        raise ValueError("raw.json: provider_stats must be an object")
    for key, sample in stats.items():
        where = f"raw.json provider_stats[{key}]"
        if key not in raw.get("model_specs", {}) or not isinstance(sample, dict):
            raise ValueError(f"{where}: expected a snapshot for a known route")
        check_date(sample.get("date"), where)  # Independent of the benchmark snapshot.
        routes = records(sample, "routes", where)
        if not routes:
            raise ValueError(f"{where}: empty provider list")
        seen = set()
        for route in routes:
            require_text(route, where, "provider")
            name = route["provider"].strip().casefold()
            if name in seen or not name.isprintable():
                raise ValueError(f"{where}: duplicate or invalid provider {name!r}")
            seen.add(name)
            for field in ("uptime", "latency_ms", "tokens_s"):
                if route.get(field) is not None:
                    check_number(route[field], f"{where} {field}", 100 if field == "uptime" else None)


def validate_task_costs(raw):
    costs = raw.get("task_costs", {})
    expected = raw["scores"].keys() & {"programbench", "webapps", "excel"}
    if not isinstance(costs, dict) or costs.keys() != expected:
        raise ValueError("raw.json: task_costs must match the task benchmarks in scores")
    for metric, prices in costs.items():
        # An unsuccessful task can have no published cost. Never treat a missing rate as free.
        if not isinstance(prices, dict) or prices.keys() - raw["scores"][metric].keys():
            raise ValueError(f"raw.json task_costs[{metric}]: model IDs must have scores")
        for key, price in prices.items():
            check_number(price, f"raw.json task_costs[{metric}][{key}]")


def validate_references(raw):
    refs = raw.get("references", {})
    if not isinstance(refs, dict) or refs.keys() - {"swe", "swt"}:
        raise ValueError("raw.json: invalid references")
    for name, ref in refs.items():
        where = f"raw.json references[{name}]"
        if not isinstance(ref, dict) or not isinstance(ref.get("results"), dict) or not ref["results"]:
            raise ValueError(f"{where}: expected benchmark results")
        require_text(ref, where, "title")
        check_url(ref, where)
        check_date(ref.get("date"), where, raw["read_on"])
        if name == "swe":
            for field in ("tasks", "runs"):
                if type(ref.get(field)) is not int or ref[field] < 1:
                    raise ValueError(f"{where}: invalid {field}")
        else:
            require_text(ref, where, "harness")
        for key, row in ref["results"].items():
            label = f"{where}[{key}]"
            if key not in raw["models"] or not isinstance(row, dict):
                raise ValueError(f"{label}: expected results for a known model")
            if name == "swe":
                require_text(row, label, "effort")
                check_number(row.get("pass_at_3"), f"{label} pass_at_3", 100)
                check_number(row.get("resolved"), f"{label} resolved", row["pass_at_3"])
                check_number(row.get("cost_per_problem"), f"{label} cost_per_problem")
            else:
                for field in ("success", "coverage_gain"):
                    check_number(row.get(field), f"{label} {field}", 100)


def validate_daily_prices(history, snapshot):
    if "meta" not in history:
        return
    entries = [m.get("value") for m in records(history, "meta", "history.json")
               if m.get("label") == "Daily prices"]
    if not entries:
        return  # Older histories only tracked rankings.
    label = "history.json Daily prices"
    if len(entries) != 1 or not isinstance(entries[0], dict):
        raise ValueError(f"{label}: expected one object keyed by date")
    for day, models in entries[0].items():
        check_date(day, label, snapshot)
        if not isinstance(models, dict):
            raise ValueError(f"{label}[{day}]: expected an object keyed by model")
        for key, price in models.items():
            where = f"{label}[{day}][{key}]"
            if not isinstance(key, str) or not key.strip() or not isinstance(price, dict):
                raise ValueError(f"{where}: expected a model id and price record")
            require_text(price, where, "source")
            for field in ("price_in", "price_out"):
                if not build.is_number(price.get(field)) or price[field] < 0:
                    raise ValueError(f"{where}: missing or invalid {field}")
            if price.get("source_date") is not None:
                check_date(price["source_date"], f"{where} source_date", day)


def validate_inputs(raw, watch, history):
    sources = records(raw, "sources", "raw.json")
    items = records(watch, "items", "watchlist.json")
    for key in ("scores", "arena_boards", "price_sources"):
        if not isinstance(raw.get(key), dict):
            raise ValueError(f"raw.json: {key} must be an object")
    build.validate_raw(raw)
    build.validate_watchlist(items)
    snapshot = raw["read_on"]
    edition = raw.get("edition_date") or snapshot
    check_date(snapshot, "raw.json read_on")
    check_date(edition, "raw.json edition_date")
    for key, model in raw["models"].items():
        require_text(model, f"raw.json models[{key}]", "name", "org")
    validate_specs(raw)
    validate_provider_stats(raw)
    validate_task_costs(raw)
    validate_references(raw)

    scores = raw["scores"]
    boards = build.SCORED_METRICS | {"openrouter_tokens_t"}
    unknown = scores.keys() - boards - {"price_in", "price_out"}
    if unknown:
        raise ValueError(f"raw.json: unknown score metrics {sorted(unknown)}")
    owners, by_id = {}, {}
    for i, source in enumerate(sources):
        require_text(source, f"raw.json sources[{i}]", "id", "name", "status")
        sid = source["id"]
        where = f"raw.json source {sid}"
        if sid in by_id:
            raise ValueError(f"{where}: duplicate source id")
        by_id[sid] = source
        check_url(source, where)
        metrics = source.get("metrics")
        if not isinstance(metrics, list) or not all(isinstance(m, str) for m in metrics):
            raise ValueError(f"{where}: expected a list of metrics")
        if metrics or source.get("board_date"):
            check_date(source.get("board_date"), f"{where} board_date", snapshot if metrics else None)
        for metric in metrics:
            if metric not in boards or metric not in scores:
                raise ValueError(f"{where}: unknown or missing score metric {metric!r}")
            if metric in owners:
                raise ValueError(f"{where}: {metric} already belongs to {owners[metric]}")
            owners[metric] = sid
    missing = (boards & scores.keys()) - owners.keys()
    if missing:
        raise ValueError(f"raw.json: no dated source for {sorted(missing)}")
    for metric in build.ELO_METRICS & scores.keys():
        board = raw["arena_boards"].get(metric)
        if (not isinstance(board, dict) or not isinstance(board.get("impute"), bool)
                or not build.is_number(board.get("median")) or not build.is_number(board.get("cutoff"))
                or not 0 < board["cutoff"] <= board["median"]):
            raise ValueError(f"raw.json: invalid median, cutoff or impute for {metric}")

    price_in, price_out = scores.get("price_in", {}), scores.get("price_out", {})
    unpaired = price_in.keys() ^ price_out.keys()
    if unpaired:
        raise ValueError(f"raw.json: incomplete input/output price pairs for {sorted(unpaired)}")
    mismatch = price_in.keys() ^ raw["price_sources"].keys()
    if mismatch:
        raise ValueError(f"raw.json: price_sources and prices disagree for {sorted(mismatch)}")
    require_text(raw["price_sources"], "raw.json price_sources", *price_in)
    for key, vendor in raw["price_sources"].items():
        # Match the source lookup used by the low-price component in build.py.
        if not by_id.get(f"{vendor.lower()}_prices", {}).get("board_date"):
            raise ValueError(f"raw.json price_sources[{key}]: missing dated price source for {vendor!r}")
    for i, other in enumerate(records(raw, "openrouter_other", "raw.json")):
        where = f"raw.json openrouter_other[{i}]"
        require_text(other, where, "model")
        if not build.is_number(other.get("tokens_week_t")) or other["tokens_week_t"] < 0:
            raise ValueError(f"{where}: invalid tokens_week_t")

    provenance.validate(raw)
    titles = set()
    for i, item in enumerate(records(raw, "news", "raw.json")):
        where = f"raw.json news[{i}]"
        require_text(item, where, "org", "title", "detail", "source_name")
        check_date(item.get("date"), where, edition)
        check_url(item, where)
        if item.get("kind") not in ("launch", "price", "research", "product"):
            raise ValueError(f"{where}: unknown news kind")
        key = (item["org"].strip().casefold(), item["title"].strip().casefold())
        if key in titles:
            raise ValueError(f"{where}: duplicate news for {item['org']}")
        titles.add(key)
    for item in items:
        where = f"watchlist.json {item['key']}"
        require_text(item, where, "key", "model", "org", "expected", "basis", "source_name")
        check_date(item.get("added"), where, edition)
        check_url(item, where)
        if item.get("status") not in ("confirmed", "reported", "rumored"):
            raise ValueError(f"{where}: unknown watchlist status")
        if item["status"] == "confirmed" and not build.official(item):
            raise ValueError(f"{where}: confirmed requires an official source for this maker")
        if item.get("expected_by"):
            basis = item.get("window_basis")
            if item["status"] != "confirmed" or not isinstance(basis, str) or not basis.strip():
                raise ValueError(f"{where}: countdown requires an official dated window and window_basis")
            check_date(item["expected_by"], f"{where} expected_by")
        if not isinstance(item.get("model_key", ""), str):
            raise ValueError(f"{where}: invalid model_key")

    validate_daily_prices(history, snapshot)
    snapshots = set()
    for row in records(history, "rows", "history.json"):
        require_text(row, "history.json", "id", "model", "org")
        check_date(row.get("date"), "history.json", snapshot)
        key = (row["date"], row["id"])
        if key in snapshots:
            raise ValueError(f"history.json: duplicate snapshot {key}")
        snapshots.add(key)


def comparable(path):
    data = read_json(path)
    if path.name == "models.json":
        for meta in records(data, "meta", path.name):
            if meta.get("label") == "Built":
                meta.pop("value", None)
    return data


def check_generated(root):
    """Run the deployment commands in a fresh directory without writing to the checkout."""
    with tempfile.TemporaryDirectory() as td:
        target = Path(td)
        for name in ("raw.json", "watchlist.json", "history.json", "index.html", "release.json"):
            shutil.copyfile(root / name, target / name)
        for script in ("build.py", "build_web.py"):
            subprocess.run([sys.executable, "-I", str(root / script)], cwd=target, check=True)
        paths = ["history.json"] + [f"out/{name}.json" for name in build_web.DATASETS]
        changed = [name for name in paths if comparable(root / name) != comparable(target / name)]
        if changed:
            raise ValueError(f"Run python -I build.py and commit updated data: {', '.join(changed)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-generated", action="store_true", help="also rebuild and check outputs")
    args = parser.parse_args()
    try:
        validate_inputs(*(read_json(ROOT / name) for name in ("raw.json", "watchlist.json", "history.json")))
        print("Input validation passed.", flush=True)
        if args.check_generated:
            check_generated(ROOT)
            print("Generated datasets match the checkout.")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
