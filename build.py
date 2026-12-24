"""Build the combined AI model leaderboard from raw.json (and history.json).

Run:  python3 -I build.py            (from the folder holding raw.json)
Reads  raw.json, and history.json if it is there (the previous run's history).
Writes out/models.json, out/sources.json, out/history.json, out/changes.json,
       out/labs.json, out/jobs.json, out/news.json, out/upcoming.json (from
       watchlist.json, if present), and copies out/history.json over
       ./history.json so the next run builds on it.
No network access: a refresh session reads each public board itself and
edits raw.json first. See REFRESH.md.
"""
import json
import math
import os
import re
import shutil
from datetime import datetime, timezone

HERE = os.getcwd()
RAW = os.path.join(HERE, "raw.json")
HIST = os.path.join(HERE, "history.json")
WATCH = os.path.join(HERE, "watchlist.json")
OUT = os.path.join(HERE, "out")

VALUE_FLOOR = 60      # a model needs this Overall score to be ranked on Value
SPEED_FLOOR = 45      # and this AA Intelligence Index to be ranked on Speed

# How hard each board is to game, and how noisy one score on it is.
#   trust  fresh:   new questions added often, the newest kept private for a while (LiveBench)
#          private: most or all test questions are kept private (Vals Index, ARC-AGI's semi-private set)
#          open:    tasks are public, but a new version run in one fixed harness (Terminal-Bench 4.1)
#          public:  built from public tests a model may have trained on (AA index, HLE)
#          votes:   human preference votes; labs can test unreleased versions there first (LMArena)
#   n      questions or tasks behind one score, for a binomial standard error;
#   sd     a fixed standard error in the board's own points where n doesn't apply.
# Noise figures are estimates from each board's size, except Terminal-Bench, whose page
# gives 66 tasks run 3 times (the task count is what limits how sure a score can be).
BOARDS = {
    "aa_index": {"trust": "public", "sd": 1.0},
    "lb_overall": {"trust": "fresh", "n": 1000},
    "vals_index": {"trust": "private", "n": 1000},
    "arena_text": {"trust": "votes", "sd": 5.0},
    "lb_coding": {"trust": "fresh", "n": 150},
    "tbench": {"trust": "open", "n": 66},
    "arena_webdev": {"trust": "votes", "sd": 7.0},
    "lb_reasoning": {"trust": "fresh", "n": 150},
    "arc_agi_2": {"trust": "private", "n": 120},
    "arc_agi_3": {"trust": "private", "n": 100},
    "hle": {"trust": "public", "n": 2500},
    "lb_agentic": {"trust": "fresh", "n": 150},
    "lb_browser": {"trust": "fresh", "n": 150},
    "lb_research": {"trust": "fresh", "n": 150},
    "lb_data": {"trust": "fresh", "n": 150},
    "lb_design": {"trust": "fresh", "n": 150},
}
TRUST = {"fresh": 1.5, "private": 1.5, "open": 1.0, "public": 0.75, "votes": 0.75}
TRUST_NAMES = {"fresh": "Fresh questions", "private": "Private questions", "open": "Public tasks, fixed harness",
               "public": "Public tests", "votes": "Human votes"}
SIMILAR = 10          # "models like this one", for sizing the margin a missing board adds
MAX_MARGIN = 12.0     # a model is ranked only when its margin (Z standard errors) is within this many points
Z = 1.96              # two models closer than Z standard errors of their difference share a rank
# What it takes to be ranked in Overall, Coding or Reasoning. Exported with models.json,
# so the page's "try different weights" preview applies exactly the same rule.
RULE = {"z": Z, "max_margin": MAX_MARGIN, "min_cover": 0.75, "min_boards": 2}

# Combined scores. base = the weight a board would get on its own merits; each is
# multiplied by its board's TRUST factor and the result rescaled to add up to 1.
# Only measured scores count: nothing is estimated for a missing board. A model needs
# at least min_n measured boards covering min_cover of the active weight, and a margin
# within MAX_MARGIN, to be ranked. Each missing board widens its margin by how far that
# board's scores scatter for similar models (see combine).
COMBOS = {
    "overall":   {"base": {"aa_index": 0.3, "lb_overall": 0.3, "vals_index": 0.25, "arena_text": 0.15},
                  "min_n": RULE["min_boards"], "min_cover": RULE["min_cover"]},
    "coding":    {"base": {"lb_coding": 0.35, "tbench": 0.35, "arena_webdev": 0.3},
                  "min_n": RULE["min_boards"], "min_cover": RULE["min_cover"]},
    "reasoning": {"base": {"lb_reasoning": 0.4, "arc_agi_2": 0.2, "arc_agi_3": 0.2, "hle": 0.2},
                  "min_n": RULE["min_boards"], "min_cover": RULE["min_cover"]},
}


def trust_weights(base):
    """Base weights times each board's trust factor, rescaled to add up to 1."""
    w = {m: b * TRUST[BOARDS[m]["trust"]] if m in BOARDS else b for m, b in base.items()}
    tot = sum(w.values())
    return {m: v / tot for m, v in w.items()} if tot > 0 else w


for _c in COMBOS.values():
    _c["weights"] = trust_weights(_c["base"])
