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
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stability
import provenance

HERE = os.getcwd()
RAW = os.path.join(HERE, "raw.json")
HIST = os.path.join(HERE, "history.json")
WATCH = os.path.join(HERE, "watchlist.json")
OUT = os.path.join(HERE, "out")

VALUE_FLOOR = 60      # a model needs this Overall score to be ranked on Value
SPEED_FLOOR = 45      # and this AA Intelligence Index to be ranked on Speed

# Combined scores: metric -> weight. Missing full-range boards are estimated from
# observed boards via linear calibration. Estimates can shift ranks in either direction.
# min_n = fewest real metrics needed to be ranked.
COMBOS = {
    "overall":   {"weights": {"aa_index": 0.3, "lb_overall": 0.3, "vals_index": 0.25, "arena_text": 0.15}, "min_n": 2},
    "coding":    {"weights": {"lb_coding": 0.35, "tbench": 0.35, "arena_webdev": 0.3}, "min_n": 1},
    "reasoning": {"weights": {"lb_reasoning": 0.4, "arc_agi_2": 0.2, "arc_agi_3": 0.2, "hle": 0.2}, "min_n": 2},
}
STALE_DAYS = 45       # a scored board older than this (by its own date) drops out of every score
NEWS_DAYS = 30        # news items shown on the page
# "Best model for..." jobs: metric -> weight. "cheap" is a 0-100 score for low token
# prices (log scale, 3 parts input to 1 part output); "overall" is the Overall score.
# Every other metric is scaled so its board leader scores 100. Eligibility uses
# active boards. Reported coverage always uses the full default mix.
JOBS = {
    "qa": {"name": "Test automation and QA", "weights": {"lb_coding": 0.2, "tbench": 0.25, "lb_browser": 0.15, "lb_agentic": 0.1, "programbench": 0.15, "cheap": 0.15}},
    "agents": {"name": "Coding agents", "weights": {"tbench": 0.35, "lb_agentic": 0.15, "lb_coding": 0.15, "programbench": 0.2, "arena_webdev": 0.15}},
    "bulk": {"name": "Cheap bulk work", "weights": {"overall": 0.45, "cheap": 0.55}, "min_overall": VALUE_FLOOR},
    "reasoning": {"name": "Hard reasoning and research", "weights": {"lb_reasoning": 0.25, "arc_agi_2": 0.2, "arc_agi_3": 0.2, "lb_research": 0.2, "vals_index": 0.15}},
    "data": {"name": "Data analysis", "weights": {"lb_data": 0.4, "excel": 0.5, "lb_reasoning": 0.1}},
    "frontend": {"name": "Web and UI building", "weights": {"lb_design": 0.25, "webapps": 0.35, "arena_webdev": 0.25, "lb_coding": 0.15}},
}
MIN_JOB_COVER = 0.6
TASK_TESTS = {"programbench": "ProgramBench", "webapps": "Vibe Code Bench v1.1.1", "excel": "Excel Modeling v1.1"}
METRIC_NAMES = {"aa_index": "Artificial Analysis index", "lb_overall": "LiveBench overall", "vals_index": "Vals Index",
                "arena_text": "LMArena Text", "lb_coding": "LiveBench Coding", "tbench": "Terminal-Bench 4.1",
                "arena_webdev": "LMArena WebDev", "lb_reasoning": "LiveBench Reasoning", "arc_agi_2": "ARC-AGI-2",
                "arc_agi_3": "ARC-AGI-3", "hle": "Humanity's Last Exam", "lb_browser": "LiveBench Browser Use",
                "lb_agentic": "LiveBench Agentic", "lb_research": "LiveBench Research", "lb_data": "LiveBench Data Analysis",
                "lb_design": "LiveBench Design", "cheap": "low token price", "overall": "Overall score", **TASK_TESTS}
ELO_METRICS = {"arena_text", "arena_webdev"}
PERCENT_METRICS = {*TASK_TESTS, "lb_overall", "lb_coding", "lb_agentic", "lb_reasoning", "lb_design", "lb_browser",
                   "lb_data", "lb_research", "vals_index", "tbench", "arc_agi_2", "arc_agi_3", "hle"}
SCORED_METRICS = (
    {m for c in COMBOS.values() for m in c["weights"]}
    | {m for j in JOBS.values() for m in j["weights"] if m not in ("cheap", "overall")}
    | {"aa_cost_per_task", "aa_minutes_per_task", "lb_cost_per_success", "vals_cost_per_test"}
)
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


