# AI model leaderboard

Choose a model for a workload and budget, compare up to four models, and inspect the evidence behind each score. The page opens on Rankings, which also holds the sources, trends and the original cost calculator. Model finder, Compare and Updates (news, changes and expected releases) are one click away.

The dashboard is a self-contained Claude artifact fragment (`index.html`). It reads the eight JSON files in `out/`. The Vercel build wraps the same fragment in a static page.

## Finder and comparison

Choose a job and enter monthly input and output in millions of tokens. The finder chooses the highest job score among priced models within budget, then shows the top priced result and the best strictly cheaper alternative when distinct. Equal scores favor lower cost, higher coverage and then a stable model ID. Each score comes with its margin of error, and the finder says when the pick is too close to the top score to call. A missing price is never treated as free. If no model fits, the minimum cost is shown.

Monthly estimates use the listed input and output rates and round to cents. Job scores retain the published benchmark weights, including any low-price component. Changing volume changes the cost estimate and budget eligibility.

Compare the shortlist or add individual models. Savings use the first model as the baseline. Differences inside the margin of error are not counted as a lead or a gap. Copy link preserves the workload, budget, open-weights preference and ordered comparison IDs in the URL fragment. Recipients see the latest available snapshot. The button is hidden when the page runs inside a Claude artifact, where the address can't be shared. The site does not require an account or a server-side database.

Context windows, input types and selected features come from exact model matches in the [OpenRouter catalog](https://openrouter.ai/api/v1/models). Each record links to the provider listing and carries its check date. A missing listing is unknown. Route-specific limits can differ.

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
| OpenRouter rankings | Usage only, never scored: weekly tokens among tracked models and share of coding spend |
| Anthropic, DeepSeek and OpenRouter price pages | Token prices and the cost calculator |

Any board whose own date is more than 45 days old drops out of the scores by itself.

Popularity ranks and moves compare the tracked models on OpenRouter's weekly list. The Popularity tab lists other entries separately, along with each model's share of OpenRouter's coding spend. The cost calculator includes every model with both token prices when the 80+ filter is off. Prices, or scores on too few boards, do not put a model in the rankings, history or maker counts; the tables list such models as not ranked yet, with the reason.

## How the scores work

Each board has a base weight, multiplied by how hard it is to game: x1.5 for fresh or private questions (LiveBench, Vals Index, ARC-AGI), x1 for Terminal-Bench (public tasks, one fixed harness), x0.75 for public tests or human votes (Artificial Analysis index, LMArena). Weights are rescaled to 100%.

- **Overall:** LiveBench 39%, Vals Index 32%, AA index 19%, Arena Text 10%.
- **Coding:** LiveBench Coding 48%, Terminal-Bench 4.1 32%, Arena WebDev 20%.
- **Reasoning:** LiveBench Reasoning 50%, ARC-AGI-2 25%, ARC-AGI-3 25% (HLE is past 45 days, so out).
- Only measured scores count. Nothing is estimated for a missing board; it shows as a gap and widens the model's margin. A model is ranked when its boards carry at least 75% of the weight and its margin is within ±12 points.
- Each score has a margin (about two standard errors) from each board's question or task count. Models closer than two standard errors of their difference share a rank (shown as =2), so a category can have several models at #1.
- OpenRouter usage (weekly tokens and share of coding spend) is shown beside the rankings, never scored.
- The "Best model for…" picker and the value, speed and popularity tabs are defined at the top of `build.py`.

Click a model, or the margin beside its score, to inspect its scaled inputs, source dates, effective weights and point contributions. The measured percentage is the share of the weight, over the boards that count today, that the model has a result for. The published Overall score counts as one input for bulk work. A missing board is shown as a gap: it has no value, no weight and no points. Models that aren't ranked yet have the same breakdown.

In Overall, Coding and Reasoning, **Try different weights and ties** opens a local preview. Sliders reweight the published scaled inputs and rank the models by the same rules as `build.py`: measured scores only, boards carrying at least 75% of the chosen weight, a margin within ±12, and shared ranks inside the margin of error. Untouched sliders give the published ranks. The spread allowed for a gap stays at its published value. Optional tie bands group scores within a chosen distance of each group's highest score instead. These are user preferences, with no change to published ranks or history.

## Files

| File | What it is |
|---|---|
| `index.html` | The page (a Claude artifact dashboard) |
| `raw.json` | Scores, prices, models, dated specifications and news |
| `watchlist.json` | Expected model releases for the "Coming soon" area |
| `history.json` | One snapshot per day; drives "What changed", moves and trends. Written by `build.py`. Days from Dec 20, 2026 on use the current scoring; Dec 18 and 19 keep the scores published then |
| `build.py` | Turns `raw.json`, `history.json` and `watchlist.json` into `out/*.json`. No network |
| `build_web.py` | Wraps `index.html` and `out/*.json` into a standalone static site in `dist/` for Vercel or local hosting |
| `vercel.json` | Vercel build configuration (`build.py` + `build_web.py` -> `dist/`) |
| `make_docs.py` | Writes the page's data documents for upload |
| `REFRESH.md` | The daily refresh steps |
| `out/` | Built data the page reads: models, sources, history, changes, labs, jobs, news, upcoming |
| `validate_data.py` | Offline input checks and optional clean rebuild comparison |
| `tests/` | Python unit and integration tests plus Node tests of the dashboard's decision rules |

## Rebuild and test

```
python3 -I validate_data.py
python3 -I build.py
python3 -I build_web.py
python3 -m unittest discover -s tests
node --test tests/decisions.test.cjs
python3 -I validate_data.py --check-generated
```

GitHub Actions runs these checks on pull requests and pushes to `main`. The last command rebuilds the datasets and site in a temporary directory, comparing history and all eight datasets with the checkout except for the build timestamp. Checks need no network access or package installs. Node is needed only for JavaScript tests. Preview the site with `python3 -m http.server 8000 --directory dist`.

Run `build.py` from the folder holding `raw.json`. It validates the inputs, writes `out/*.json` and `history.json`, and prints the top models per category, stale boards and any leader change (a new sole #1, or a model joining a shared one). `build_web.py` packages a standalone site into `dist/` (which Vercel builds automatically via `vercel.json`) without modifying `index.html`'s Claude artifact format. Python 3 standard library only.

## Daily refresh

`REFRESH.md` covers how to re-read each board, update `raw.json` and `watchlist.json`, run `build.py`, and publish the updated files to the Claude artifact or GitHub. A commit or merge to `main` triggers Vercel to rebuild `dist/`.

In `raw.json`, `read_on` dates the benchmark snapshot and rank comparisons. News and release countdowns use `edition_date`, falling back to `read_on` when the edition date is absent. This lets a news update advance the page without adding a day of unchanged scores to history.