STALE_DAYS = 45       # a scored board older than this (by its own date) drops out of every score
NEWS_DAYS = 30        # news items shown on the page
# "Best model for..." jobs: metric -> weight. "cheap" is a 0-100 score for low token
# prices (log scale, 3 parts input to 1 part output); "overall" is the Overall score.
# Every other metric is scaled so its board leader scores 100. These are base weights:
# each board's is multiplied by its TRUST factor, like the combined scores. A model
# needs measured boards covering at least MIN_JOB_COVER of a job's weight to be ranked
# for it, and its score uses only those boards (nothing is estimated for a gap).
JOBS = {
    "qa": {"name": "Test automation and QA", "weights": {"lb_coding": 0.25, "tbench": 0.25, "lb_browser": 0.2, "lb_agentic": 0.15, "cheap": 0.15}},
    "agents": {"name": "Coding agents", "weights": {"tbench": 0.4, "lb_agentic": 0.25, "lb_coding": 0.2, "arena_webdev": 0.15}},
    "bulk": {"name": "Cheap bulk work", "weights": {"overall": 0.45, "cheap": 0.55}, "min_overall": VALUE_FLOOR},
    "reasoning": {"name": "Hard reasoning and research", "weights": {"lb_reasoning": 0.25, "arc_agi_2": 0.2, "arc_agi_3": 0.2, "lb_research": 0.2, "vals_index": 0.15}},
    "data": {"name": "Data analysis", "weights": {"lb_data": 0.5, "vals_index": 0.3, "lb_reasoning": 0.2}},
    "frontend": {"name": "Web and UI building", "weights": {"lb_design": 0.4, "arena_webdev": 0.35, "lb_coding": 0.25}},
}
MIN_JOB_COVER = 0.6
METRIC_NAMES = {"aa_index": "Artificial Analysis index", "lb_overall": "LiveBench overall", "vals_index": "Vals Index",
                "arena_text": "LMArena Text", "lb_coding": "LiveBench Coding", "tbench": "Terminal-Bench 4.1",
                "arena_webdev": "LMArena WebDev", "lb_reasoning": "LiveBench Reasoning", "arc_agi_2": "ARC-AGI-2",
                "arc_agi_3": "ARC-AGI-3", "hle": "Humanity's Last Exam", "lb_browser": "LiveBench Browser Use",
                "lb_agentic": "LiveBench Agentic", "lb_research": "LiveBench Research", "lb_data": "LiveBench Data Analysis",
                "lb_design": "LiveBench Design", "cheap": "low token price", "overall": "Overall score",
                "openrouter_coding_share": "share of coding spend on OpenRouter"}
ELO_METRICS = {"arena_text", "arena_webdev"}
PERCENT_METRICS = {"openrouter_coding_share", "lb_overall", "lb_coding", "lb_agentic", "lb_reasoning", "lb_design", "lb_browser",
                   "lb_data", "lb_research", "vals_index", "tbench", "arc_agi_2", "arc_agi_3", "hle"}
SCORED_METRICS = (
    {m for c in COMBOS.values() for m in c["weights"]}
    | {m for j in JOBS.values() for m in j["weights"] if m not in ("cheap", "overall")}
    | {"aa_cost_per_task", "aa_minutes_per_task", "lb_cost_per_success", "vals_cost_per_test"}
)
METHOD = "measured-v2"  # history rows built with measured-only, trust-weighted scoring and shared ranks
KEEP_DAYS = 365       # history kept, in daily snapshots
CHANGE_TOP = 15       # rank moves are reported inside each category's top 15
CAT_NAMES = {"overall": "Overall", "coding": "Coding", "reasoning": "Reasoning",
             "value": "Value", "speed": "Speed", "open": "Open weights", "popularity": "Popularity"}
CATS = list(CAT_NAMES)


def parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_raw(raw):
    """Fail early on malformed dates, unknown models, or out-of-range numbers."""
    if parse_date(raw.get("read_on")) is None:
        raise SystemExit(f"raw.json: invalid read_on date '{raw.get('read_on')}'")
    ed_date = raw.get("edition_date")
    if ed_date not in (None, "") and parse_date(ed_date) is None:
        raise SystemExit(f"raw.json: invalid edition_date '{ed_date}'")
    ed = raw.get("edition")
    if ed not in (None, "") and (not isinstance(ed, str) or ed.strip().lower() not in ("morning", "afternoon")):
        raise SystemExit(f"raw.json: edition must be 'Morning' or 'Afternoon', got {ed!r}")
    models = raw.get("models")
    if not isinstance(models, dict) or not models:
        raise SystemExit("raw.json: 'models' must be a non-empty object")
    for k, m in models.items():
        if not isinstance(m, dict) or not m.get("name") or not m.get("org") or not isinstance(m.get("open"), bool):
            raise SystemExit(f"raw.json: model '{k}' must have name, org, and boolean open")
        rel = m.get("released")
        if rel not in (None, "") and parse_date(rel) is None:
            raise SystemExit(f"raw.json: model '{k}' has invalid released date '{rel}'")
    for x in raw.get("sources", []):
        bd = x.get("board_date")
        if bd not in (None, "") and parse_date(bd) is None:
            raise SystemExit(f"raw.json: source '{x.get('id')}' has invalid board_date '{bd}'")
    for metric, vals in raw.get("scores", {}).items():
        if not isinstance(vals, dict):
            raise SystemExit(f"raw.json: scores['{metric}'] must be an object")
        for k, v in vals.items():
            if k not in models:
                raise SystemExit(f"raw.json: {metric} names unknown model '{k}'")
            if not is_number(v) or v < 0:
                raise SystemExit(f"raw.json: {metric}['{k}'] must be a non-negative number, got {v!r}")
            if metric in PERCENT_METRICS and v > 100:
                raise SystemExit(f"raw.json: {metric}['{k}'] exceeds 100 ({v})")
    for k in raw.get("price_sources", {}):
        if k not in models:
            raise SystemExit(f"raw.json: price_sources names unknown model '{k}'")


def validate_watchlist(items):
    seen = set()
    for i, w in enumerate(items):
        key = w.get("key")
        if not isinstance(key, str) or not key:
            raise SystemExit(f"watchlist.json: item {i} is missing a string 'key'")
        if key in seen:
            raise SystemExit(f"watchlist.json: duplicate key '{key}'")
        seen.add(key)
        if not w.get("model"):
            raise SystemExit(f"watchlist.json: item '{key}' is missing 'model'")
        by = w.get("expected_by")
        if by not in (None, "") and parse_date(by) is None:
            raise SystemExit(f"watchlist.json: item '{key}' has invalid expected_by '{by}'")


def norm(metric, values, boards):
    """Map each model's raw score to 0-100, where 100 is the board leader.

    Percent and index boards: score / leader's score.
    Elo boards: expected win rate against the board's median listed model,
    as a percent of the leader's win rate.
    """
    if not values:
        return {}
    if metric in ELO_METRICS:
        med = boards[metric]["median"]
        wr = {k: 1 / (1 + 10 ** ((med - v) / 400)) for k, v in values.items()}
        top = max(wr.values())
        return {k: 100 * w / top for k, w in wr.items()} if top > 0 else {}
    top = max(values.values())
    if top <= 0:
        return {}
    return {k: 100 * v / top for k, v in values.items()}