def rank(scores, reverse=False, *, precision=1):
    """Tie scores at the published precision, or only on exact matches for None."""
    sign = 1 if reverse else -1
    order = sorted(scores, key=lambda k: (sign * scores[k], k))
    out, prev, prev_rank = {}, None, 0
    for i, k in enumerate(order, 1):
        s = scores[k] if precision is None else round(scores[k], precision)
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


def blend_scores(normed, weights, elig, regressable=None, *, inputs=None):
    """Weighted average with iterative OLS estimation for missing full-range boards.

    Models present on every board keep their exact weighted average. When a model is
    missing a full-range board, that board's expected score is estimated linearly from
    the model's combined score across overlapping models (slope >= 0, clipped to 0-100).
    Non-regressable top-N-only boards (e.g., Arena Text with impute=false) redistribute
    their weight across the remaining boards rather than extrapolating from top-15 models.

    When supplied, inputs records the actual normalized values used on the last
    iteration. Re-estimating missing values from rounded scores would change them.
    """
    active = {m: w for m, w in weights.items() if m in normed and normed[m]}
    if not active or not elig:
        return {}
    if regressable is None:
        regressable = set(active)
    scores = {}
    for k in elig:
        have = [m for m in active if k in normed[m]]
        if have:
            scores[k] = sum(normed[m][k] * active[m] for m in have) / sum(active[m] for m in have)
    elig_keys = list(scores)
    if not elig_keys:
        return {}
    if inputs is not None:
        inputs.update({k: {} for k in elig_keys})
    for _ in range(60):
        reg = {}
        for m in regressable:
            if m not in active:
                continue
            ks = [k for k in elig_keys if k in normed[m]]
            if len(ks) < 2:
                reg[m] = (1.0, 0.0)
                continue
            xs = [scores[k] for k in ks]
            ys = [normed[m][k] for k in ks]
            mx = sum(xs) / len(xs)
            my = sum(ys) / len(ys)
            vx = sum((x - mx) ** 2 for x in xs)
            cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
            a = max(0.0, cov / vx) if vx > 1e-9 else 0.0
            b = my - a * mx
            reg[m] = (a, b)
        updated = {}
        max_diff = 0.0
        for k in elig_keys:
            num, den = 0.0, 0.0
            for m, w in active.items():
                if k in normed[m]:
                    val = normed[m][k]
                elif m in regressable:
                    a, b = reg[m]
                    val = max(0.0, min(100.0, a * scores[k] + b))
                else:
                    continue
                if inputs is not None:
                    inputs[k][m] = val
                num += val * w
                den += w
            updated[k] = num / den if den > 0 else scores[k]
            max_diff = max(max_diff, abs(updated[k] - scores[k]))
        scores = updated
        if max_diff < 1e-7:
            break
    return scores


def publisher(source):
    """Group boards from the same publisher before counting or omitting them."""
    if source in ("vals", "tbench", *TASK_TESTS):
        return "vals"
    if source in ELO_METRICS:
        return "arena"
    return source


def evidence_rating(parts, today, overall=None):
    """Describe support, not a probability. Count each publisher once."""
    publishers, dates = set(), []
    direct = 0
    for part in parts:
        if part["status"] == "derived" and overall:
            nested = overall["confidence"]
            direct += part["default_weight"] * nested["direct"] / 100
            publishers.update(nested["publishers"])
            if nested["oldest"]:
                dates.append(nested["oldest"])
        if part["status"] != "measured":
            continue
        if part["date"]:
            dates.append(part["date"])
        direct += part["default_weight"]
        source = part["source"]
        if source and part["metric"] != "cheap":
            publishers.add(publisher(source))
    oldest = min(dates, default=None)
    rating = "Limited"
    if len(publishers) >= 2 and direct >= 60:
        fresh = oldest and 0 <= days_between(oldest, today) <= 30
        rating = "High" if direct >= 80 and fresh else "Moderate"
    return {"level": rating, "publishers": sorted(publishers), "direct": round(direct), "oldest": oldest}


