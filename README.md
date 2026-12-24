# AI model leaderboard

One page that pulls the public AI model leaderboards together and ranks models overall, for coding, for reasoning, on value, speed and popularity. It is refreshed once a day.

The live page is a Claude artifact (`index.html`). Its data comes from the JSON files in `out/`, which `build.py` makes from one hand-kept file, `raw.json`.

## Boards it reads

| Board | Used for |
|---|---|
| Artificial Analysis Intelligence Index | Overall, value, speed |
| LiveBench 2.0 | Overall, coding, reasoning, agentic, design, browser use, data, research |
| Vals Index | Overall, cost per test |
| Terminal-Bench 4.1 (Vals AI) | Coding |
| LMArena Text and WebDev | Overall and coding (kept at their last scores; drop out after 45 days) |
| ARC-AGI-2 and ARC-AGI-3 | Reasoning |
| Humanity's Last Exam (Scale Labs) | Reasoning, when the board is fresh |
| OpenRouter rankings | Popularity by weekly tokens among tracked models |
| Anthropic, DeepSeek and OpenRouter price pages | Token prices and the cost calculator |

Any board whose own date is more than 45 days old drops out of the scores by itself.

Popularity ranks and moves compare the tracked models on OpenRouter's weekly list. The Popularity tab lists other entries separately. The cost calculator includes every model with both token prices when the 80+ filter is off. Prices alone do not put a model in the rankings, history or maker counts.

## How the scores work

- **Overall:** AA index 30%, LiveBench 30%, Vals Index 25%, Arena Text 15%.
- **Coding:** LiveBench Coding 35%, Terminal-Bench 4.1 35%, Arena WebDev 30%.
- **Reasoning:** LiveBench Reasoning 40%, ARC-AGI-2 20%, ARC-AGI-3 20%, HLE 20%.
- Models present on every active board keep their exact weighted average. When a model is missing a full-range board, its expected score on that board is estimated linearly from overlapping models so skipping a harder board cannot inflate a score (top-15-only Arena Text still redistributes weight when missing). The "Best model for…" picker and the value, speed and popularity tabs are defined at the top of `build.py`.

## Files

| File | What it is |
|---|---|
| `index.html` | The page (a Claude artifact dashboard) |
| `raw.json` | Hand-recorded scores, prices, models and news. The only data file edited by hand |
| `watchlist.json` | Expected model releases for the "Coming soon" area |
| `history.json` | One snapshot per day; drives "What changed", moves and trends. Written by `build.py` |
| `build.py` | Turns `raw.json`, `history.json` and `watchlist.json` into `out/*.json`. No network |
| `build_web.py` | Wraps `index.html` and `out/*.json` into a standalone static site in `dist/` for Vercel or local hosting |
| `vercel.json` | Vercel build configuration (`build.py` + `build_web.py` -> `dist/`) |
| `make_docs.py` | Writes the page's data documents for upload |
| `REFRESH.md` | The daily refresh steps |
| `out/` | Built data the page reads: models, sources, history, changes, labs, jobs, news, upcoming |
| `tests/` | Standard-library `unittest` suite for `build.py`, `build_web.py` and `make_docs.py` |

## Rebuild and test

```
python3 -I build.py
python3 -I build_web.py
python3 -m unittest discover -s tests
```

Run `build.py` from the folder holding `raw.json`. It validates the inputs, writes `out/*.json` and `history.json`, and prints the top models per category, stale boards and any leader change. `build_web.py` packages a standalone site into `dist/` (which Vercel builds automatically via `vercel.json`) without modifying `index.html`'s Claude artifact format. Python 3 standard library only.

## Daily refresh

`REFRESH.md` covers how to re-read each board, update `raw.json` and `watchlist.json`, run `build.py`, and publish the updated files to the Claude artifact or GitHub. A commit or merge to `main` triggers Vercel to rebuild `dist/`.

In `raw.json`, `read_on` dates the benchmark snapshot and rank comparisons. News and release countdowns use `edition_date`, falling back to `read_on` when the edition date is absent. This lets a news update advance the page without adding a day of unchanged scores to history.
