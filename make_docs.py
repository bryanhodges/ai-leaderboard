"""Write the dashboard's store documents as JSON files, ready for db_write_files.

Run:  python3 -I make_docs.py <out_dir> models=<url> sources=<url> history=<url> changes=<url> labs=<url> jobs=<url> news=<url> upcoming=<url> [--page]
  out_dir   an empty folder in your working directory (not /tmp)
  name=url  the /_blob/... url upload_asset gave for out/<name>.json, one per dataset
  --page    also write index.json (files/index.html) from index.html in this folder

Writes datasets_<name>.json for each dataset given, meta.json, and with --page index.json.
Reads raw.json from the current folder for the date. On a daily refresh write the
datasets with op "update" (ifVersion from db_get); a dataset that does not exist
yet is written with op "set" and no ifVersion.
"""
import json
import os
import sys
from datetime import datetime, timezone

DATASETS = {
    "models": ("Model rankings", "Combined rankings worked out by build.py from public leaderboard scores read on {date}."),
    "sources": ("Leaderboards checked", "Each public board read, its date, and whether it feeds the scores."),
    "history": ("Daily history", "One row per model per daily refresh, kept by build.py, with each day's scores and ranks."),
    "changes": ("What changed", "Rank moves, new models and board updates since the previous refresh, worked out by build.py."),
    "labs": ("Makers", "Each maker's best model and how many of its models are in the top 10, worked out by build.py."),
    "jobs": ("Best model for each job", "Each model's fit for jobs like test automation, coding agents and cheap bulk work, worked out by build.py from the board scores."),
    "upcoming": ("Expected releases", "Models announced, reported or rumored to be coming, with the expected date and how solid it is, kept by the daily refresh from watchlist.json."),
    "news": ("Releases and news", "Model launches, price changes and notable research from the last 30 days, read from news pages by the daily refresh, each with its source link."),
}


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return
    out, rest = args[0], args[1:]
    if out.startswith("-"):
        raise SystemExit(f"expected output directory first, got '{out}'")
    page = False
    urls = {}
    for arg in rest:
        if arg == "--page":
            page = True
        elif "=" in arg:
            name, u = arg.split("=", 1)
            if name not in DATASETS:
                raise SystemExit(f"unknown dataset {name}")
            if name in urls:
                raise SystemExit(f"duplicate dataset {name}")
            if not u.startswith("/_blob/"):
                raise SystemExit("blob urls must start with /_blob/")
            urls[name] = u
        else:
            raise SystemExit(f"unrecognized argument '{arg}' (expected name=/_blob/... or --page)")
    if not urls and not page:
        raise SystemExit("nothing to write: pass at least one dataset=<url> or --page")
    os.makedirs(out, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open("raw.json", encoding="utf-8") as f:
        date = json.load(f)["read_on"]
    schedule = ("Rebuilt every morning by a scheduled task that re-reads each public board, "
                "updates the hand-recorded scores and reruns build.py.")
    docs = {"meta.json": {"title": "AI model leaderboard", "lang": "en"}}
    for name, u in urls.items():
        title, desc = DATASETS[name]
        docs[f"datasets_{name}.json"] = {
            "title": title,
            "description": desc.format(date=date),
            "source": {"kind": "file", "url": u, "name": f"{name}.json", "format": "json"},
            "updated": {"at": now, "by": "Claude"},
            "schedule": schedule,
            "staleAfterHours": 48,
        }
    if page:
        here = os.path.dirname(os.path.abspath(__file__))
        src = "index.html" if os.path.exists("index.html") else os.path.join(here, "index.html")
        with open(src, encoding="utf-8") as f:
            docs["index.json"] = {"text": f.read()}
    for name, doc in docs.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            json.dump(doc, f)
    print("wrote", ", ".join(sorted(docs)), "to", out)


if __name__ == "__main__":
    main()
