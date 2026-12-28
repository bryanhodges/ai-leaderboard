"""Per-measurement receipts and quote checks. No network access or implicit timestamps.

raw["observations"][metric][model_id] records the observed value, source_id,
source_url, board_date, observed_at (UTC), source_model and config. Native
quotes use the exact documented model_specs[model_id].native_id from the
maker's pricing page. Never substitute an aggregator slug for a native ID.
"""
from copy import deepcopy
from datetime import date, datetime, timezone
import re

import benchmark_sources

PRICE_METRICS = ("price_in", "price_out")
PRICE_URLS = {
    "OpenRouter": "https://openrouter.ai/api/v1/models",
    "Anthropic": "https://platform.claude.com/docs/en/about-claude/pricing",
    "DeepSeek": "https://api-docs.deepseek.com/quick_start/pricing",
}
PRICE_CONFIG = "Base prompt and completion rates in USD per million tokens"
RANKINGS_URL = "https://openrouter.ai/rankings"
RANKINGS_CONFIG = "OpenRouter weekly top ten · trillions of tokens"
PROVIDERS_CONFIG = "OpenRouter endpoints · 24h uptime, 30m median latency and throughput"
STALE_DAYS = 45


class RecordingFetch:
    """The refresh command supplies the UTC collection time alongside its downloader."""

    def __init__(self, download, now):
        self.download = download
        self.observed_at = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def __call__(self, url):
        return self.download(url)


def _measurement(raw, metric, key):
    if metric == "provider_stats":
        stats = raw["provider_stats"][key]
        route = raw["model_specs"][key]["provider_id"]
        return stats["routes"], "providers", f"{PRICE_URLS['OpenRouter']}/{route}/endpoints", stats["date"]
    if metric.endswith("_cost_per_test") and metric.removesuffix("_cost_per_test") in raw.get("task_costs", {}):
        metric = metric.removesuffix("_cost_per_test")
        value = raw["task_costs"][metric][key]
    else:
        value = raw["scores"][metric][key]
    if metric in PRICE_METRICS:
        sid = raw["price_sources"][key].lower() + "_prices"
        source = next(s for s in raw["sources"] if s["id"] == sid)
    else:
        source = next(s for s in raw["sources"] if metric in s.get("metrics", []))
    return value, source["id"], source["url"], source["board_date"]


def record(raw, fetch, metric, source_models, config, *, replace=False):
    """Record only rows the parser has just matched. Direct parser calls lack a clock."""
    if not isinstance(fetch, RecordingFetch):
        return
    observed = raw.setdefault("observations", {})
    if replace:  # Weekly top ten can lose models between snapshots.
        observed[metric] = {}
    rows = observed.setdefault(metric, {})
    for key, source_model in source_models.items():
        value, source_id, url, board_date = _measurement(raw, metric, key)
        rows[key] = {"value": deepcopy(value), "source_id": source_id, "source_url": url,
                     "board_date": board_date, "observed_at": fetch.observed_at,
                     "source_model": source_model, "config": config}


def _price_route(raw, key, url):
    vendor = raw["price_sources"][key]
    if PRICE_URLS.get(vendor) != url:
        return None
    if vendor == "OpenRouter":
        field, pattern = "provider_id", r"[\w.-]+/[\w.:-]+"
    else:
        if raw["models"][key]["org"] != vendor:
            return None
        field, pattern = "native_id", r"[\w.:-]+(?: [\w.:-]+)*"
    specs = raw.get("model_specs", {})
    route = specs.get(key, {}).get(field)
    if not isinstance(route, str) or not re.fullmatch(pattern, route, re.ASCII):
        return None
    if any(spec.get(field) == route and k != key for k, spec in specs.items()):
        return None
    return route