def log_scale(values):
    pos = {k: v for k, v in values.items() if is_number(v) and v > 0}
    if not pos:
        return {}
    lo, hi = min(pos.values()), max(pos.values())
    if hi == lo:
        return {k: 100.0 for k in pos}
    return {k: 100 * (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo))
            for k, v in pos.items()}


def rank(scores, reverse=False):
    sign = 1 if reverse else -1
    order = sorted(scores, key=lambda k: (sign * scores[k], k))
    out, prev, prev_rank = {}, None, 0
    for i, k in enumerate(order, 1):
        s = round(scores[k], 1)
        r = prev_rank if s == prev else i
        out[k] = r
        prev, prev_rank = s, r
    return out


def days_between(a, b):
    da, db = parse_date(a), parse_date(b)
    if da is None or db is None:
        return None
    return (db - da).days


def stale_metrics(raw):
    """Metrics whose board is older than STALE_DAYS on this raw.json's date."""
    out = set()
    for x in raw["sources"]:
        age = days_between(x.get("board_date"), raw["read_on"])
        if age is not None and age > STALE_DAYS:
            out.update(x.get("metrics", []))
    return out


def metric_board_dates(raw):
    """Map each metric name to its source's board_date."""
    out = {}
    for x in raw.get("sources", []):
        bd = x.get("board_date")
        if bd:
            for m in x.get("metrics", []):
                out[m] = bd
    return out


def released_after(model, board_date):
    """True when a model's recorded release date is strictly after board_date."""
    rel = model.get("released")
    if not rel or not board_date:
        return False
    diff = days_between(board_date, rel)
    return diff is not None and diff > 0


def blended_price(sc, k):
    pi, po = sc.get("price_in", {}).get(k), sc.get("price_out", {}).get(k)
    if not (is_number(pi) and is_number(po)):
        return None
    return (3 * pi + po) / 4


def board_se(metric, v):
    """One standard error of a raw score on this board, in the board's own points."""
    b = BOARDS.get(metric, {})
    if "sd" in b:
        return b["sd"]
    if "n" in b:
        p = min(max(v / 100.0, 0.05), 0.95)
        return 100 * math.sqrt(p * (1 - p) / b["n"])
    return 0.0


def norm_se(metric, values, boards):
    """Standard error of each model's 0-100 scaled score (see norm)."""
    if not values:
        return {}
    if metric in ELO_METRICS:
        med = boards[metric]["median"]
        wr = {k: 1 / (1 + 10 ** ((med - v) / 400)) for k, v in values.items()}
        top = max(wr.values())
        if top <= 0:
            return {}
        return {k: 100 * (math.log(10) / 400) * w * (1 - w) * board_se(metric, values[k]) / top
                for k, w in wr.items()}
    top = max(values.values())
    if top <= 0:
        return {}
    return {k: board_se(metric, v) * 100 / top for k, v in values.items()}


def spread(vals):
    """Standard deviation of a board's scaled scores across the models it lists."""
    xs = list(vals.values())
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def combine(normed, nse, weights, keys, min_n=1, min_cover=0.0, max_margin=None):
    """Weighted average of each model's measured boards only, with its standard error.

    Nothing is estimated for a missing board: the weights of the boards a model has are
    rescaled to add up to 1. A missing board instead widens the model's margin by its
    share of the weight times that board's spread across models, so a model with gaps is
    more likely to tie than to win.

    Returns k -> dict(score, se, n, of, cover, missing, gap_sd, ranked) for every model
    measured on at least one board. "ranked" is False when the boards it has are too few,
    carry too little weight or leave its place too uncertain; see ranked_only().
    """
    if max_margin is None:
        max_margin = MAX_MARGIN
    active = {m: w for m, w in weights.items() if m in normed and normed[m]}
    total = sum(active.values())
    if not active or total <= 0:
        return {}
    spreads = {m: spread(normed[m]) for m in active}

    def gap_spread(m, have, s):
        """How far board m's scores scatter for models like this one: the root mean square
        of (score on m minus score on this model's boards) over models measured on all of
        them whose score on this model's boards is within SIMILAR points of this one's.
        Falls back to the board's spread across all models when fewer than 3 are similar."""
        diffs = []
        for j in normed[m]:
            if all(j in normed[h] for h in have):
                wj = sum(active[h] for h in have)
                sj = sum(active[h] * normed[h][j] for h in have) / wj
                if abs(sj - s) <= SIMILAR:
                    diffs.append(normed[m][j] - sj)
        if len(diffs) < 3:
            return spreads[m]
        return math.sqrt(sum(d * d for d in diffs) / len(diffs))

    out = {}
    for k in keys:
        have = [m for m in active if k in normed[m]]
        wh = sum(active[m] for m in have)
        if wh <= 0:
            continue
        cover = wh / total
        s = sum(active[m] * normed[m][k] for m in have) / wh
        var = sum((active[m] * nse.get(m, {}).get(k, 0.0)) ** 2 for m in have) / wh ** 2
        gap_sd = {m: gap_spread(m, have, s) for m in active if m not in have}
        se = math.sqrt(var + sum((active[m] / total * sd) ** 2 for m, sd in gap_sd.items()))
        out[k] = {"score": s, "se": se, "n": len(have), "of": len(active),
                  "cover": cover, "missing": list(gap_sd), "gap_sd": gap_sd,
                  "ranked": len(have) >= min_n and cover + 1e-9 >= min_cover and Z * se <= max_margin}
    return out


def ranked_only(res):
    return {k: v for k, v in res.items() if v["ranked"]}


