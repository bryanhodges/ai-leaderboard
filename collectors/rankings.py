"""Read the weekly top ten from OpenRouter's public rankings page."""
from datetime import date, datetime
from html.parser import HTMLParser
import json
import math
import re

from provenance import record

URL = "https://openrouter.ai/rankings"
CAPTION = "Model rankings by tokens processed"
SIZE = 10
ROUTE = re.compile(r"https://openrouter\.ai/([\w.-]+/[\w.:-]+)", re.ASCII)

# Keep the dashboard's labels for variants easily confused with tracked models.
LABELS = {
    "deepseek/deepseek-v4.1-flash": "DeepSeek V4.1 Flash (base)",
    "tencent/hy4-flash": "Hy4 flash (Tencent)",
}


class Rankings(HTMLParser):
    """The JSON-LD lists exact routes. The accessible table supplies usage."""
    def __init__(self):
        super().__init__()
        self.pages, self.lists, self.tables = [], [], []
        self.text = self.tag = self.rows = self.row = None

    def handle_starttag(self, tag, attrs):
        metadata = tag == "script" and dict(attrs).get("type") == "application/ld+json"
        cell = self.rows is not None and tag in ("td", "th")
        if metadata or cell or tag == "caption":
            if self.tag is not None:
                raise ValueError("Malformed OpenRouter rankings markup")
            self.tag, self.text = tag, ""
        elif self.rows is not None and tag == "tr":
            if self.row is not None:
                raise ValueError("Unclosed OpenRouter row")
            self.row = []

    def handle_data(self, data):
        if self.tag:
            self.text += data

    def handle_endtag(self, tag):
        if tag == self.tag:
            value = self.text
            self.tag = self.text = None
            if tag == "script":
                obj = json.loads(value)
                if isinstance(obj, dict):
                    if obj.get("@type") == "CollectionPage" and obj.get("url") == URL:
                        self.pages.append(obj)
                    if obj.get("@type") == "ItemList" and obj.get("@id") == URL + "#leaderboard":
                        self.lists.append(obj)
            elif tag == "caption":
                if value.strip() == CAPTION:
                    self.rows = []
            elif self.row is not None:
                self.row.append(" ".join(value.split()))
            else:
                raise ValueError("OpenRouter cell outside a row")
        elif self.rows is not None and tag == "tr":
            if self.row is None or self.tag:
                raise ValueError("Malformed OpenRouter row")
            self.rows.append(self.row)
            self.row = None
        elif self.rows is not None and tag == "table":
            if self.row is not None:
                raise ValueError("Incomplete OpenRouter table")
            self.tables.append(self.rows)
            self.rows = None


def _read(data):
    parser = Rankings()
    parser.feed(data.decode("utf-8"))
    parser.close()
    if any(len(group) != 1 for group in (parser.pages, parser.lists, parser.tables)):
        raise ValueError("Missing or ambiguous OpenRouter rankings")
    modified = parser.pages[0].get("dateModified")
    if not isinstance(modified, str) or not modified.endswith("Z"):
        raise ValueError("Missing OpenRouter UTC snapshot date")
    updated = datetime.fromisoformat(modified).date()
    board, rows = parser.lists[0], parser.tables[0]
    items = board.get("itemListElement")
    if (board.get("name") != "Top LLMs by weekly token usage on OpenRouter"
            or board.get("numberOfItems") != SIZE or not isinstance(items, list)
            or len(items) != SIZE or len(rows) != SIZE + 1):
        raise ValueError("Expected a complete weekly OpenRouter top ten")
    if rows[0] != ["Rank", "Model", "Author", "tokens processed", "Change"]:
        raise ValueError("Unexpected OpenRouter ranking columns")

    results = {}
    previous = math.inf
    for rank, (item, row) in enumerate(zip(items, rows[1:]), 1):
        if not isinstance(item, dict) or len(row) != len(rows[0]):
            raise ValueError("Incomplete OpenRouter entry")
        position, name, author, tokens, _ = row
        # A footnote in the visible table is absent from the matching JSON-LD
        # name. Accept only that exact suffix and keep all identity checks.
        if name.endswith(" *") and name[:-2] == item.get("name"):
            name = name[:-2]
        link = item.get("item")
        route = ROUTE.fullmatch(link) if isinstance(link, str) else None
        if (not route or item.get("@type") != "ListItem"
                or route[1] in results or route[1].split("/")[0] != author
                or position != str(rank) or item.get("position") != rank
                or item.get("name") != name or not name or any(c in name for c in "<>/")):
            raise ValueError(f"Conflicting OpenRouter identity at rank {rank}")
        count = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([TBM]) tokens", tokens)
        if not count:
            raise ValueError(f"Invalid OpenRouter token count at rank {rank}")
        total = float(count[1]) / {"T": 1, "B": 1000, "M": 1_000_000}[count[2]]
        if not math.isfinite(total) or not 0 < total <= previous:
            raise ValueError("OpenRouter totals must be positive and in descending order")
        results[route[1]] = (name, total)
        previous = total
    return updated, results


def collect(raw, fetch):
    """Replace the weekly snapshot as a unit. Models can leave the top ten."""
    source = next(s for s in raw["sources"] if s["id"] == "openrouter")
    if source["url"] != URL:
        raise ValueError("OpenRouter rankings source changed")
    previous = date.fromisoformat(source["board_date"])
    updated, results = _read(fetch(URL))
    if updated < previous:
        return [f"openrouter: ignored older board ({updated}, have {previous})"]

    specs = raw.get("model_specs", {})
    old = raw["scores"]["openrouter_tokens_t"]
    keys = {spec["provider_id"]: key for key, spec in specs.items()}
    if len(keys) != len(specs) or old.keys() - specs.keys():
        raise ValueError("Missing or duplicate OpenRouter provider IDs")
    scores, other = {}, []
    for route, (name, total) in results.items():
        if route in keys:
            scores[keys[route]] = total
        else:
            other.append({"model": LABELS.get(route, name), "tokens_week_t": total})
    if not scores:
        raise ValueError("No tracked OpenRouter models")
    unchanged = updated == previous and scores == old and other == raw["openrouter_other"]
    if not unchanged:
        raw["scores"]["openrouter_tokens_t"] = scores
        raw["openrouter_other"] = other
        source.update(board_date=updated.isoformat(), read_how="fetch", status="used",
                      note=f"Top 10 by tokens processed in the week ending {updated}.")
    record(raw, fetch, "openrouter_tokens_t", {k: specs[k]["provider_id"] for k in scores},
           "OpenRouter weekly top ten · trillions of tokens", replace=True)
    if unchanged:
        return []
    return [f"openrouter: {updated}, {len(scores)} tracked models and {len(other)} other models"]