def score_breakdowns(inputs, weights, normed, raw, stale, overall=None):
    """Explain a blend without changing its scores or eligibility.

    Coverage uses the configured weights, just like job eligibility. Effective
    weights sum to 100 after excluding stale boards and missing top-N results.
    The bulk job counts Overall as an available input, but its own breakdown
    distinguishes measurements from estimates inside that composite.
    """
    sources = {x["id"]: x for x in raw["sources"]}
    by_metric = {m: x for x in sources.values() for m in x.get("metrics", [])}
    configured = sum(weights.values())
    result = {}
    for k, values in inputs.items():
        used = sum(weights[m] for m in values)
        covered = 0.0
        parts = []
        for m, w in weights.items():
            source = by_metric.get(m, {})
            if m == "cheap":
                vendor = str(raw.get("price_sources", {}).get(k, ""))
                source = sources.get(f"{vendor.lower()}_prices", {})
            val = values.get(m)
            if m in stale:
                status = "stale"
            elif not normed.get(m):
                status = "unavailable"
            elif val is None:
                status = "missing"
            elif k not in normed[m]:
                status = "estimated"
            elif m in ELO_METRICS and k not in raw["scores"].get(m, {}):
                status = "cutoff"
            else:
                status = "derived" if m == "overall" else "measured"
                covered += w
            weight = w / used if val is not None else 0
            parts.append({
                "metric": m, "name": METRIC_NAMES[m], "source": source.get("id"),
                "date": raw["read_on"] if m == "overall" else source.get("board_date") or None,
                "status": status, "value": round(val, 10) if val is not None else None,
                "default_weight": round(100 * w / configured, 8), "weight": round(100 * weight, 8),
                "contribution": round(val * weight, 10) if val is not None else None,
            })
        result[k] = {"coverage": round(100 * (covered / configured)), "parts": parts,
                     "confidence": evidence_rating(parts, raw["read_on"], (overall or {}).get(k))}
    return result