def observation(raw, metric, key):
    """Return an exact receipt only if it still describes the published measurement."""
    try:
        row = raw["observations"][metric][key]
        if key not in raw["models"] or not isinstance(row, dict):
            return None
        value, sid, url, day = _measurement(raw, metric, key)
        if (row["source_id"] != sid or row["source_url"] != url or row["board_date"] != day
                or row["value"] != value or isinstance(row["value"], bool)):
            return None
        for field in ("config", "source_model"):
            if not isinstance(row[field], str) or not row[field].strip() or not row[field].isprintable():
                return None
        timestamp = row["observed_at"]
        instant = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
        if instant.strftime("%Y-%m-%dT%H:%M:%SZ") != timestamp:
            return None
        observed = instant.date().isoformat()
        if day > observed or (metric != "provider_stats" and observed > raw["read_on"]):
            return None
        if metric in PRICE_METRICS:
            if day != observed or row["source_model"] != _price_route(raw, key, url):
                return None
            if sid == "openrouter_prices" and row["config"] != PRICE_CONFIG:
                return None
        elif metric in ("provider_stats", "openrouter_tokens_t"):
            if row["source_model"] != raw["model_specs"][key]["provider_id"]:
                return None
            if metric == "provider_stats":
                if day != observed or row["config"] != PROVIDERS_CONFIG:
                    return None
            elif sid != "openrouter" or url != RANKINGS_URL or row["config"] != RANKINGS_CONFIG:
                return None
        elif not benchmark_sources.matches(metric, key, row, raw["models"]):
            return None
        return row
    except (KeyError, StopIteration, TypeError, ValueError):
        return None


def _pair(raw, key):
    left, right = (observation(raw, metric, key) for metric in PRICE_METRICS)
    if left and right and all(left[k] == right[k] for k in ("source_model", "observed_at", "config")):
        return left
    return None


def validate(raw):
    """Legacy values can lack receipts. Present receipts must be complete and exact."""
    observed = raw.get("observations", {})
    if not isinstance(observed, dict):
        raise ValueError("raw.json: observations must be an object")
    runs = {}
    for metric, rows in observed.items():
        if not isinstance(rows, dict) or not rows:
            raise ValueError(f"raw.json observations[{metric}]: expected model records")
        for key in rows:
            row = observation(raw, metric, key)
            if not row:
                raise ValueError(f"raw.json observations[{metric}][{key}]: invalid or mismatched observation")
            if metric in benchmark_sources.METRIC_SOURCE:
                # A board's scores and costs must come from the same upstream run.
                pair = row["source_id"], key
                if runs.setdefault(pair, row["source_model"]) != row["source_model"]:
                    raise ValueError(f"raw.json observations[{metric}][{key}]: inconsistent benchmark run")
    for key in observed.get("price_in", {}).keys() | observed.get("price_out", {}).keys():
        if not _pair(raw, key):
            raise ValueError(f"raw.json observations[{key}]: missing or mismatched price pair")


def prices(raw):
    """Classify quotes as of this snapshot, preserving uncertainty about legacy values."""
    sources = {s["id"]: s for s in raw.get("sources", [])}
    result = {}
    for key, vendor in raw.get("price_sources", {}).items():
        source = sources.get(vendor.lower() + "_prices", {})
        day = source.get("board_date")
        released = raw.get("models", {}).get(key, {}).get("released")
        quote = _pair(raw, key)
        if day and released and day < released:
            status, reason = "conflict", "The price source predates the model release."
        elif day and day > raw["read_on"]:
            status, reason = "conflict", "The price source postdates this snapshot."
        elif day and (date.fromisoformat(raw["read_on"]) - date.fromisoformat(day)).days > STALE_DAYS:
            status, reason = "stale", "The price source is more than 45 days old."
        elif quote:
            status, reason = "verified", "Both rates match a dated observation for this exact route."
        else:
            status, reason = "unverified", "No matched, timestamped input and output quote for this route."
        result[key] = {"status": status, "reason": reason, "source_url": source.get("url"),
                       "route": quote["source_model"] if quote else None,
                       "config": quote["config"] if quote else None,
                       "observed_at": quote["observed_at"] if quote else None}
    return result
