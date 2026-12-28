"""Recompute composite rankings under publisher omissions and hidden measurements."""
from statistics import mean, median


def _holdout(sample, category, baseline, score_fn):
    """Count every refit. Only ranked models with a fitted estimate enter shift statistics."""
    scores = sample["scores"]
    before = baseline["combined"][category]
    ranks = baseline["ranks"][category]
    errors, moved = [], 0
    attempted = lost = skipped = 0
    for metric, values in scores.items():
        # Absence on a top-N Arena list can trigger a cutoff. Hiding any board
        # leader can also change the normalization for every other model.
        if metric in sample["arena_boards"] or not values:
            continue
        maximum = max(values.values())
        for key, value in sorted(values.items()):
            if value == maximum or key not in before:
                continue
            attempted += 1
            masked = values.copy()
            del masked[key]
            refit = score_fn({**sample, "scores": {**scores, metric: masked}})
            after = refit["combined"][category]
            if key not in after:
                lost += 1
                continue
            parts = refit["breakdowns"][category][key]["parts"]
            if not any(p["metric"] == metric and p["status"] == "estimated" for p in parts):
                skipped += 1
                continue
            errors.append(abs(before[key][0] - after[key][0]))
            if abs(ranks[key] - refit["ranks"][category][key]) >= 3:
                moved += 1
    return {"attempted": attempted, "lost": lost, "skipped": skipped,
            "trials": len(errors), "mae": round(mean(errors), 2) if errors else None,
            "median": round(median(errors), 2) if errors else None, "moved3": moved}


def analyze(raw, baseline, score_fn, *, publisher_fn):
    """Use the production scorer for each refit without changing the published data.

    A model's best and worst ranks include its baseline. Eligibility counts only
    omission scenarios. Losing eligibility is distinct from finishing last.
    """
    report = {}
    for category, details in baseline["breakdowns"].items():
        # All models share the category's configured inputs. Projecting to them
        # keeps the refits independent of the cost of computing other categories.
        parts = next(iter(details.values()))["parts"] if details else []
        publishers = {p["metric"]: publisher_fn(p["source"]) for p in parts
                      if p["status"] not in ("stale", "unavailable")}
        scores = {m: raw["scores"][m] for m in publishers}
        sample = {**raw, "scores": scores}
        sources = sorted({p for p in publishers.values() if p})
        models = {key: {"best": rank, "worst": rank, "eligible": 0, "total": len(sources),
                        "lost_publishers": []}
                  for key, rank in baseline["ranks"][category].items()}
        omissions = []
        for source in sources:
            # Remove keys entirely so the scorer cannot synthesize an Arena
            # cutoff on a board that was supposed to be absent.
            remaining = {m: vals for m, vals in scores.items() if publishers[m] != source}
            ranks = score_fn({**sample, "scores": remaining})["ranks"][category]
            omissions.append({"source": source, "ranked": len(ranks)})
            for key, row in models.items():
                if key not in ranks:
                    row["lost_publishers"].append(source)
                    continue
                rank = ranks[key]
                row["eligible"] += 1
                row["best"] = min(row["best"], rank)
                row["worst"] = max(row["worst"], rank)
        report[category] = {"models": models, "omissions": omissions,
                            "holdout": _holdout(sample, category, baseline, score_fn)}
    return report