def score(raw, *, categories_only=False):
    """All combined scores and ranks for one raw.json."""
    validate_raw(raw)
    models, boards = raw["models"], raw["arena_boards"]
    stale = stale_metrics(raw)
    board_dates = metric_board_dates(raw)
    sc = {m: v for m, v in raw["scores"].items() if m not in stale}

    combined, breakdowns, imputed = {}, {}, {m: set() for m in ELO_METRICS}
    for name, c in COMBOS.items():
        # A model scored on this combo's other boards but missing from an
        # Arena top-15 list is counted at the 15th-place score when the board
        # is current enough for that (impute: true) and the model existed by
        # that snapshot date; models released afterward are calibrated via OLS.
        filled = {m: dict(sc.get(m, {})) for m in c["weights"]}
        others = {k for m in c["weights"] if m not in ELO_METRICS for k in sc.get(m, {})}
        for m in c["weights"]:
            if m in ELO_METRICS and m in sc and boards[m].get("impute"):
                bd = board_dates.get(m)
                for k in others - set(filled[m]):
                    if not released_after(models[k], bd):
                        filled[m][k] = boards[m]["cutoff"]
                        imputed[m].add(k)
        normed = {m: norm(m, filled[m], boards) for m in filled if filled[m]}
        normed = {m: v for m, v in normed.items() if v}
        elig = {}
        for k in models:
            real_n = sum(1 for m in normed if k in sc.get(m, {}))
            if real_n >= c["min_n"]:
                elig[k] = real_n
        regressable = {m for m in normed if not (m in ELO_METRICS and not boards[m].get("impute"))}
        inputs = {}
        blended = blend_scores(normed, c["weights"], list(elig), regressable, inputs=inputs)
        breakdowns[name] = score_breakdowns(inputs, c["weights"], normed, raw, stale)
        combined[name] = {k: (blended[k], elig[k]) for k in blended}

    ranks = {n: rank({k: v[0] for k, v in combined[n].items()}) for n in combined}
    if categories_only:
        return {"combined": combined, "breakdowns": breakdowns, "ranks": ranks, "stale": stale}
    overall = {k: v[0] for k, v in combined["overall"].items()}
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

    ranks["value"] = rank({k: v[0] for k, v in value.items()})
    ranks["speed"] = rank(mins, reverse=True)
    # Open weights: ranked on LiveBench overall, the one board that scores them all.
    ranks["open"] = rank({k: v for k, v in lb_ov.items() if models[k]["open"]})
    ranks["popularity"] = rank(sc.get("openrouter_tokens_t", {}), precision=None)

    # "Best model for..." jobs.
    base_pct, real_sets = {}, {}
    for m, vals in sc.items():
        if m in ELO_METRICS:
            if vals:
                real_sets[m] = set(vals)
        elif isinstance(vals, dict) and vals and all(is_number(v) for v in vals.values()):
            n_vals = norm(m, vals, boards)
            if n_vals:
                base_pct[m] = n_vals
                real_sets[m] = set(vals)
    prices = {k: blended_price(sc, k) for k, quote in provenance.prices(raw).items()
              if quote["status"] == "verified"}
    base_pct["cheap"] = {k: 100 - v for k, v in log_scale({k: p for k, p in prices.items() if p and p > 0}).items()}
    real_sets["cheap"] = set(base_pct["cheap"])
    base_pct["overall"] = overall
    real_sets["overall"] = set(overall)

    jobs, job_breakdowns = {}, {}
    for j, spec in JOBS.items():
        w_spec = spec["weights"]
        tw = sum(w_spec.values())
        job_pct = {m: base_pct[m] for m in w_spec if m in base_pct}
        others = {k for m in w_spec if m not in ELO_METRICS for k in real_sets.get(m, ())}
        for m in w_spec:
            if m in ELO_METRICS and m in sc and sc[m]:
                filled = dict(sc[m])
                if boards[m].get("impute"):
                    bd = board_dates.get(m)
                    for k in others - set(filled):
                        if not released_after(models[k], bd):
                            filled[k] = boards[m]["cutoff"]
                n_vals = norm(m, filled, boards)
                if n_vals:
                    job_pct[m] = n_vals
        # Only relax eligibility for whole missing feeds, never individual holes.
        active_weight = sum(w_spec[m] for m, values in job_pct.items() if values)
        covs = {}
        for k in models:
            if "cheap" in w_spec and k not in real_sets["cheap"]:
                continue
            if spec.get("min_overall") is not None and overall.get(k, -1) < spec["min_overall"]:
                continue
            real_w = sum(w for m, w in w_spec.items() if k in real_sets.get(m, ()))
            cover = real_w / tw if tw > 0 else 0.0
            skill = any(m != "cheap" and k in real_sets.get(m, ()) for m in w_spec)
            if skill and real_w + 1e-9 >= MIN_JOB_COVER * active_weight:
                covs[k] = cover
        # A skill score cannot predict the price of an API route.
        regressable = {m for m in job_pct if m != "cheap" and not (m in ELO_METRICS and not boards[m].get("impute"))}
        inputs = {}
        blended = blend_scores(job_pct, w_spec, list(covs), regressable, inputs=inputs)
        job_breakdowns[j] = score_breakdowns(inputs, w_spec, job_pct, raw, stale, breakdowns["overall"])
        jobs[j] = {k: (blended[k], covs[k]) for k in blended}
    return {"combined": combined, "value": value, "speed": mins, "ranks": ranks,
            "imputed": imputed, "stale": stale, "jobs": jobs,
            "breakdowns": breakdowns, "job_breakdowns": job_breakdowns}


def r1(x):
    return None if x is None else round(x, 1)


def news_key(item):
    slug = re.sub(r"[^a-z0-9]+", "-", f"{item.get('org', '')}-{item.get('title', '')}".lower()).strip("-")
    return f"{item.get('date', '')}:{slug[:48]}"


# Only the maker's own publication can substantiate a confirmed announcement.
# An official host identifies the publisher, not the truth of its claims.
OFFICIAL_HOSTS = {
    "OpenAI": {"openai.com"}, "Anthropic": {"www.anthropic.com", "claude.com"},
    "Google DeepMind": {"deepmind.google"}, "Google": {"deepmind.google", "blog.google"},
    "DeepSeek": {"api-docs.deepseek.com"}, "Mistral": {"docs.mistral.ai", "mistral.ai"},
    "Moonshot AI": {"platform.kimi.ai"}, "NVIDIA": {"nvidianews.nvidia.com", "blogs.nvidia.com"},
    "xAI": {"x.ai"}, "Meta": {"ai.meta.com"}, "Alibaba": {"docs.qwencloud.com", "qwen.ai"},
}


def official(item):
    return urlsplit(item.get("url", "")).hostname in OFFICIAL_HOSTS.get(item.get("org"), ())


