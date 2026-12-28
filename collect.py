"""Preview or stage a validated refresh from supported public feeds."""
import argparse
import copy
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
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
from provenance import RecordingFetch
from collectors import livebench, openrouter, providers, rankings, specialists, vals
from validate_data import read_json, validate_inputs

HOSTS = {"livebench.ai", "www.vals.ai", "openrouter.ai"}
LIMIT = 12 * 1024 * 1024
SOURCES = {"livebench": livebench, "vals": vals, "tbench": vals, "rankings": rankings, "prices": openrouter,
           "programbench": specialists, "webapps": specialists, "excel": specialists, "providers": providers}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError(f"Unexpected redirect from {req.full_url}")


def fetch(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in HOSTS:
        raise ValueError("Unsupported source URL")
    request = Request(url, headers={"User-Agent": "AI-Leaderboard/1.0 (+https://github.com/bryanhodges/ai-leaderboard)"})
    token = os.environ.get("OPENROUTER_API_KEY")
    if token and url.startswith(openrouter.URL + "/") and parts.path.endswith("/endpoints"):
        request.add_unredirected_header("Authorization", "Bearer " + token)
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


def refresh(root, names, now, *, write=False, download=fetch, keep_going=False):
    """Validate each feed on a disposable copy. Strict by default for local runs."""
    path = root / "raw.json"
    original = read_json(path)
    watch = read_json(root / "watchlist.json")
    history = read_json(root / "history.json")
    validate_inputs(original, watch, history)
    today = now.astimezone(timezone.utc).date().isoformat()
    local = central_time(now)
    if today < original["read_on"] or local.date().isoformat() < original.get("edition_date", ""):
        raise ValueError("Cannot roll back the snapshot or edition date")
    raw = original
    fetch_observed = RecordingFetch(download, now)
    succeeded = 0
    for name in dict.fromkeys(names):
        module = SOURCES[name]
        args = ()
        if module in (providers, openrouter):
            args = (today,)
        elif module in (vals, specialists):
            args = (name,)
        draft = copy.deepcopy(raw)
        try:
            messages = module.collect(draft, fetch_observed, *args)
            if draft != raw:
                previous = {s["id"]: s.get("board_date") or "" for s in raw["sources"]}
                for source in draft["sources"]:
                    board = source.get("board_date") or ""
                    old = previous.get(source["id"], "")
                    if board != old and not old <= board <= today:
                        raise ValueError(f"Unexpected date for {source['id']}: {board}")
                # Operational metadata does not create a synthetic day of rankings.
                if name != "providers":
                    draft.update(read_on=today, edition_date=local.date().isoformat(),
                                 edition="Morning" if local.hour < 12 else "Afternoon")
                validate_inputs(draft, watch, history)
        except (Exception, SystemExit) as exc:
            # Isolate unexpected parser errors too. build.validate_raw raises
            # SystemExit on invalid values. Interrupts must still stop the job.
            if not keep_going:
                raise
            print(f"[{name}] skipped, retaining previous observations: {type(exc).__name__} {exc}")
            continue
        succeeded += 1
        raw = draft
        for line in messages or ["unchanged"]:
            print(f"[{name}] {line}")

    if not succeeded:
        raise ValueError("No selected feed passed validation")
    if raw == original:
        print("No changes.")
        return False

    validate_inputs(raw, watch, history)
    for metric, scores in raw["scores"].items():
        old = original["scores"].get(metric, {})
        for key in sorted(scores.keys() | old.keys()):
            if old.get(key) != scores.get(key):
                print(f"  {metric} {key}: {old.get(key)} -> {scores.get(key)}")

    if write:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            draft = Path(tmp) / "raw.json"
            draft.write_text(json.dumps(raw, indent=1, allow_nan=False), encoding="utf-8", newline="\n")
            draft.replace(path)
        print("Updated raw.json. Run python -I release_audit.py --base HEAD --write before rebuilding. See TRUST.md.")
    else:
        print("Preview only. Use --write to update raw.json.")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="append", choices=SOURCES,
                        help="Select one or more feeds by repeating this flag. Defaults to all.")
    parser.add_argument("--write", action="store_true", help="Replace raw.json only after validation.")
    parser.add_argument("--keep-going", action="store_true", help="Keep validated feeds if another feed fails.")
    args = parser.parse_args()
    try:
        refresh(ROOT, args.source or SOURCES, datetime.now(timezone.utc), write=args.write, keep_going=args.keep_going)
    except (ValueError, KeyError, OSError, HTTPException) as exc:
        sys.exit(f"Collection failed. No update published. {exc}")
