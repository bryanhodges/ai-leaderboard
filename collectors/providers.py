"""OpenRouter provider snapshots for display only. Each model has its own check date."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http.client import HTTPException
import json
import math
import re
from time import monotonic

from .openrouter import URL, _unique_fields
from provenance import record

MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*")
FIELDS = ("uptime_last_1d", "latency_last_30m", "throughput_last_30m")


def _metric(endpoint, field):
    value = endpoint.get(field)
    if field != "uptime_last_1d" and value is not None:
        if not isinstance(value, dict):
            raise ValueError(f"invalid {field} percentiles")
        value = value.get("p50")
    if value is None:
        return None
    if (type(value) not in (int, float) or not 0 <= value < math.inf
            or (field == "uptime_last_1d" and value > 100)):
        raise ValueError(f"invalid {field}")
    return value


def _routes(payload, model_id):
    document = json.loads(payload, object_pairs_hook=_unique_fields)
    data = document.get("data") if isinstance(document, dict) else None
    if not isinstance(data, dict) or data.get("id") != model_id:
        raise ValueError("unmatched model")
    endpoints = data.get("endpoints")
    if not isinstance(endpoints, list) or not endpoints:
        raise ValueError("no endpoints")
    routes = {}
    for endpoint in endpoints:
        if not isinstance(endpoint, dict) or endpoint.get("model_id", model_id) != model_id:
            raise ValueError("unmatched endpoint")
        name, tag = endpoint.get("provider_name"), endpoint.get("tag", "")
        if not isinstance(name, str) or not name.strip() or not isinstance(tag, str):
            raise ValueError("invalid provider name or tag")
        # The same provider may serve standard, regional and priority routes.
        label = name.strip() + (f" ({tag})" if "/" in tag else "")
        if label in routes or not label.isprintable() or not any(k in endpoint for k in FIELDS):
            raise ValueError("ambiguous or incomplete endpoint")
        # OpenRouter PublicEndpoint defines p50 TTFT in ms, throughput in tokens/s.
        # Anonymous responses often omit these percentiles. Never infer them from uptime.
        uptime, latency, throughput = (_metric(endpoint, field) for field in FIELDS)
        routes[label] = {"provider": label, "uptime": uptime, "latency_ms": latency, "tokens_s": throughput}
    return [routes[label] for label in sorted(routes)]


def collect(raw, fetch, today):
    """Refresh independent routes in bounded batches. Failed models retain their last observation."""
    if date.fromisoformat(today).isoformat() != today:
        raise ValueError("Expected YYYY-MM-DD for provider retrieval")
    previous = raw.get("provider_stats", {})
    if any(day["date"] > today for day in previous.values()):
        raise ValueError("Provider retrieval predates existing statistics")
    targets = {key: spec.get("provider_id") for key, spec in raw.get("model_specs", {}).items()}
    if not targets:
        return []
    if any(not isinstance(s, str) or not MODEL_ID.fullmatch(s) for s in targets.values()):
        raise ValueError("Invalid OpenRouter provider_id")
    if len(set(targets.values())) != len(targets):
        raise ValueError("Duplicate OpenRouter provider_id")

    # Stop starting requests after two minutes if the service is unavailable.
    deadline = monotonic() + 120

    def read(key):
        model_id = targets[key]
        if monotonic() >= deadline:
            return None, "time budget exhausted"
        try:
            data = fetch(f"{URL}/{model_id}/endpoints")
            return _routes(data, model_id), None
        except (ValueError, OSError, HTTPException) as exc:
            return None, str(exc)

    stats = {key: row for key, row in previous.items() if key in targets}
    failures, matched = [], {}
    keys = sorted(targets)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key, (routes, error) in zip(keys, pool.map(read, keys)):
            if routes is None:
                failures.append(f"{key}: {error}")
            else:
                stats[key] = {"date": today, "routes": routes}
                matched[key] = targets[key]
    checked = len(keys) - len(failures)
    if not checked:
        raise ValueError(f"No provider snapshots passed validation. {failures[0]}")
    raw["provider_stats"] = stats
    record(raw, fetch, "provider_stats", matched,
           "OpenRouter endpoints · 24h uptime, 30m median latency and throughput")
    if stats == previous and not failures:
        return []
    return [f"{checked}/{len(keys)} models checked on {today}, {len(failures)} skipped", *failures]
