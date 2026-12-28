# AI model leaderboard

Rankings opens by default. Use Model finder to choose a model for your workload and budget, Compare to inspect up to four models, and Watchlist to follow prices. Updates contains news, changes and expected releases.

The dashboard is a self-contained Claude artifact fragment (`index.html`). It reads the eight JSON files in `out/`. The Vercel build wraps the same fragment in a static page.

## Finder and comparison

Choose a job and enter monthly input and output in millions of tokens. Recommendations require a verified quote and Moderate or High job evidence. The finder chooses the highest eligible job score within budget, then shows the highest eligible result and the best strictly cheaper alternative when distinct. Tied scores favor lower cost, higher coverage and then a stable model ID. A missing price is never treated as free. If no model fits, the minimum cost is shown.

Monthly estimates use the listed input and output rates and round to cents. Job scores retain the published benchmark weights, including any low-price component. Changing volume changes the cost estimate and budget eligibility.

Compare the shortlist or add individual models. Savings use the first model as the baseline. Copy link preserves the workload, budget, open-weights preference and ordered comparison IDs in the URL fragment. Recipients see the latest available snapshot. The site does not require an account or a server-side database.

Context windows, input types and selected features come from exact model matches in the [OpenRouter catalog](https://openrouter.ai/api/v1/models). Each record links to the provider listing and carries its check date. A missing listing is unknown. Route-specific limits can differ.

## Watchlist and price history

Select **Watch model** on a profile or add models from **Watchlist**. Choose any drop, 5%, 10%, 20% or off per model. Alerts compare verified quotes from the same provider, source URL, route and pricing terms. If those change or the old quote lacks these details, Watchlist explains the change and starts tracking from the next verified quote. It keeps your threshold and suppresses the alert for that reset. On December 28, 2026, OpenRouter quotes switched from BenchLM to the OpenRouter catalog. **Mark seen** saves both current rates as the next baseline. A model without rates starts tracking at its first available quote.

Alerts appear when you load the site. There are no background messages or accounts. The watchlist stays in this browser's local storage and is excluded from shared links. If storage is blocked, the page warns that selections will expire on reload. The repository's `watchlist.json` is a separate editorial calendar.

Profiles and Watchlist show daily USD prices per million input and output tokens. Open the price table for exact rates, sources and source dates. Snapshot dates can be later than the underlying quote. The chart leaves gaps between missing days and between quotes with different or unknown terms. The initial 187 observations use the final repository snapshot for each day from December 20 to 24, 2026. The builder retains up to 365 snapshots, including unranked models with price pairs.

## Task benchmarks and operational performance

In Rankings, open **Benchmarks** to compare measured results and test costs. Filters apply to the model list. The first three tests feed job recommendations. The two historical references have their own dates, cohorts and evaluation methods and never enter the weighted rankings.

| Test | How to read it |
|---|---|
| [ProgramBench](https://www.vals.ai/benchmarks/programbench) | Share of programs passing all hidden tests. Estimated cost per solve divides mean spend per test by the fraction resolved. Missing cost or zero solves leaves that estimate blank. |
| [Vibe Code Bench v1.1.1](https://www.vals.ai/benchmarks/vibe-code-v1-1-1) | Web app results with the OpenHands agent. |
| [Excel Modeling v1.1](https://www.vals.ai/benchmarks/emb-v1-1) | Financial spreadsheet work. The Data analysis job uses this narrower signal in place of the [Vals Index](https://www.vals.ai/benchmarks/vals_index), which already includes it. |
| [SWE-rebench](https://swe-rebench.com/) | Final 100-issue window, three trials per model. Pass@3 counts problems solved at least once. The reference excludes agents and an ambiguous DeepSeek version. |
| [SWT-Bench Verified](https://swtbench.com/) | Tests that reproduce a bug and pass after the fix. The reference is limited to two exact, single-model Claude Code submissions from November 3, 2026. |

Open a model profile for its dated OpenRouter provider routes. Compare shows the range of reported 24-hour uptime across routes, excluding missing observations. Uptime measures the service, not the correctness of model answers. The profile also shows 30-minute median time to first token and throughput when returned. [OpenRouter documents the endpoint fields and authentication limits](https://github.com/OpenRouterTeam/python-sdk/blob/main/docs/components/publicendpoint.mdx). Operational measurements stay separate from model scores.

For your own experiments, [Leaderboard Lab](eval_lab/README.md) grades three original tasks offline. It reports repeatability across trials, time and spend per success when measured. Run results stay local.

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
- Models present on every active board keep their weighted average. Full-range boards with missing results use a linear estimate fitted to overlapping models. Estimates can move a score up or down. Missing Arena Text weight is redistributed. For WebDev, the cutoff applies to models missing from the top 15 unless a later release is documented.

Overall, Coding and Reasoning start on **Supported**. This view requires at least two benchmark publishers and direct measurements covering at least 60% of default weight. Other ranked entries appear under **Provisional**. **All** restores the full leaderboard. Rank numbers and historical moves always refer to the full list. All three views may include estimates or measurements with legacy records. **Needs** identifies publishers whose individual removal would leave that model unranked. A warning counts visible models that lose eligibility in every publisher removal test.

Open **Rankings → Sources & audit** to see what happens when an entire publisher is removed or a known result is hidden. Read the [methodology, limitations and reproduction guide](TRUST.md) for how to check a snapshot or submit a correction.

Click a model to inspect its scaled inputs, source dates, effective weights and point contributions. Coverage counts the configured weight of available measurements, with Overall counted as a composite input for bulk work. It is a measure of completeness. Estimates and cutoff substitutions are labeled separately. Missing or stale inputs with zero effective weight contribute no points.

In Overall, Coding and Reasoning, **Try different weights and ties** opens a local preview. Sliders reweight the published normalized inputs without refitting estimates. Measured-only mode drops estimates and cutoff substitutions. At least one positive-weight measurement must remain. The preview reports the measured share of the weights actually used. Optional tie bands group scores within a chosen distance of each group's highest score. These are user preferences, with no change to published ranks or history.

### Job eligibility and evidence

The updated mixes reduce the share assigned to LiveBench. These are design choices for the job finder. The seven main ranking formulas are unchanged.

| Job | LiveBench | Other inputs |
|---|---|---|
| Test automation and QA | Coding 20%, browser 15%, agentic 10% | Terminal-Bench 25%, ProgramBench 15%, low price 15% |
| Coding agents | Agentic 15%, coding 15% | Terminal-Bench 35%, ProgramBench 20%, WebDev 15% |
| Data analysis | Data 40%, reasoning 10% | Excel Modeling 50% |
| Web and UI | Design 25%, coding 15% | Vibe Code 35%, WebDev 25% |

ProgramBench is a proxy for implementing specified behavior under tests. For direct evidence of test writing, see SWT-Bench Verified or run the lab. Spreadsheet performance is only one part of data analysis.

A job requires an observed skill result or eligible Overall score and 60% of the weight still available across all models. A missing measurement for just one model cannot lower this threshold. When an entire feed expires, the surviving results can still qualify, while reported coverage continues to use the full mix. Estimates and cutoff substitutions never qualify as measurements. QA and bulk work also require a verified positive blended token price. These jobs weight three input tokens per output token and score cost on a log scale. The finder uses your own volumes to estimate monthly cost.

The evidence rating describes measured coverage, source diversity and age. It cannot predict rank stability. **High** requires at least two benchmark publishers, 80% measured weight and no contributing measurement older than 30 days at the score snapshot. **Moderate** requires two publishers and 60% measured weight. Other scores are **Limited**. Multiple Vals boards count as one publisher, as do the suites within LiveBench. A price contributes to coverage and age only. Bulk inherits the underlying evidence for its Overall component. Different publishers can share benchmark tasks.

## Files

| File | What it is |
|---|---|
| `index.html` | The page (a Claude artifact dashboard) |
| `raw.json` | Scores, prices, models, dated specifications and news |
| `collect.py`, `collectors/` | Preview or stage a refresh of supported public feeds |
| `benchmark_sources.py` | Approved model identifiers and test configurations shared by the collectors and validator |
| `provenance.py`, `stability.py` | Check measurements and token rates, then rerun scores with omitted data |
| `release_audit.py`, `release.json` | Check snapshot hashes, method versions, review notes and corrections |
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
python3 -I release_audit.py
python3 -I build.py
python3 -I build_web.py
python3 -m unittest discover -s tests
node --test tests/*.test.cjs
python3 -I validate_data.py --check-generated
```

GitHub Actions runs these checks on pull requests and pushes to `main`. The last command rebuilds the datasets and site in a temporary directory, comparing history and all eight datasets with the checkout except for the build timestamp. Checks need no network access or package installs. Node is needed only for JavaScript tests. Preview the site with `python3 -m http.server 8000 --directory dist`.

Run `build.py` from the folder holding `raw.json`. It validates the inputs, writes `out/*.json` and `history.json`, and prints the top models per category, stale boards and any leader change. `build_web.py` packages a standalone site into `dist/` (which Vercel builds automatically via `vercel.json`) without modifying `index.html`'s Claude artifact format. Python 3 standard library only.

## Daily refresh

Run `python3 -I collect.py` to preview public feeds, or repeat `--source` to select feeds. For example, `--source vals --source tbench` checks both the Vals Index and Terminal-Bench. Add `--write` to replace `raw.json` after validation. Follow the [release checks](TRUST.md#prepare-a-refresh) to update the snapshot manifest before rebuilding. Local runs default to strict mode. The scheduled job uses `--keep-going` to discard an entire failed feed while keeping other valid updates. If every feed fails, the run fails without replacing the file.

The **Collect leaderboard data** workflow is scheduled for 12:37 UTC daily and supports manual runs on `main`. It runs offline checks before pushing, then proposes changes for review. Proposals with skipped feeds or failed provider routes open as drafts. It retains the collection log, audit results and `refresh.patch` for 14 days when data changes. A pending refresh PR is left untouched. Review its date before merging. A newer run's patch is available in Actions.

For automatic PR creation, enable [Allow GitHub Actions to create and approve pull requests](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository) if repository policy permits. The workflow never approves or merges. If PR creation is disabled, use the candidate branch linked in the run summary, or apply the downloaded patch with `git apply --check refresh.patch` followed by `git apply refresh.patch` on a clean branch at the run's base commit.

See [the refresh guide](REFRESH.md) for coverage, attribution and manual review steps.

`REFRESH.md` covers how to re-read each board, update `raw.json` and `watchlist.json`, run `build.py`, and publish the updated files to the Claude artifact or GitHub. A commit or merge to `main` triggers Vercel to rebuild `dist/`.

In `raw.json`, `read_on` dates the benchmark snapshot and rank comparisons. News and release countdowns use `edition_date`, falling back to `read_on` when the edition date is absent. This lets a news update advance the page without adding a day of unchanged scores to history.
