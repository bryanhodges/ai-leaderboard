"""Leaderboard Lab v1. Grade recorded model answers offline, as data only."""
import argparse
import itertools
import json
import math
from pathlib import Path
import statistics
import sys

SUITE = "leaderboard-lab-v1"

PROMPTS = {
    "qa": """A booking service has one reservation in room A, minutes [10,20).
Intervals include their start and exclude their end. Only overlapping bookings in
the same room conflict. The service reports that A [5,10) conflicts but A [20,25)
does not. A [9,11) conflicts. B [10,20) does not. Diagnose the faulty boundary
and design a minimal regression suite for the corrected behavior.
Return only JSON with keys "boundary" (the candidate field "start" or "end")
and "tests" (up to six rows [room, start, end, expected_conflict]). Room must
be "A" or "B", times must be whole minutes from 0 through 30 with start < end,
and the expected result must be a boolean. Exercise both touching edges,
a true overlap and a separated booking in room A, plus an overlap in room B.""",

    "coding": """Repair the shipping service's JSON rule table. It matches ANY row
where ALL the predicates match. Omitted fields are unrestricted.
The broken table is [{"tier":"plus"},{"subtotal_min":5000}].
Shipping must be free only for domestic carts without a hold. Such a cart
qualifies if the buyer has plus membership OR the subtotal after coupons is at
least 5000 cents. For nonprofits, lower that threshold to 2500 cents.
The input is a cart with booleans domestic, hold and nonprofit, tier "basic"
or "plus" and a nonnegative subtotal in cents after coupons.
Return only JSON {"rules":[...]} with at most three flat predicate objects.
Allowed keys are domestic, hold and nonprofit (booleans), tier (exact string)
and subtotal_min (inclusive integer cents). No other operators are supported.""",

    "data": """Reconcile this payment export for 2026-04-01 UTC. First retain only
the highest revision per ID across the entire file, even if it falls outside
the reporting day. Then filter by UTC date. Trim and lowercase region and status.
A paid event adds its dollar amount. A refund subtracts its positive dollar
amount. Ignore all other statuses. Return only JSON with keys "net_cents"
(an object with integer east and west totals) and "events" (number counted).
id,rev,time,region,status,usd
A,2,2026-04-01T11:04:00Z, EAST,PAID,72.09
B,1,2026-03-31T21:30:00-04:00,west,paid,18.10
C,1,2026-04-01T07:34:00Z,east,paid,91.00
A,1,2026-04-01T09:12:00Z,east,paid,70.00
D,1,2026-04-02T01:30:00+03:00, East ,refund,3.49
E,1,2026-04-01T20:32:00Z,west,paid,14.00
F,1,2026-04-01T23:45:00-04:00,east,paid,50.00
G,3,2026-04-01T12:00:00Z,West, REFUND ,2.75
C,2,2026-04-01T08:00:00Z,east,void,91.00
E,2,2026-04-02T00:00:00Z,west,paid,14.00
G,2,2026-04-01T11:50:00Z,West,pending,2.75
H,1,2026-04-01T23:59:59Z,west,paid,1.03""",
}


def qa(answer):
    if set(answer) != {"boundary", "tests"} or answer["boundary"] != "end":
        return False
    rows = answer["tests"]
    if not isinstance(rows, list) or not 5 <= len(rows) <= 6:
        return False
    covered = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            return False
        room, start, end, expected = row
        if (room not in ("A", "B") or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= 30):
            return False
        overlap = start < 20 and end > 10
        if expected is not (room == "A" and overlap):
            return False
        if room == "A":
            covered.add("left" if end == 10 else "right" if start == 20
                        else "overlap" if overlap else "separated")
        elif overlap:
            covered.add("other")
    return len(covered) == 5