def score_breakdowns(res, weights, normed, nse, raw, stale):
    """Explain each score board by board, without changing it.

    default_weight is a board's share of the boards that count today, so coverage is the
    share of that weight with a direct measurement. weight is what the board carries in
    this model's score once the boards it is missing are left out; the weights add up
    to 100. se and gap_sd let the page work out margins for other weights the same way.
    """
    sources = {x["id"]: x for x in raw["sources"]}
    by_metric = {m: x for x in sources.values() for m in x.get("metrics", [])}
    active = {m: w for m, w in weights.items() if normed.get(m)}
    total = sum(active.values())
    result = {}
    for k, v in res.items():
        used = sum(w for m, w in active.items() if k in normed[m])
        parts = []
        for m in weights:
            source = by_metric.get(m, {})
            if m == "cheap":
                vendor = str(raw.get("price_sources", {}).get(k, ""))
                source = sources.get(f"{vendor.lower()}_prices", {})
            val = normed[m].get(k) if m in active else None
            if m in stale:
                status = "stale"
            elif m not in active:
                status = "unavailable"
            elif val is None:
                status = "missing"
            else:
                status = "derived" if m == "overall" else "measured"
            weight = active[m] / used if val is not None else 0
            part = {
                "metric": m, "name": METRIC_NAMES[m], "source": source.get("id"),
                "date": raw["read_on"] if m == "overall" else source.get("board_date") or None,
                "status": status, "value": round(val, 10) if val is not None else None,
                "default_weight": round(100 * active[m] / total, 8) if m in active else 0,
                "weight": round(100 * weight, 8),
                "contribution": round(val * weight, 10) if val is not None else None,
            }
            if val is not None:
                part["se"] = round(nse.get(m, {}).get(k, 0.0), 8)
            elif status == "missing":
                part["gap_sd"] = round(v["gap_sd"][m], 8)
            parts.append(part)
        result[k] = {"coverage": round(100 * v["cover"]), "ranked": v["ranked"], "parts": parts}
    return result


def stat_rank(res):
    """Rank = 1 + the number of models clearly ahead (by more than Z standard errors of
    the difference), so models within each other's margin share a rank. Also returns
    each model's plain position by score, used to order models inside a shared rank."""
    order = sorted(res, key=lambda k: (-res[k]["score"], k))
    ranks, pos, prev = {}, {}, 1
    for i, k in enumerate(order, 1):
        s, se = res[k]["score"], res[k]["se"]
        ahead = sum(1 for j in order[:i - 1]
                    if res[j]["score"] - s > Z * math.sqrt(res[j]["se"] ** 2 + se ** 2))
        r = max(1 + ahead, prev)  # never rank a model above one with a higher score
        ranks[k], pos[k], prev = r, i, r
    return ranks, pos


