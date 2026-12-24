"""Preview or stage a validated refresh from supported public feeds."""
import argparse
import copy
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from collectors import livebench, openrouter, rankings, vals
from validate_data import read_json, validate_inputs

HOSTS = {"livebench.ai", "www.vals.ai", "openrouter.ai"}
LIMIT = 12 * 1024 * 1024
SOURCES = {"livebench": livebench, "vals": vals, "rankings": rankings, "prices": openrouter}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError(f"Unexpected redirect from {req.full_url}")


def fetch(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in HOSTS:
        raise ValueError("Unsupported source URL")
    request = Request(url, headers={"User-Agent": "AI-Leaderboard/1.0 (+https://github.com/bryanhodges/ai-leaderboard)"})
    for attempt in range(3):
        try:
            with build_opener(NoRedirect()).open(request, timeout=25) as response:
                data = response.read(LIMIT + 1)
                if response.status != 200 or not data or len(data) > LIMIT:
                    raise ValueError(f"Unexpected response from {url}")
                return data
        except HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError, HTTPException):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def central_time(utc):
    try:
        return utc.astimezone(ZoneInfo("America/Chicago"))
    except ZoneInfoNotFoundError:
        # Python on Windows may lack the IANA database. US rules since 2007.
        def sunday(month, day, hour):
            start = datetime(utc.year, month, day, hour, tzinfo=timezone.utc)
            return start + timedelta(days=(6 - start.weekday()) % 7)
        summer = sunday(3, 8, 8) <= utc < sunday(11, 1, 7)
        return utc.astimezone(timezone(timedelta(hours=-5 if summer else -6)))


def refresh(root, names, now, *, write=False, download=fetch):
    """Apply the entire selection or leave all inputs untouched."""
    path = root / "raw.json"
    original = read_json(path)
    watch = read_json(root / "watchlist.json")
    history = read_json(root / "history.json")
    validate_inputs(original, watch, history)
    today = now.astimezone(timezone.utc).date().isoformat()
    local = central_time(now)
    if today < original["read_on"] or local.date().isoformat() < original.get("edition_date", ""):
        raise ValueError("Cannot roll back the snapshot or edition date")
    raw = copy.deepcopy(original)
    for name in dict.fromkeys(names):
        module = SOURCES[name]
        args = (today,) if name == "prices" else ()
        messages = module.collect(raw, download, *args)
        for line in messages or ["unchanged"]:
            print(f"[{name}] {line}")

    if raw == original:
        print("No changes.")
        return False

    previous = {s["id"]: s.get("board_date") or "" for s in original["sources"]}
    for source in raw["sources"]:
        board = source.get("board_date") or ""
        if board != previous[source["id"]] and not previous[source["id"]] <= board <= today:
            raise ValueError(f"Unexpected date for {source['id']}: {board}")
    raw.update(read_on=today, edition_date=local.date().isoformat(),
               edition="Morning" if local.hour < 12 else "Afternoon")
    validate_inputs(raw, watch, history)
    for metric, scores in raw["scores"].items():
        old = original["scores"][metric]
        for key in sorted(scores.keys() | old.keys()):
            if old.get(key) != scores.get(key):
                print(f"  {metric} {key}: {old.get(key)} -> {scores.get(key)}")

    if write:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            draft = Path(tmp) / "raw.json"
            draft.write_text(json.dumps(raw, indent=1, allow_nan=False), encoding="utf-8", newline="\n")
            draft.replace(path)
        print("Updated raw.json. Run python -I build.py to rebuild the snapshot.")
    else:
        print("Preview only. Use --write to update raw.json.")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="append", choices=SOURCES,
                        help="Select one or more feeds by repeating this flag. Defaults to all.")
    parser.add_argument("--write", action="store_true", help="Replace raw.json only after validation.")
    args = parser.parse_args()
    try:
        refresh(ROOT, args.source or SOURCES, datetime.now(timezone.utc), write=args.write)
    except (ValueError, KeyError, OSError, HTTPException) as exc:
        sys.exit(f"Collection failed. No update published. {exc}")
