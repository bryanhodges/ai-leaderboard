"""Verify a replayable release, optionally comparing it with a Git baseline."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import build
import provenance
from validate_data import check_date, check_url, read_json, records, require_text, validate_inputs

METHOD = ("build.py", "stability.py", "provenance.py", "benchmark_sources.py")
INPUTS = ("raw.json", "watchlist.json", "history.json")
RELEASE = "release.json"


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def fingerprint(data):
    return digest(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False))


def version(release):
    name = release.get("methodology_version")
    if not isinstance(name, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", name):
        raise ValueError("methodology_version must have three numeric components")
    return tuple(map(int, name.split(".")))


def check_log(release, previous):
    current = version(release)
    if previous:
        prior = version(previous)
        if current < prior:
            raise ValueError("Cannot decrease methodology_version")
        if current == prior and any(previous["hashes"].get(k) != release["hashes"][k] for k in METHOD):
            raise ValueError("Bump methodology_version when changing scoring or provenance code")
    for key, fields in (("corrections", ("date", "subject", "detail")), ("exceptions", ("id", "reason"))):
        old = previous.get(key, [])
        entries = records(release, key, RELEASE)
        if entries[:len(old)] != old:
            raise ValueError(f"{key} is append-only")
        for entry in entries:
            require_text(entry, key, *fields, "source_url")
            check_url({"url": entry["source_url"]}, key)
            if key == "corrections":
                check_date(entry["date"], key)
    ids = [e["id"] for e in release["exceptions"]]
    if any(not re.fullmatch(r"[a-f0-9]{20}", key) for key in ids):
        raise ValueError("Use the exact exception ID from the audit")
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate exception ID")


def measurements(raw):
    return {
        **raw["scores"],
        **{f"{metric}_cost_per_test": values for metric, values in raw.get("task_costs", {}).items()},
        "provider_stats": {k: v["routes"] for k, v in raw.get("provider_stats", {}).items()},
    }


def large_change(metric, old, new):
    if metric in build.PERCENT_METRICS or metric == "aa_index":
        return abs(new - old) >= 10
    if metric in build.ELO_METRICS:
        return abs(new - old) >= 100
    fraction = 0.25 if metric in ("price_in", "price_out") else 0.5
    return old != new and abs(new - old) >= old * fraction


def compare_inputs(old, new, flag):
    """Require evidence even for small changes. Existing unobserved values may stay unchanged."""
    for field in ("read_on", "edition_date"):
        if (new.get(field) or new["read_on"]) < (old.get(field) or old["read_on"]):
            raise ValueError(f"{field} moved backwards")
    for key in old["models"].keys() - new["models"].keys():
        flag("removed models", key)
    for key in old.get("model_specs", {}).keys() - new.get("model_specs", {}).keys():
        flag("removed specifications", key)
    for key in old["models"].keys() & new["models"].keys():
        for section, fields in (("models", ("org", "name")), ("model_specs", ("provider_id", "native_id"))):
            for field in fields:
                before = old.get(section, {}).get(key, {}).get(field)
                after = new.get(section, {}).get(key, {}).get(field)
                if before and before != after:
                    flag("changed model identities", f"{key}/{field} {before} -> {after}")
    sources = {s["id"]: s for s in new["sources"]}
    refreshed = set()
    for before in old["sources"]:
        sid = before["id"]
        after = sources.get(sid)
        if after is None:
            flag("removed sources", sid)
            continue
        if (after.get("board_date") or "") < (before.get("board_date") or ""):
            flag("older sources", f"{sid} {before['board_date']} -> {after.get('board_date')}")
        if before["url"] != after["url"] or set(before["metrics"]) != set(after["metrics"]):
            flag("changed sources", f"{sid} {before['url']} {before['metrics']} -> {after['url']} {after['metrics']}")
        if (before.get("board_date"), before["url"]) != (after.get("board_date"), after["url"]):
            refreshed.add(sid)

    prices = provenance.prices(old)
    for key, record in provenance.prices(new).items():
        status = record["status"]
        if status in ("conflict", "stale") and status != prices.get(key, {}).get("status"):
            flag("price warnings", f"{key} {status}: {record['reason']}")

    prior, candidate = measurements(old), measurements(new)
    publishers = {m: s["id"] for s in new["sources"] for m in s["metrics"]}
    for m in new.get("task_costs", {}):
        publishers[f"{m}_cost_per_test"] = publishers[m]
    missing = []
    for metric in prior.keys() | candidate.keys() | old.get("observations", {}).keys():
        before, after = prior.get(metric, {}), candidate.get(metric, {})
        old_obs = old.get("observations", {}).get(metric, {})
        new_obs = new.get("observations", {}).get(metric, {})
        for key in before.keys() - after.keys():
            flag("removed measurements", f"{metric}/{key}")
        for key in old_obs.keys() - new_obs.keys():
            flag("removed observations", f"{metric}/{key}")
        for key, value in after.items():
            # A newer board date must never make an untouched legacy value look fresh.
            changed = before.get(key) != value or publishers.get(metric) in refreshed
            if key in old_obs and key in new_obs:
                left, right = old_obs[key], new_obs[key]
                if right["observed_at"] < left["observed_at"]:
                    raise ValueError(f"Observation moved backwards: {metric}/{key}")
                # Even valid alternative runs can have different evaluation conditions.
                # Review them and require a fresh observation even if the score is identical.
                for field in ("source_id", "source_model", "config"):
                    if left.get(field) != right.get(field):
                        changed = True
                        flag("changed measurement identity",
                             f"{metric}/{key} {field} {left.get(field)!r} -> {right.get(field)!r}")
            if metric in ("price_in", "price_out"):
                vendor = new["price_sources"][key]
                changed |= old["price_sources"].get(key) != vendor or vendor.lower() + "_prices" in refreshed
            if metric == "provider_stats":
                changed |= old.get(metric, {}).get(key, {}).get("date") != new[metric][key]["date"]
            if not changed:
                continue
            # validate_inputs also checks source identity, dates and recorded values.
            # Canonical UTC timestamps compare lexicographically.
            if key not in new_obs or (key in old_obs and new_obs[key]["observed_at"] <= old_obs[key]["observed_at"]):
                missing.append(f"{metric}/{key}")
            if metric != "provider_stats" and key in before and large_change(metric, before[key], value):
                flag("large measurements", f"{metric}/{key} {before[key]} -> {value}")
    if missing:
        raise ValueError("Changed measurements need fresh observations: " + ", ".join(sorted(missing)))


def ranks(outputs):
    data = {}
    for row in outputs["models"]["rows"]:
        for cat in build.CATS:
            if row.get(cat + "_rank") is not None:
                data[(cat, row["id"])] = row[cat + "_rank"]
    for row in outputs["jobs"]["rows"]:
        data[("job/" + row["job"], row["id"])] = row["rank"]
    return data


def compare_outputs(old, new, flag):
    before, after = ranks(old), ranks(new)
    for category, key in before.keys() | after.keys():
        a, b = before.get((category, key)), after.get((category, key))
        label = f"{category}/{key} {a} -> {b}"
        if a != b and 1 in (a, b):
            flag("leader changes", label)
        elif b is None:
            flag("lost ranks", label)
        elif a is not None and abs(a - b) >= 5:
            flag("rank moves", label)

    def active(outputs):
        return {s["id"] for s in outputs["sources"]["rows"] if s["scored"]}

    for sid in active(old) - active(new):
        flag("boards no longer scored", sid)


def history_by_day(history):
    days = {}
    for row in history["rows"]:
        days.setdefault(row["date"], {})[row["id"]] = row
    yield "ranks", days
    for label in ("Daily prices", "Board dates by day"):
        yield label, next((m["value"] for m in history["meta"] if m["label"] == label), {})


def compare_history(old, new, today, flag):
    """Exclude the editable current day and the normal rolling retention boundary."""
    previous = dict(history_by_day(old))
    for label, days in history_by_day(new):
        prior = previous[label]
        keep = set(sorted(set(prior) | ({today} & days.keys()))[-build.KEEP_DAYS:])
        for day in (keep | days.keys()) - {today}:
            if prior.get(day) != days.get(day):
                flag("history edits", f"{label}/{day} {fingerprint(days.get(day))[:20]}")


def git_base(root, revision):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root).decode("utf-8")
    sha = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()

    def load(path):
        return json.loads(git("show", sha + ":" + path))
    release = load(RELEASE) if git("ls-tree", sha, "--", RELEASE) else {}
    outputs = {name: load(f"out/{name}.json") for name in ("models", "jobs", "sources")}
    return release, load("raw.json"), load("history.json"), outputs


def review(release, previous, alerts, baseline):
    """Each exception covers exactly one group of changes to this candidate."""
    accepted = {e["id"] for e in release["exceptions"][len(previous.get("exceptions", [])):]}
    required = set()
    for group, items in sorted(alerts.items()):
        key = fingerprint([baseline, group, sorted(items)])[:20]
        print(f"{'Reviewed' if key in accepted else 'Review'} {key} ({group}): {', '.join(sorted(items))}")
        required.add(key)
    if "history edits" in alerts and release["corrections"] == previous.get("corrections", []):
        raise ValueError("Historical changes require an appended correction")
    if accepted != required:
        raise ValueError("Correct flagged data or document each exact review ID in release.json. "
                         f"Unreviewed: {sorted(required - accepted)}. Unused: {sorted(accepted - required)}. See TRUST.md.")


def audit(root, base=None, write=False):
    if write and not base:
        raise ValueError("--write requires --base, e.g. --base HEAD")
    release = read_json(root / RELEASE)
    raw, watch, history = (read_json(root / path) for path in INPUTS)
    validate_inputs(raw, watch, history)
    with tempfile.TemporaryDirectory() as td:
        target = Path(td)
        for path in (*INPUTS, RELEASE):
            shutil.copyfile(root / path, target / path)
        subprocess.run([sys.executable, "-I", str(root / "build.py")], cwd=td,
                       stdout=subprocess.DEVNULL, check=True)
        # History is also an input. Hash the final retained version to allow sealing before build.py.
        hashes = {path: digest((root / path).read_text(encoding="utf-8"))
                  for path in (*METHOD, "raw.json", "watchlist.json")}
        hashes["history.json"] = digest((target / "history.json").read_text(encoding="utf-8"))
        candidate = dict(release, hashes=hashes)
        candidate.pop("snapshot_id", None)
        candidate["snapshot_id"] = fingerprint(candidate)
        previous, old_raw, old_history, old_outputs = git_base(root, base) if base else ({}, None, None, None)
        check_log(candidate, previous)
        if base:
            alerts = {}

            def flag(group, item):
                alerts.setdefault(group, []).append(item)

            compare_inputs(old_raw, raw, flag)
            outputs = {name: read_json(target / "out" / f"{name}.json") for name in old_outputs}
            compare_outputs(old_outputs, outputs, flag)
            compare_history(old_history, read_json(target / "history.json"), raw["read_on"], flag)
            review(candidate, previous, alerts, previous.get("snapshot_id") or fingerprint(old_raw))
    if write:
        with tempfile.TemporaryDirectory(dir=root) as td:
            path = Path(td) / RELEASE
            path.write_text(json.dumps(candidate, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            path.replace(root / RELEASE)
    elif candidate != release or digest((root / "history.json").read_text(encoding="utf-8")) != hashes["history.json"]:
        raise ValueError("Stale snapshot. Run release_audit.py --base HEAD --write and build.py. See TRUST.md.")
    print(f"Methodology {candidate['methodology_version']} / snapshot {candidate['snapshot_id']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Compare with this Git revision, e.g. HEAD or origin/main")
    parser.add_argument("--write", action="store_true", help="Update release.json after a successful audit")
    args = parser.parse_args()
    try:
        audit(ROOT, args.base, args.write)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