def snapshot(raw, s):
    """One history row per ranked model for this raw.json's date."""
    rows = []
    for k, m in raw["models"].items():
        row = {"date": raw["read_on"], "id": k, "model": m["name"], "org": m["org"]}
        for n in ("overall", "coding", "reasoning"):
            v = s["combined"][n].get(k)
            row[n] = r1(v[0]) if v else None
        v = s["value"].get(k)
        row["value"] = r1(v[0]) if v else None
        row["speed_min"] = s["speed"].get(k)
        for c in CATS:
            row[c + "_rank"] = s["ranks"][c].get(k)
        if any(row[c + "_rank"] is not None for c in CATS):
            rows.append(row)
    return rows


def price_snapshot(raw):
    """Published input/output USD per million tokens, including unranked models."""
    scores = raw["scores"]
    price_in, price_out = scores.get("price_in", {}), scores.get("price_out", {})
    dates = {s["id"]: s.get("board_date") for s in raw["sources"]}
    checks = provenance.prices(raw)
    prices = {}
    for key in sorted(price_in.keys() & price_out.keys()):
        source = raw.get("price_sources", {}).get(key)
        prices[key] = {
            "price_in": price_in[key], "price_out": price_out[key],
            "source": source, "source_date": dates.get(f"{source.lower()}_prices") if source else None,
        }
        quote = checks.get(key, {})
        if quote.get("observed_at"):
            prices[key].update(quote)
            prices[key]["source_date"] = quote["observed_at"][:10]
    return prices


def daily_prices(raw, previous):
    """Replace the full snapshot on rebuild. A price-only day may have no ranks."""
    days = dict(previous) if isinstance(previous, dict) else {}
    days[raw["read_on"]] = price_snapshot(raw)
    return {date: days[date] for date in sorted(days)[-KEEP_DAYS:]}


