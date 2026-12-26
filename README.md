# AI model leaderboard

Rankings opens by default. Use Model finder to choose a model for your workload and budget, Compare to inspect up to four models, and Watchlist to follow prices. Updates contains news, changes and expected releases.

The dashboard is a self-contained Claude artifact fragment (`index.html`). It reads the eight JSON files in `out/`. The Vercel build wraps the same fragment in a static page.

## Finder and comparison

Choose a job and enter monthly input and output in millions of tokens. The finder chooses the highest job score among priced models within budget, then shows the top priced result and the best strictly cheaper alternative when distinct. Tied scores favor lower cost, higher coverage and then a stable model ID. A missing price is never treated as free. If no model fits, the minimum cost is shown.

Monthly estimates use the listed input and output rates and round to cents. Job scores retain the published benchmark weights, including any low-price component. Changing volume changes the cost estimate and budget eligibility.

Compare the shortlist or add individual models. Savings use the first model as the baseline. Copy link preserves the workload, budget, open-weights preference and ordered comparison IDs in the URL fragment. Recipients see the latest available snapshot. The site does not require an account or a server-side database.

Context windows, input types and selected features come from exact model matches in the [OpenRouter catalog](https://openrouter.ai/api/v1/models). Each record links to the provider listing and carries its check date. A missing listing is unknown. Route-specific limits can differ.

## Watchlist and price history

Select **Watch model** on a profile or add models from **Watchlist**. Choose any drop, 5%, 10%, 20% or off per model. The badge counts models where either the input or output rate dropped by at least the selected amount. **Mark seen** saves both current rates as the next baseline. A model without rates starts tracking at its first available quote.

Alerts appear when you load the site. There are no background messages or accounts. The watchlist stays in this browser's local storage and is excluded from shared links. If storage is blocked, the page warns that selections will expire on reload. The repository's `watchlist.json` is a separate editorial calendar.

Profiles and Watchlist show daily USD prices per million input and output tokens. Open the price table for exact rates, sources and source dates. Snapshot dates can be later than the underlying quote. Missing days remain gaps. The initial 187 observations use the final repository snapshot for each day from December 20 to 24, 2026. The builder retains up to 365 snapshots, including unranked models with price pairs.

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

Popularity ranks and moves compare the tracked models on OpenRouter's weekly list. Only equal weekly token totals tie. The Popularity tab lists other entries separately. The cost calculator includes every model with both token prices when the 80+ filter is off. Prices alone do not put a model in the rankings, score history or maker counts.

## How the scores work

- **Overall:** AA index 30%, LiveBench 30%, Vals Index 25%, Arena Text 15%.
- **Coding:** LiveBench Coding 35%, Terminal-Bench 4.1 35%, Arena WebDev 30%.
- **Reasoning:** LiveBench Reasoning 40%, ARC-AGI-2 20%, ARC-AGI-3 20%, HLE 20%.
- Models present on every active board keep their exact weighted average. When a model is missing a full-range board, its expected score on that board is estimated linearly from overlapping models so skipping a harder board cannot inflate a score (top-15-only Arena Text still redistributes weight when missing). The "Best model for…" picker and the value, speed and popularity tabs are defined at the top of `build.py`.

Click a model to inspect its scaled inputs, source dates, effective weights and point contributions. Coverage counts the configured weight of available measurements, with Overall counted as a composite input for bulk work. It is a measure of completeness. Estimates and cutoff substitutions are labeled separately. Missing or stale inputs with zero effective weight contribute no points.

In Overall, Coding and Reasoning, **Try different weights and ties** opens a local preview. Sliders reweight the published normalized inputs without refitting estimates. Measured-only mode drops estimates and cutoff substitutions. At least one positive-weight measurement must remain. The preview reports the measured share of the weights actually used. Optional tie bands group scores within a chosen distance of each group's highest score. These are user preferences, with no change to published ranks or history.

## Files

| File | What it is |
|---|---|
| `index.html` | The page (a Claude artifact dashboard) |
| `raw.json` | Scores, prices, models, dated specifications and news |
| `collect.py`, `collectors/` | Preview or stage a refresh of supported public feeds |
| `watchlist.json` | Expected model releases for the "Coming soon" area |
| `history.json` | One snapshot per day; drives "What changed", moves and trends. Written by `build.py` |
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
node --test tests/decisions.test.cjs tests/tracking.test.cjs
python3 -I validate_data.py --check-generated
```

GitHub Actions runs these checks on pull requests and pushes to `main`. The last command rebuilds the datasets and site in a temporary directory, comparing history and all eight datasets with the checkout except for the build timestamp. Checks need no network access or package installs. Node is needed only for JavaScript tests. Preview the site with `python3 -m http.server 8000 --directory dist`.

Run `build.py` from the folder holding `raw.json`. It validates the inputs, writes `out/*.json` and `history.json`, and prints the top models per category, stale boards and any leader change. `build_web.py` packages a standalone site into `dist/` (which Vercel builds automatically via `vercel.json`) without modifying `index.html`'s Claude artifact format. Python 3 standard library only.

## Daily refresh

Run `python3 -I collect.py` to preview the public feeds. Use `--source livebench`, `--source vals`, `--source rankings` or `--source prices` to narrow the selection. Repeat the flag for multiple feeds. Add `--write` to replace `raw.json` after validation, then rebuild and test as above. A failed feed aborts the selected batch. An older board leaves its existing observations intact.

The **Collect leaderboard data** workflow runs at 12:37 UTC daily on the main repository and supports manual runs on `main`. It stages changes in a review PR, runs the offline checks before pushing, and uploads the collection log and `refresh.patch` for 14 days when data changes. A pending refresh PR is left untouched. Review its date before merging. A newer run's patch is available in Actions.

For automatic PR creation, enable [Allow GitHub Actions to create and approve pull requests](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository) if repository policy permits. The workflow never approves or merges. If PR creation is disabled, use the candidate branch linked in the run summary, or apply the downloaded patch with `git apply --check refresh.patch` followed by `git apply refresh.patch` on a clean branch at the run's base commit.

See [the refresh guide](REFRESH.md) for coverage, attribution and manual review steps.

`REFRESH.md` covers how to re-read each board, update `raw.json` and `watchlist.json`, run `build.py`, and publish the updated files to the Claude artifact or GitHub. A commit or merge to `main` triggers Vercel to rebuild `dist/`.

In `raw.json`, `read_on` dates the benchmark snapshot and rank comparisons. News and release countdowns use `edition_date`, falling back to `read_on` when the edition date is absent. This lets a news update advance the page without adding a day of unchanged scores to history.
