"""Collect base token prices for the models explicitly priced by OpenRouter."""
from datetime import date
from decimal import Decimal, DecimalException
import json
import math
import re

from provenance import PRICE_CONFIG, PRICE_METRICS, PRICE_URLS, record


URL = PRICE_URLS["OpenRouter"]


def _unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate field in OpenRouter catalog")
    return record


def _per_million(value, route, field):
    # A negative sentinel means no fixed token price. Never turn it into a free rate.
    text = str(value)
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text):
        try:
            rate = Decimal(text)
            price = float(rate * 1_000_000)
            if math.isfinite(price) and (price > 0 or rate == 0):
                return int(price) if price.is_integer() else price
        except DecimalException:
            pass
    raise ValueError(f"Invalid OpenRouter {field} price for {route}: {value!r}")


def collect(raw, fetch, today):
    """Apply a complete, unambiguous set of quotes, or leave the input untouched."""
    targets = {}
    for key, source in raw["price_sources"].items():
        if source != "OpenRouter":
            continue
        route = raw["model_specs"].get(key, {}).get("provider_id")
        if not isinstance(route, str) or not route or route in targets:
            raise ValueError(f"Missing or ambiguous OpenRouter provider_id for {key}")
        targets[route] = key
    if not targets:
        return []

    sources = [s for s in raw["sources"] if s["id"] == "openrouter_prices"]
    if len(sources) != 1:
        raise ValueError("Expected one openrouter_prices source")
    source = sources[0]
    retrieved = date.fromisoformat(today)
    if retrieved.isoformat() != today:
        raise ValueError("Expected YYYY-MM-DD for OpenRouter retrieval")
    if retrieved < date.fromisoformat(source["board_date"]):
        raise ValueError("OpenRouter retrieval predates existing prices")

    payload = json.loads(fetch(URL), parse_float=Decimal, object_pairs_hook=_unique_fields)
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Unexpected OpenRouter model catalog")
    quotes = {}
    for entry in payload["data"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError("Missing OpenRouter model ID")
        route = entry["id"]
        if route not in targets:
            continue
        if route in quotes:
            raise ValueError(f"Duplicate OpenRouter model: {route}")
        pricing = entry.get("pricing")
        if not isinstance(pricing, dict):
            raise ValueError(f"Missing OpenRouter pricing for {route}")
        quotes[route] = (_per_million(pricing.get("prompt"), route, "prompt"),
                         _per_million(pricing.get("completion"), route, "completion"))
    missing = targets.keys() - quotes.keys()
    if missing:
        raise ValueError(f"Missing OpenRouter models: {sorted(missing)}")

    metadata = {
        "name": "OpenRouter list prices", "url": URL, "board_date": today,
        "status": "used", "read_how": "fetch",
        "note": "Base prompt and completion rates from the OpenRouter models API, "
                "converted to USD per million tokens. The date is when prices were retrieved.",
    }
    inputs, outputs = raw["scores"]["price_in"], raw["scores"]["price_out"]
    changed = sum((inputs.get(key), outputs.get(key)) != quotes[route] for route, key in targets.items())
    unchanged = not changed and all(source.get(k) == v for k, v in metadata.items())
    for route, key in targets.items():
        inputs[key], outputs[key] = quotes[route]
    source.update(metadata)
    routes = {key: route for route, key in targets.items()}
    for metric in PRICE_METRICS:
        record(raw, fetch, metric, routes, PRICE_CONFIG)
    if unchanged:
        return []
    return [f"openrouter_prices: {today}, {len(targets)} models checked, {changed} changed"]