def coding(answer):
    rules = answer.get("rules")
    if set(answer) != {"rules"} or not isinstance(rules, list) or not 1 <= len(rules) <= 3:
        return False
    for row in rules:
        if not isinstance(row, dict) or row.keys() - {"domestic", "hold", "nonprofit", "tier", "subtotal_min"}:
            return False
        if any(type(row.get(k, False)) is not bool for k in ("domestic", "hold", "nonprofit")):
            return False
        floor = row.get("subtotal_min", 0)
        if type(floor) is not int or floor < 0 or row.get("tier", "basic") not in ("basic", "plus"):
            return False

    # Subtotal predicates are monotone. Include both sides of every change point,
    # including thresholds in the submitted table, to cover the full input space.
    thresholds = {2500, 5000} | {row.get("subtotal_min", 0) for row in rules}
    amounts = {0} | thresholds | {n - 1 for n in thresholds if n}
    flags = (False, True)
    for domestic, hold, nonprofit, tier, amount in itertools.product(flags, flags, flags, ("basic", "plus"), amounts):
        expected = domestic and not hold and (tier == "plus" or amount >= (2500 if nonprofit else 5000))
        cart = dict(domestic=domestic, hold=hold, nonprofit=nonprofit, tier=tier)
        actual = any(amount >= row.get("subtotal_min", 0) and
                     all(row.get(k, v) == v for k, v in cart.items()) for row in rules)
        if actual != expected:
            return False
    return True


def data(answer):
    totals = answer.get("net_cents")
    return (set(answer) == {"net_cents", "events"} and type(answer["events"]) is int
            and answer["events"] == 5 and isinstance(totals, dict)
            and all(type(v) is int for v in totals.values())
            and totals == {"east": 7209 - 349, "west": 1810 - 275 + 103})


GRADERS = {"qa": qa, "coding": coding, "data": data}


def template(rounds):
    if rounds < 1:
        raise ValueError("Supply at least one round")
    return {"suite": SUITE, "model": "", "settings": "", "trials": {
        str(n + 1): {task: {"answer": None, "seconds": None, "cost_usd": None}
                     for task in PROMPTS} for n in range(rounds)}}


def measure(row, key):
    value = row.get(key)
    if value is not None and (type(value) not in (int, float) or value < 0 or not math.isfinite(value)):
        raise ValueError(f"{key} must be a finite, nonnegative measurement or null")
    return value


def grade(run):
    if not isinstance(run, dict) or run.get("suite") != SUITE:
        raise ValueError(f"Expected suite {SUITE}")
    for key in ("model", "settings"):
        if not isinstance(run.get(key), str) or not run[key].strip():
            raise ValueError(f"Missing {key}")
    trials = run.get("trials")
    if not isinstance(trials, dict) or not trials:
        raise ValueError("Missing trials")
    counts = dict.fromkeys(PROMPTS, 0)
    costs, times = [], []
    for name, trial in trials.items():
        if not name.strip() or not isinstance(trial, dict) or trial.keys() != PROMPTS.keys():
            raise ValueError(f"Each trial must contain exactly {', '.join(PROMPTS)}")
        for task, row in trial.items():
            if not isinstance(row, dict) or "answer" not in row:
                raise ValueError(f"Missing answer in trial {name}, task {task}. Record failures as null.")
            answer = row["answer"]
            counts[task] += int(isinstance(answer, dict) and GRADERS[task](answer))
            costs.append(measure(row, "cost_usd"))
            times.append(measure(row, "seconds"))
    passed = sum(counts.values())
    rounds = len(trials)
    return {
        "suite": SUITE, "model": run["model"], "settings": run["settings"],
        "rounds": rounds, "attempts": len(costs), "passed": passed,
        "pass_rate": passed / len(costs), "by_task": counts,
        "repeat_passed": sum(n == rounds for n in counts.values()) if rounds > 1 else None,
        "repeat_tasks": len(counts) if rounds > 1 else None,
        "mean_seconds": statistics.mean(times) if None not in times else None,
        "cost_per_success_usd": round(sum(costs) / passed, 9) if passed and None not in costs else None,
    }


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field or trial ID")
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prompts").add_argument("task", nargs="?", choices=PROMPTS)
    commands.add_parser("template").add_argument("rounds", type=int, nargs="?", default=3)
    commands.add_parser("grade").add_argument("file", type=Path)
    args = parser.parse_args()
    if args.command == "prompts":
        if args.task:
            print(PROMPTS[args.task])
            return
        result = PROMPTS
    elif args.command == "template":
        result = template(args.rounds)
    else:
        result = grade(json.loads(args.file.read_text(encoding="utf-8-sig"), object_pairs_hook=unique))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, OverflowError) as exc:
        sys.exit(str(exc))
