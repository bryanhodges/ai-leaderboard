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
| OpenRouter rankings | Popularity (weekly tokens) |
| Anthropic, DeepSeek and OpenRouter price pages | Token prices and the cost calculator |

Any board whose own date is more than 45 days old drops out of the scores by itself.

## How the scores work

Each board has a base weight, multiplied by how hard it is to game: x1.5 for fresh or private questions (LiveBench, Vals Index, ARC-AGI), x1 for Terminal-Bench (public tasks, one fixed harness), x0.75 for public tests or human votes (Artificial Analysis index, LMArena). Weights are rescaled to 100%.

- **Overall:** LiveBench 39%, Vals Index 32%, AA index 19%, Arena Text 10%.
- **Coding:** LiveBench Coding 48%, Terminal-Bench 4.1 32%, Arena WebDev 20%.
- **Reasoning:** LiveBench Reasoning 50%, ARC-AGI-2 25%, ARC-AGI-3 25% (HLE is past 45 days, so out).
- Only measured scores count. Nothing is estimated for a missing board; it shows as a gap and widens the model's margin. A model is ranked when its boards carry at least 75% of the weight and its margin is within ±12 points.
- Each score has a margin (about two standard errors) from each board's question or task count. Models closer than two standard errors of their difference share a rank (shown as =2).
- OpenRouter usage (weekly tokens and share of coding spend) is shown beside the rankings, never scored.
- The "Best model for…" picker and the value, speed and popularity tabs are defined at the top of `build.py`.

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

`REFRESH.md` has the full steps: re-read each board, update `raw.json` and `watchlist.json`, run `build.py`, and publish the updated files (to the Claude artifact and/or via a commit/PR to `main`, which triggers Vercel to rebuild `dist/` automatically). Check `raw.json`'s `read_on` field for the latest snapshot date.