def main():
    with open(RAW, encoding="utf-8") as f:
        raw = json.load(f)
    models, sc = raw["models"], raw["scores"]
    today = raw["read_on"]
    edition_date = raw.get("edition_date") or today
    raw_edition = (raw.get("edition") or "").strip()
    edition = raw_edition.capitalize() if raw_edition else ""
    provenance.validate(raw)
    s = score(raw)
    audit = stability.analyze(raw, s, lambda sample: score(sample, categories_only=True), publisher_fn=publisher)
    for category, report in audit.items():
        for key, sensitivity in report.pop("models").items():
            detail = s["breakdowns"][category][key]
            detail["stability"] = sensitivity
            detail["tier"] = "provisional" if detail["confidence"]["level"] == "Limited" else "supported"
    quotes = provenance.prices(raw)
    release = {}
    if os.path.isfile("release.json"):
        with open("release.json", encoding="utf-8") as f:
            release = json.load(f)
    combined, value, ranks, imputed = s["combined"], s["value"], s["ranks"], s["imputed"]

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
            row[n] = r1(v[0]) if v else None
            row[n + "_rank"] = ranks[n].get(k)
            row[n + "_sources"] = v[1] if v else 0
        v = value.get(k)
        row["value"] = r1(v[0]) if v else None
        row["value_rank"] = ranks["value"].get(k)
        row["speed_min"] = s["speed"].get(k)
        row["speed_rank"] = ranks["speed"].get(k)
        row["open_rank"] = ranks["open"].get(k)
        row["tokens_week_t"] = sc.get("openrouter_tokens_t", {}).get(k)
        row["popularity_rank"] = ranks["popularity"].get(k)
        row["arena_text_below_cutoff"] = k in imputed["arena_text"]
        row["arena_webdev_below_cutoff"] = k in imputed["arena_webdev"]
        for metric in ("aa_index", "lb_overall", "vals_index", "arena_text", "lb_coding", "tbench", "arena_webdev",
                       "lb_agentic", "lb_reasoning", "lb_design", "lb_browser", "lb_data", "lb_research",
                       "arc_agi_2", "arc_agi_3", "hle",
                       "aa_cost_per_task", "aa_minutes_per_task", "lb_cost_per_success", "vals_cost_per_test",
                       "price_in", "price_out"):
            row[metric] = sc.get(metric, {}).get(k)
        row["price_source"] = raw.get("price_sources", {}).get(k, "")
        if k in quotes:
            row["quote"] = quotes[k]
        row["observations"] = {metric: records[k] for metric, records in raw.get("observations", {}).items()
                               if k in records and metric != "provider_stats"}
        if m.get("aliases"):
            row["aliases"] = m["aliases"]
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
        row["task_tests"] = {
            name: {"score": sc[name][k], "cost": raw.get("task_costs", {}).get(name, {}).get(k)}
            for name in TASK_TESTS if k in sc.get(name, {})
        }
        if k in raw.get("provider_stats", {}):
            row["providers"] = raw["provider_stats"][k]
        specs = raw.get("model_specs", {}).get(k)
        if specs is not None:
            row["specs"] = specs
        if any(row[c + "_rank"] is not None for c in CATS):
            rows.append(row)
        elif (row["price_in"] is not None and row["price_out"] is not None
              or row["task_tests"] or row.get("providers")):
            # Allow profiles and comparisons without affecting ranks or maker counts.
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
                new_leaders = [r for r in lead_now if r["id"] not in prev_ids]
                replaced = [h["model"] for h in sorted(lead_prev, key=lambda h: h["model"]) if h["id"] not in now_ids]
                if new_leaders:
                    from_name = ", ".join(replaced or [h["model"] for h in sorted(lead_prev, key=lambda h: h["model"])])
                    for nl in new_leaders:
                        changes.append({"kind": "leader", "category": CAT_NAMES[c], "model": nl["model"],
                                        "model_id": nl["id"], "from_value": from_name,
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
        {"label": "Reference benchmarks", "value": raw.get("references", {})},
        {"label": "Compared with", "value": prev_date or ""},
        {"label": "Value floor (Overall)", "value": VALUE_FLOOR},
        {"label": "Speed floor (AA index)", "value": SPEED_FLOOR},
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
        sr["metrics"] = x.get("metrics", [])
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
        src_rows.append(sr)
    other = "; ".join(f'{o["model"]} {o["tokens_week_t"]}T' for o in raw.get("openrouter_other", []))
    coverage = {
        "total": sum(map(len, sc.values())) + sum(map(len, raw.get("task_costs", {}).values())),
        "recorded": sum(len(v) for m, v in raw.get("observations", {}).items() if m != "provider_stats"),
    }
    dump("sources.json", {"rows": src_rows, "meta": [{"label": "Read on", "value": today},
                                                     {"label": "Score audit", "value": audit},
                                                     {"label": "Observation coverage", "value": coverage},
                                                     {"label": "Release", "value": release},
                                                     {"label": "OpenRouter models outside this table", "value": other}]})
    job_rows = []
    for j, spec in JOBS.items():
        res = s["jobs"][j]
        rk = rank({k: v[0] for k, v in res.items()})
        wdesc = ", ".join(f"{METRIC_NAMES.get(m, m)} {round(w * 100)}%" for m, w in spec["weights"].items())
        for k, (val, cover) in res.items():
            m = models[k]
            job_rows.append({"key": f"{j}:{k}", "job": j, "job_name": spec["name"], "weights": wdesc,
                             "rank": rk[k], "id": k, "model": m["name"], "org": m["org"],
                             "open_weights": "Open" if m["open"] else "Closed",
                             "score": r1(val), "coverage": round(cover * 100),
                             "breakdown": s["job_breakdowns"][j][k],
                             "quote_status": quotes.get(k, {}).get("status"),
                             "price_in": sc.get("price_in", {}).get(k), "price_out": sc.get("price_out", {}).get(k)})
    job_rows.sort(key=lambda r: (list(JOBS).index(r["job"]), r["rank"], r["model"]))
    dump("jobs.json", {"rows": job_rows, "meta": [{"label": "Date", "value": today},
                                                  {"label": "Needs at least", "value": f"{round(MIN_JOB_COVER * 100)}% of active weight"},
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
                     "source_name": n.get("source_name", ""), "url": url,
                     "attribution": "Official source" if official(n) else "Reported"})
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
                                                 {"label": "Daily prices", "value": daily_prices(raw, meta_val("Daily prices"))},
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
        print("job", j, [models[k]["name"] for k in sorted(s["jobs"][j], key=lambda k: (-s["jobs"][j][k][0], k))[:3]])
    for c in changes:
        if c["kind"] == "leader":
            print("LEADER CHANGE:", c["category"], "-", c["model"], "replaced", c["from_value"])
    print("news items", len(news), "| upcoming", len(upcoming))
    print("changes", len(changes))
    for c in changes[:12]:
        print("  ", c["kind"], c["category"], c["model"], c["from_value"], "->", c["to_value"])


if __name__ == "__main__":
    main()