def score(raw):
    """All combined scores and ranks for one raw.json."""
    validate_raw(raw)
    models, boards = raw["models"], raw["arena_boards"]
    stale = stale_metrics(raw)
    board_dates = metric_board_dates(raw)
    sc = {m: v for m, v in raw["scores"].items() if m not in stale}

    # Models missing from an Arena top-15 list that other boards do score: shown as
    # "not in top 15" on the page, but never given a made-up score. A model released
    # after that list was read couldn't have been on it, so it just shows a gap.
    below_cutoff = {m: set() for m in ELO_METRICS}
    combined, measured, breakdowns = {}, {}, {}
    for name, c in COMBOS.items():
        others = {k for m in c["weights"] if m not in ELO_METRICS for k in sc.get(m, {})}
        for m in c["weights"]:
            if m in ELO_METRICS and sc.get(m):
                below_cutoff[m] |= {k for k in others - set(sc[m])
                                    if not released_after(models[k], board_dates.get(m))}
        normed, nse = {}, {}
        for m in c["weights"]:
            if sc.get(m):
                n_vals = norm(m, sc[m], boards)
                if n_vals:
                    normed[m] = n_vals
                    nse[m] = norm_se(m, sc[m], boards)
        measured[name] = combine(normed, nse, c["weights"], list(models), c["min_n"], c["min_cover"])
        combined[name] = ranked_only(measured[name])
        breakdowns[name] = score_breakdowns(measured[name], c["weights"], normed, nse, raw, stale)

    overall = {k: v["score"] for k, v in combined["overall"].items()}
    eligible = [k for k, v in overall.items() if v >= VALUE_FLOOR]
    aa_idx = sc.get("aa_index", {})
    aa_cost = sc.get("aa_cost_per_task", {})
    lb_ov = sc.get("lb_overall", {})
    lb_cost = sc.get("lb_cost_per_success", {})
    vals_idx = sc.get("vals_index", {})
    vals_cost = sc.get("vals_cost_per_test", {})
    v_aa = {k: aa_idx[k] / aa_cost[k] for k in eligible
            if k in aa_cost and k in aa_idx and aa_cost[k] > 0 and aa_idx[k] > 0}
    v_lb = {k: lb_ov[k] / lb_cost[k] for k in eligible
            if k in lb_cost and k in lb_ov and lb_cost[k] > 0 and lb_ov[k] > 0}
    v_vals = {k: vals_idx[k] / vals_cost[k] for k in eligible
              if k in vals_cost and k in vals_idx and vals_cost[k] > 0 and vals_idx[k] > 0}
    lv = [log_scale(v_aa), log_scale(v_lb), log_scale(v_vals)]
    value = {}
    for k in eligible:
        parts = [d[k] for d in lv if k in d]
        if parts:
            value[k] = (sum(parts) / len(parts), len(parts))

    aa_mins = sc.get("aa_minutes_per_task", {})
    mins = {k: v for k, v in aa_mins.items() if aa_idx.get(k, 0) >= SPEED_FLOOR}
    if not mins and aa_idx and aa_mins:  # AA rescaled its index: fall back to its top third
        cut = sorted(aa_idx.values(), reverse=True)[max(0, len(aa_idx) // 3 - 1)]
        mins = {k: v for k, v in aa_mins.items() if aa_idx.get(k, 0) >= cut}

    ranks, pos = {}, {}
    for n in combined:
        ranks[n], pos[n] = stat_rank(combined[n])
    ranks["value"] = rank({k: v[0] for k, v in value.items()})
    ranks["speed"] = rank(mins, reverse=True)
    # Open weights: ranked on LiveBench overall, the one board that scores them all,
    # with the same shared ranks inside the margin of error.
    open_res = {k: {"score": v, "se": board_se("lb_overall", v)} for k, v in lb_ov.items() if models[k]["open"]}
    ranks["open"], pos["open"] = stat_rank(open_res) if open_res else ({}, {})
    ranks["popularity"] = rank(sc.get("openrouter_tokens_t", {}))

    # "Best model for..." jobs: measured boards only, trust-weighted like the combos.
    base_pct, base_se = {}, {}
    for m, vals in sc.items():
        if isinstance(vals, dict) and vals and all(is_number(v) for v in vals.values()) and m in BOARDS:
            n_vals = norm(m, vals, boards)
            if n_vals:
                base_pct[m] = n_vals
                base_se[m] = norm_se(m, vals, boards)
    prices = {k: blended_price(sc, k) for k in models}
    base_pct["cheap"] = {k: 100 - v for k, v in log_scale({k: p for k, p in prices.items() if p and p > 0}).items()}
    base_se["cheap"] = {k: 0.0 for k in base_pct["cheap"]}
    base_pct["overall"] = overall
    base_se["overall"] = {k: v["se"] for k, v in combined["overall"].items()}

    jobs, job_weights, job_breakdowns = {}, {}, {}
    for j, spec in JOBS.items():
        w_spec = trust_weights(spec["weights"])
        job_weights[j] = w_spec
        keys = [k for k in models if spec.get("min_overall") is None or overall.get(k, -1) >= spec["min_overall"]]
        job_pct = {m: base_pct[m] for m in w_spec if m in base_pct}
        res = ranked_only(combine(job_pct, base_se, w_spec, keys, 1, MIN_JOB_COVER))
        job_breakdowns[j] = score_breakdowns(res, w_spec, job_pct, base_se, raw, stale)
        jr, jp = stat_rank(res) if res else ({}, {})
        jobs[j] = {k: {**v, "rank": jr[k], "pos": jp[k]} for k, v in res.items()}
    return {"combined": combined, "measured": measured, "value": value, "speed": mins, "ranks": ranks, "pos": pos,
            "below_cutoff": below_cutoff, "stale": stale, "jobs": jobs, "job_weights": job_weights,
            "breakdowns": breakdowns, "job_breakdowns": job_breakdowns}


def confidence(v):
    """High / Medium / Low from a combined score's margin (Z standard errors)."""
    m = Z * v["se"]
    return "High" if m <= 3 else "Medium" if m <= 7 else "Low"


def r1(x):
    return None if x is None else round(x, 1)


def news_key(item):
    slug = re.sub(r"[^a-z0-9]+", "-", f"{item.get('org', '')}-{item.get('title', '')}".lower()).strip("-")
    return f"{item.get('date', '')}:{slug[:48]}"


def snapshot(raw, s):
    """One history row per ranked model for this raw.json's date."""
    rows = []
    for k, m in raw["models"].items():
        row = {"date": raw["read_on"], "id": k, "model": m["name"], "org": m["org"]}
        for n in ("overall", "coding", "reasoning"):
            v = s["combined"][n].get(k)
            row[n] = r1(v["score"]) if v else None
        v = s["value"].get(k)
        row["value"] = r1(v[0]) if v else None
        row["speed_min"] = s["speed"].get(k)
        for c in CATS:
            row[c + "_rank"] = s["ranks"][c].get(k)
        row["method"] = METHOD
        if any(row[c + "_rank"] is not None for c in CATS):
            rows.append(row)
    return rows


def main():
    with open(RAW, encoding="utf-8") as f:
        raw = json.load(f)
    models, sc = raw["models"], raw["scores"]
    today = raw["read_on"]
    edition_date = raw.get("edition_date") or today
    raw_edition = (raw.get("edition") or "").strip()
    edition = raw_edition.capitalize() if raw_edition else ""
    s = score(raw)
    combined, value, ranks, below = s["combined"], s["value"], s["ranks"], s["below_cutoff"]
    active_w = {n: {m: w for m, w in c["weights"].items() if m not in s["stale"] and sc.get(m)}
                for n, c in COMBOS.items()}

    # History: earlier days from history.json, today's replaced by this run.
    hist, prev_meta = [], []
    if os.path.exists(HIST):
        with open(HIST, encoding="utf-8") as f:
            h = json.load(f)
        hist, prev_meta = h.get("rows", []), h.get("meta", [])
    hist = [h for h in hist if h["date"] != today] + snapshot(raw, s)
    dates = sorted({h["date"] for h in hist})[-KEEP_DAYS:]
    date_set = set(dates)
    hist = sorted((h for h in hist if h["date"] in date_set), key=lambda h: (h["date"], h["id"]))
    prev_date = max((d for d in dates if d < today), default=None)
    prev = {h["id"]: h for h in hist if h["date"] == prev_date}

    meta_val = lambda label: next((m.get("value") for m in prev_meta if m.get("label") == label), None)
    saved_first_seen = meta_val("First seen")
    first_seen = dict(saved_first_seen) if isinstance(saved_first_seen, dict) else {}
    for h in hist:
        if h["id"] not in first_seen or h["date"] < first_seen[h["id"]]:
            first_seen[h["id"]] = h["date"]

    rows, unranked = [], []
    for k, m in models.items():
        row = {
            "model": m["name"],
            "id": k,
            "org": m["org"],
            "open_weights": "Open" if m["open"] else "Closed",
        }
        for n in ("overall", "coding", "reasoning"):
            v = combined[n].get(k)
            row[n] = r1(v["score"]) if v else None
            row[n + "_rank"] = ranks[n].get(k)
            row[n + "_pos"] = s["pos"][n].get(k)
            row[n + "_tied"] = v is not None and sum(1 for x in ranks[n].values() if x == ranks[n][k]) > 1
            row[n + "_sources"] = v["n"] if v else sum(1 for m in active_w[n] if k in sc.get(m, {}))
            row[n + "_boards_of"] = len(active_w[n])
            row[n + "_margin"] = r1(Z * v["se"]) if v else None
            row[n + "_cover"] = round(v["cover"] * 100) if v else None
            row[n + "_confidence"] = confidence(v) if v else None
            row[n + "_gaps"] = [m for m in active_w[n] if k not in sc.get(m, {})]
            row[n + "_gap_names"] = ", ".join(METRIC_NAMES.get(m, m) for m in row[n + "_gaps"])
            row[n + "_unranked_reason"] = None
            if v is None and row[n + "_sources"]:
                tot = sum(active_w[n].values())
                cov = sum(w for m, w in active_w[n].items() if k in sc.get(m, {})) / tot if tot else 0
                row[n + "_unranked_reason"] = (
                    "Only one board measured" if row[n + "_sources"] < COMBOS[n]["min_n"]
                    else "Not on " + row[n + "_gap_names"] + ", %d%% of the weight" % round(100 * (1 - cov))
                    if cov + 1e-9 < COMBOS[n]["min_cover"]
                    else "Not on " + row[n + "_gap_names"] + ", so its place is uncertain by more than "
                         + "\u00b1%d points" % MAX_MARGIN)
        v = value.get(k)
        row["value"] = r1(v[0]) if v else None
        row["value_rank"] = ranks["value"].get(k)
        row["speed_min"] = s["speed"].get(k)
        row["speed_rank"] = ranks["speed"].get(k)
        row["open_rank"] = ranks["open"].get(k)
        row["tokens_week_t"] = sc.get("openrouter_tokens_t", {}).get(k)
        row["popularity_rank"] = ranks["popularity"].get(k)
        row["arena_text_below_cutoff"] = k in below["arena_text"]
        row["arena_webdev_below_cutoff"] = k in below["arena_webdev"]
        row["open_pos"] = s["pos"]["open"].get(k)
        row["open_tied"] = (row["open_rank"] is not None
                            and sum(1 for x in ranks["open"].values() if x == row["open_rank"]) > 1)
        row["coding_spend_share"] = sc.get("openrouter_coding_share", {}).get(k)
        for metric in ("aa_index", "lb_overall", "vals_index", "arena_text", "lb_coding", "tbench", "arena_webdev",
                       "lb_agentic", "lb_reasoning", "lb_design", "lb_browser", "lb_data", "lb_research",
                       "arc_agi_2", "arc_agi_3", "hle",
                       "aa_cost_per_task", "aa_minutes_per_task", "lb_cost_per_success", "vals_cost_per_test",
                       "price_in", "price_out"):
            row[metric] = sc.get(metric, {}).get(k)
        row["price_source"] = raw.get("price_sources", {}).get(k, "")
        p = prev.get(k)
        for c in CATS:
            pr = p.get(c + "_rank") if p else None
            row[c + "_rank_prev"] = pr
            cur = row[c + "_rank"]
            row[c + "_move"] = (pr - cur) if (pr is not None and cur is not None) else None
        row["overall_prev"] = p.get("overall") if p else None
        row["overall_change"] = (r1(row["overall"] - p["overall"])
                                 if p and p.get("overall") is not None and row["overall"] is not None else None)
        row["first_seen"] = first_seen.get(k)
        row["is_new"] = prev_date is not None and row["first_seen"] == today
        row["read_on"] = today
        row["edition_date"] = edition_date
        row["edition"] = edition
        row["compared_with"] = prev_date or ""
        row["value_floor"] = VALUE_FLOOR
        row["speed_floor"] = SPEED_FLOOR
        row["breakdowns"] = {n: b[k] for n, b in s["breakdowns"].items() if k in b}
        specs = raw.get("model_specs", {}).get(k)
        if specs is not None:
            row["specs"] = specs
        if any(row[c + "_rank"] is not None for c in CATS):
            rows.append(row)
        elif row["breakdowns"] or (row["price_in"] is not None and row["price_out"] is not None):
            # Not ranked anywhere yet. Kept for the calculator, comparisons, profiles and the
            # "not ranked yet" notes, but not counted in rankings, history or maker totals.
            unranked.append(row)
    rows.sort(key=lambda r: (r["overall_rank"] or 999, r["coding_rank"] or 999, r["model"]))
    by_id = {r["id"]: r for r in rows}

    # What changed since the previous day in the history.
    changes = []
    if prev_date:
        for r in rows:
            if r["is_new"]:
                best = min(((r[c + "_rank"], c) for c in CATS if r[c + "_rank"]), default=None)
                changes.append({"kind": "new", "category": CAT_NAMES[best[1]] if best else "",
                                "model": r["model"], "model_id": r["id"],
                                "from_value": None, "to_value": best[0] if best else None, "weight": 100})
        for c in CATS:
            lead_now = [r for r in rows if r[c + "_rank"] == 1]
            lead_prev = [h for h in prev.values() if h.get(c + "_rank") == 1]
            now_ids = {r["id"] for r in lead_now}
            prev_ids = {h["id"] for h in lead_prev}
            if now_ids and prev_ids and now_ids != prev_ids:
                names = lambda xs: ", ".join(sorted(xs))
                if len(lead_now) > 1:  # a shared #1: each model that joined it
                    for nl in (r for r in lead_now if r["id"] not in prev_ids):
                        changes.append({"kind": "leader", "category": CAT_NAMES[c], "model": nl["model"],
                                        "model_id": nl["id"], "verb": "now shares #1 with",
                                        "from_value": names(r["model"] for r in lead_now if r is not nl),
                                        "to_value": 1, "weight": 90})
                else:  # one model alone at #1: it took it from others, or outlasted those it shared it with
                    nl = lead_now[0]
                    changes.append({"kind": "leader", "category": CAT_NAMES[c], "model": nl["model"],
                                    "model_id": nl["id"],
                                    "verb": "now holds #1 alone, ahead of" if nl["id"] in prev_ids else "replaced",
                                    "from_value": names(h["model"] for h in lead_prev if h["id"] != nl["id"]),
                                    "to_value": 1, "weight": 90})
            for r in rows:
                cur, pr = r[c + "_rank"], r[c + "_rank_prev"]
                if r["is_new"]:
                    continue
                if cur is None:
                    if pr is not None and pr <= CHANGE_TOP:
                        changes.append({"kind": "left", "category": CAT_NAMES[c], "model": r["model"],
                                        "model_id": r["id"], "from_value": pr, "to_value": None,
                                        "weight": 45 - pr})
                    continue
                if pr is None and cur <= CHANGE_TOP:
                    changes.append({"kind": "entered", "category": CAT_NAMES[c], "model": r["model"],
                                    "model_id": r["id"], "from_value": None, "to_value": cur, "weight": 40 - cur})
                elif pr is not None and pr != cur and min(pr, cur) <= CHANGE_TOP:
                    changes.append({"kind": "up" if cur < pr else "down", "category": CAT_NAMES[c],
                                    "model": r["model"], "model_id": r["id"], "from_value": pr,
                                    "to_value": cur, "weight": 60 - min(pr, cur) + abs(pr - cur)})
        for k, h in prev.items():
            if k not in by_id:
                changes.append({"kind": "dropped", "category": "", "model": h["model"], "model_id": k,
                                "from_value": None, "to_value": None, "weight": 20})

    # Per-day board dates make same-day rebuilds idempotent.
    board_dates = {x["id"]: x.get("board_date", "") for x in raw["sources"]}
    saved_boards_by_day = meta_val("Board dates by day")
    boards_by_day = dict(saved_boards_by_day) if isinstance(saved_boards_by_day, dict) else {}
    legacy_boards = meta_val("Board dates")
    legacy_to = meta_val("To")
    if isinstance(legacy_boards, dict) and isinstance(legacy_to, str) and legacy_to not in boards_by_day:
        boards_by_day[legacy_to] = legacy_boards
    prev_boards = boards_by_day.get(prev_date, {}) if prev_date else {}
    boards_by_day[today] = board_dates
    boards_by_day = {d: v for d, v in sorted(boards_by_day.items()) if d in date_set}

    for x in raw["sources"]:
        old = prev_boards.get(x["id"])
        if old is not None and x.get("board_date") and x["board_date"] != old and x.get("status") != "stale":
            changes.append({"kind": "board", "category": x.get("used_for", ""), "model": x["name"],
                            "model_id": "", "from_value": old, "to_value": x["board_date"], "weight": 30})
    changes.sort(key=lambda c: (-c["weight"], c["kind"], c["category"], c["model"]))
    for i, c in enumerate(changes, 1):
        c["n"] = i
        c["date"] = today
        c["since"] = prev_date

    # Makers: best model and depth for each lab.
    labs = {}
    for r in rows:
        L = labs.setdefault(r["org"], {"org": r["org"], "models": 0, "top10_overall": 0, "top10_coding": 0,
                                       "open_models": 0, "best_model": None, "best_model_id": None,
                                       "best_overall": None, "best_overall_rank": None,
                                       "best_coding_model": None, "best_coding_rank": None})
        L["models"] += 1
        if r["open_weights"] == "Open":
            L["open_models"] += 1
        if r["overall_rank"] and r["overall_rank"] <= 10:
            L["top10_overall"] += 1
        if r["coding_rank"] and r["coding_rank"] <= 10:
            L["top10_coding"] += 1
        if r["overall_rank"] and (L["best_overall_rank"] is None or r["overall_rank"] < L["best_overall_rank"]):
            L.update(best_model=r["model"], best_model_id=r["id"], best_overall=r["overall"],
                     best_overall_rank=r["overall_rank"])
        if r["coding_rank"] and (L["best_coding_rank"] is None or r["coding_rank"] < L["best_coding_rank"]):
            L.update(best_coding_model=r["model"], best_coding_rank=r["coding_rank"])
    lab_rows = sorted(labs.values(), key=lambda L: (L["best_overall_rank"] or 999, L["best_coding_rank"] or 999,
                                                    L["org"]))
    for i, L in enumerate(lab_rows, 1):
        L["rank"] = i

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        script = f.read()
    meta = [
        {"label": "Built", "value": now},
        {"label": "Edition", "value": f"{edition_date} {edition} Edition".strip() if edition else edition_date},
        {"label": "Scores read on", "value": today},
        {"label": "Compared with", "value": prev_date or ""},
        {"label": "Value floor (Overall)", "value": VALUE_FLOOR},
        {"label": "Speed floor (AA index)", "value": SPEED_FLOOR},
        {"label": "Ranking rule", "value": RULE},
        {"label": "Input", "value": "raw.json, history.json"},
        {"label": "build.py", "value": script, "type": "code", "lang": "python"},
    ]
    os.makedirs(OUT, exist_ok=True)

    def dump(name, obj):
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1)

    dump("models.json", {"rows": rows + unranked, "meta": meta})
    src_rows = []
    for x in raw["sources"]:
        sr = {k: x.get(k, "") for k in ("id", "name", "url", "board_date", "read_how", "used_for", "status", "note")}
        sr["age_days"] = days_between(x.get("board_date"), today)
        src_metrics = set(x.get("metrics", []))
        scored_m = src_metrics & SCORED_METRICS
        sr["scored"] = bool(scored_m) and not (scored_m & s["stale"])
        if scored_m and (scored_m & s["stale"]) and sr["status"] in ("used", "partial"):
            sr["status"] = "stale"
            sr["used_for"] = "Shown on model profiles, not scored (older than %d days)" % STALE_DAYS
        elif src_metrics and (src_metrics & s["stale"]) and sr["status"] in ("used", "partial"):
            sr["status"] = "stale"
            sr["used_for"] = "Not used (older than %d days)" % STALE_DAYS
        sr["trust"] = ", ".join(sorted({TRUST_NAMES[BOARDS[m]["trust"]] for m in src_metrics if m in BOARDS}))
        sr["trust_factor"] = max((TRUST[BOARDS[m]["trust"]] for m in src_metrics if m in BOARDS), default=None)
        for n in COMBOS:
            tot = sum(active_w[n].values())
            w = sum(v for m, v in active_w[n].items() if m in src_metrics)
            sr["w_" + n] = round(100 * w / tot) if tot > 0 and w > 0 else None
        src_rows.append(sr)
    other = "; ".join(f'{o["model"]} {o["tokens_week_t"]}T' for o in raw.get("openrouter_other", []))
    coding_other = "; ".join(f'{o["model"]} {o["share_pct"]}%' for o in raw.get("openrouter_coding_other", []))
    dump("sources.json", {"rows": src_rows, "meta": [{"label": "Read on", "value": today},
                                                     {"label": "OpenRouter models outside this table", "value": other},
                                                     {"label": "OpenRouter coding spend outside this table", "value": coding_other},
                                                     {"label": "Tie rule", "value": f"Ranks are shared when two models are within {Z} standard errors of their difference"},
                                                     {"label": "Max margin", "value": MAX_MARGIN}]})
    job_rows = []
    for j, spec in JOBS.items():
        res = s["jobs"][j]
        wdesc = ", ".join(f"{METRIC_NAMES.get(m, m)} {round(w * 100)}%" for m, w in s["job_weights"][j].items())
        for k, v in res.items():
            m = models[k]
            tied = sum(1 for x in res.values() if x["rank"] == v["rank"]) > 1
            job_rows.append({"key": f"{j}:{k}", "job": j, "job_name": spec["name"], "weights": wdesc,
                             "rank": v["rank"], "pos": v["pos"], "tied": tied, "margin": r1(Z * v["se"]),
                             "id": k, "model": m["name"], "org": m["org"],
                             "open_weights": "Open" if m["open"] else "Closed",
                             "score": r1(v["score"]), "coverage": round(v["cover"] * 100),
                             "confidence": confidence(v), "breakdown": s["job_breakdowns"][j][k],
                             "price_in": sc.get("price_in", {}).get(k), "price_out": sc.get("price_out", {}).get(k)})
    job_rows.sort(key=lambda r: (list(JOBS).index(r["job"]), r["rank"], r["pos"], r["model"]))
    dump("jobs.json", {"rows": job_rows, "meta": [{"label": "Date", "value": today},
                                                  {"label": "Needs at least", "value": f"{round(MIN_JOB_COVER * 100)}% of a job's weight"},
                                                  {"label": "Made by", "value": "build.py, JOBS"}]})
    news = []
    seen_news = set()
    for n in raw.get("news", []):
        # News and release windows advance even when the benchmark snapshot stays put.
        age = days_between(n.get("date"), edition_date)
        url = n.get("url", "")
        if age is None or age > NEWS_DAYS or age < 0 or not url.startswith("https://"):
            continue
        base_key = news_key(n)
        key = base_key
        suffix = 2
        while key in seen_news:
            key = f"{base_key}-{suffix}"
            suffix += 1
        seen_news.add(key)
        news.append({"key": key, "date": n["date"], "kind": n.get("kind", "other"), "org": n.get("org", ""),
                     "title": n.get("title", ""), "detail": n.get("detail", ""),
                     "source_name": n.get("source_name", ""), "url": url})
    news.sort(key=lambda n: (n["date"], n["key"]), reverse=True)
    dump("news.json", {"rows": news, "meta": [{"label": "Date", "value": edition_date},
                                              {"label": "Window", "value": f"last {NEWS_DAYS} days"}]})
    upcoming = []
    if os.path.exists(WATCH):
        with open(WATCH, encoding="utf-8") as f:
            watch = json.load(f).get("items", [])
        validate_watchlist(watch)
        for w in watch:
            url = w.get("url", "")
            if not url.startswith("https://") or (w.get("model_key") and w["model_key"] in by_id):
                continue  # shipped (now ranked), or no usable source
            by = w.get("expected_by") or ""
            left = days_between(edition_date, by) if by else None
            upcoming.append({"key": w["key"], "model": w["model"], "org": w.get("org", ""),
                             "expected": w.get("expected", ""), "expected_by": by,
                             "days_left": left, "overdue": left is not None and left < 0,
                             "status": w.get("status", "rumored"), "basis": w.get("basis", ""),
                             "source_name": w.get("source_name", ""), "url": url, "added": w.get("added", "")})
        upcoming.sort(key=lambda u: (u["expected_by"] == "", u["expected_by"] or "9999",
                                     {"confirmed": 0, "reported": 1, "rumored": 2}.get(u["status"], 3), u["model"]))
    dump("upcoming.json", {"rows": upcoming, "meta": [{"label": "Date", "value": edition_date},
                                                      {"label": "Made by", "value": "build.py, from watchlist.json"}]})
    dump("history.json", {"rows": hist, "meta": [{"label": "Days", "value": len(dates)},
                                                 {"label": "From", "value": dates[0] if dates else ""},
                                                 {"label": "To", "value": dates[-1] if dates else ""},
                                                 {"label": "Board dates", "value": board_dates},
                                                 {"label": "Board dates by day", "value": boards_by_day},
                                                 {"label": "First seen", "value": first_seen},
                                                 {"label": "Method from", "value": min((h["date"] for h in hist if h.get("method") == METHOD), default="")},
                                                 {"label": "Made by", "value": "build.py, one snapshot per daily run"}]})
    dump("changes.json", {"rows": changes, "meta": [{"label": "Date", "value": today},
                                                    {"label": "Compared with", "value": prev_date or ""}]})
    dump("labs.json", {"rows": lab_rows, "meta": [{"label": "Date", "value": today},
                                                  {"label": "Made by", "value": "build.py, from the model rankings"}]})
    shutil.copyfile(os.path.join(OUT, "history.json"), HIST)

    def top(n, key):
        return [r["model"] for r in sorted((r for r in rows if r[key + "_rank"]),
                                           key=lambda r: (r[key + "_rank"], r["model"]))][:n]
    print("date", today, "compared with", prev_date, "| rows", len(rows), "| history days", len(dates))
    for key in CATS:
        print(key, top(5, key))
    print("stale (not scored):", sorted(s["stale"]))
    for j in JOBS:
        print("job", j, [models[k]["name"] for k in sorted(s["jobs"][j], key=lambda k: s["jobs"][j][k]["pos"])[:3]])
    for c in changes:
        if c["kind"] == "leader":
            print("LEADER CHANGE:", c["category"], "-", c["model"], c["verb"], c["from_value"])
    print("news items", len(news), "| upcoming", len(upcoming))
    print("changes", len(changes))
    for c in changes[:12]:
        print("  ", c["kind"], c["category"], c["model"], c["from_value"], "->", c["to_value"])


if __name__ == "__main__":
    main()
