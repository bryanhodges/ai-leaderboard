# Verifying a leaderboard release

A snapshot identifies one version of the inputs and scoring method. **Rankings → Sources & audit** shows the snapshot ID, methodology version and corrections. The same fields are in the `Release` metadata of `out/sources.json`. Git keeps the versioned inputs for every committed refresh, including multiple editions on the same day. The daily charts keep one point per day and roll off older days.

## What the evidence supports

Read the [score formulas and weights](README.md#how-the-scores-work) first. For each model, the profile separates measured results, estimates, cutoff substitutions and missing inputs. Open **Measurement sources and price checks** for links, model versions, configurations and collection times. The automatic collector uses the UTC start of the collection run. A board date indicates the publisher's edition. Legacy inputs lack a retrieval record.

- **Supported** requires at least two publishers and 60% of the default weight measured directly. Other ranked results are **Provisional**. Both ARC tests count as one publisher. The same rule groups LiveBench suites, Arena boards and Vals tests. Publishers may reuse tasks, model settings or evaluation methods. This threshold describes breadth of evidence. It cannot certify an answer or guarantee independence.
- **Rank range** includes the original rank and all eligible ranks after removing one publisher at a time. Each run drops that publisher's boards for every model and fits the scores again. Retained counts the runs in which the model could still rank. A narrow range with low retention can hide dependence on a single publisher. The **Needs** label lists each publisher whose individual removal leaves the model unranked. If an entire category disappears, the audit says so.
- **Hidden results** measure sensitivity to missing inputs. Hide one measured result, refit, and compare that model's new score and rank with the original. The report counts every attempt, separating models that lose eligibility from comparisons where the model stays ranked and the missing input is estimated. Any remaining trials are shown as lacking an estimate. Only comparable trials enter the shift statistics. Skip Arena's truncated lists and board maxima to avoid changing the normalization reference. Mean and median report absolute changes in composite points. These trials cannot measure errors for models never tested or predict future performance.
- **Verified price** means both rates match dated records for the specified route, currency basis and model with no detected date conflict. Prices expire after 45 days at the snapshot date. Discount tiers, context length, caching and routing can change actual charges. The site shows list rates. It does not test invoices.
- **News** labels identify the publisher. A maker's announcement can still be wrong. Release dates need an explicit window from the maker before a countdown appears. Source checks cannot determine whether the text substantiates the claim. Editors must read and check it.

To report a correction, [open an issue](https://github.com/bryanhodges/ai-leaderboard/issues/new) with the snapshot ID, affected model and metric, current value, proposed correction and the dated primary source. Include the relevant route or test configuration so a reviewer can repeat the check.

## Reproduce a result

Find the first commit that added an ID, then open a separate worktree at that commit. Substitute the complete ID from the page for `SNAPSHOT_ID` and the first matching commit for `COMMIT_SHA`.

```sh
git log --reverse --format='%H %cs %s' -S 'SNAPSHOT_ID' -- release.json
git worktree add --detach ../leaderboard-replay COMMIT_SHA
cd ../leaderboard-replay
python3 -I release_audit.py
python3 -I validate_data.py --check-generated
```

The first command in the replay directory verifies the snapshot offline. The second rebuilds the site and compares the eight published datasets and history, ignoring only the build timestamp. Earlier releases without a manifest can be inspected at their Git commits. They have no retrospective receipt or snapshot ID.

`release.json` records SHA-256 hashes of the raw measurements, watchlist, retained history and four Python modules that build scores, measure stability, map benchmark identities and check observations. Hashes use UTF-8 text with LF line endings. The snapshot ID is the SHA-256 of compact, sorted-key Python JSON with ASCII escapes for the full manifest excluding `snapshot_id`. This includes the methodology version, correction log and review notes. Git fixes the exact edition by commit SHA. Keep the commit reachable and use protected branches to preserve the archive. Hashes detect discrepancies against a trusted commit. They cannot prove the upstream publisher's claims.

## Prepare a refresh

Start from a clean branch at the published commit. Collect or edit the inputs as described in [the refresh guide](REFRESH.md), then run the following commands before committing.

```sh
python3 -I release_audit.py --base HEAD --write
python3 -I build.py
python3 -I release_audit.py --base HEAD
python3 -I validate_data.py --check-generated
python3 -I -m unittest discover -s tests
node --test tests/*.test.cjs
```

Use `--base origin/main` after fetching if the branch already contains candidate commits. The audit builds in a temporary directory. Only a successful `--write` replaces `release.json`. Include that file, the changed inputs, `history.json` and `out/*.json` in the same commit.

- **Methodology** — Increase `methodology_version` when changing `build.py`, `stability.py`, `benchmark_sources.py` or `provenance.py`. Use three integers such as `1.1.0`. Reserve major changes for breaks in score comparability. Explain formula changes in the PR. Routine data refreshes keep the version.
- **Evidence** — A new or changed score, token rate, task cost or set of provider measurements requires a matching entry in `raw.json` under `observations[metric][model_id]`. For an existing observation, use a later UTC observation time. Changing a price vendor also requires new evidence. Legacy values may stay unchanged without inventing observation times. Newly recorded observations must pass the source and value checks in `provenance.py`.
- **Corrections** — Append an entry to `corrections` with `date` (YYYY-MM-DD), `subject`, `detail` and an HTTPS `source_url`. Name the affected model and date, the prior value and the correction. Keep the existing log intact. Historical changes require both a new entry and an explicit review. The current day's row is recalculated from the inputs. Prior editions remain available by commit.

## Resolve an audit finding

Fix ingestion errors at the source. If the change is real, inspect the linked publisher and the full diff, then append a record to `exceptions`. Use the exact ID printed by the command, a reason covering every item in that group and an HTTPS evidence link. For example, an entry documenting a changed source could look like this.

```json
{
 "id": "4abcd3fd6df125e28255",
 "reason": "Replaced the BenchLM mirror with OpenRouter’s own model catalog for direct route matching.",
 "source_url": "https://openrouter.ai/api/v1/models"
}
```

Rerun the checks. IDs are scoped to the prior snapshot and the listed differences. Adding another change in that group requires a fresh review. Remove any unused **unpublished** review notes. Published notes are append-only. Review notes cannot bypass validation, missing observations, a backwards snapshot date, a stale manifest or a required methodology bump.

| Check | Changes that require review |
| --- | --- |
| Rankings and jobs | Changes at first place, a loss of rank eligibility or a move of at least five places |
| Identity | Changes to a recorded source ID, upstream model identifier or evaluation configuration require a new observation and review. Mismatches with the approved benchmark mappings fail validation |
| Measurements | At least 10 points on percentage scales or AA Index, 100 Elo points, 25% on token rates or 50% on other numeric inputs. Any movement from zero counts on relative scales |
| Availability | A missing model, specification, source, measurement or observation. A changed model name, maker or existing route. A board that stops counting, a source changing its URL or metrics, or an earlier board date |
| Pricing | A quote newly marked stale or conflicting |
| History | An edited or missing older rank, daily price or board date within retention |

Pull requests compare with the base SHA and pushes to `main` compare with the previous tip. The scheduled job audits the working tree against its original checkout before proposing a PR. If the audit blocks the update, download `audit.txt`, `collection.txt` and the input-only `refresh.patch` from the run. Inspect the patch on a branch at the run's commit and follow the same checks. The bot never writes review exceptions. The deployment check verifies hashes and rebuilt outputs without Git. Require the CI job in branch protection for enforcement before merging.
