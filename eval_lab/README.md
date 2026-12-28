# Leaderboard Lab v1

An original three-task diagnostic. Each trial asks a model to diagnose a booking regression and write boundary tests, repair a shipping rule table, and reconcile a payment export with duplicate revisions and time zones. The coding task uses declarative JSON. The grader treats answers as data and never runs submitted code.

From the repository root, generate three independent rounds and print the prompts.

```sh
python -I eval_lab/run.py template 3 > run.json
python -I eval_lab/run.py prompts qa
python -I eval_lab/run.py prompts coding
python -I eval_lab/run.py prompts data
```

1. Set `model` to the exact model ID and `settings` to a description of the date, provider, reasoning setting, sampling parameters, tool access and timeout. Keep conditions consistent across models.
2. Send each prompt separately in a fresh session for every round. Only show the prompt. Keep the source, test fixtures and previous responses out of the session. The held-out checks are public in the grader.
3. Record the returned JSON object in `answer`. Use `null` for malformed responses, refusals and timeouts. Retain every attempt. Enter measured end-to-end `seconds` and total `cost_usd` for the attempt including retries, or leave them null if unknown.

```sh
python -I eval_lab/run.py grade run.json
python -I -m unittest discover -s tests -p test_eval_lab.py
```

The grader validates test coverage, checks every combination of shipping flags and relevant threshold boundaries, and verifies both net totals and the event count. Each task earns one point only when all checks pass.

- `pass_rate` is the fraction of correct attempts. `by_task` counts successful attempts per task.
- `repeat_passed` counts tasks passed in **every** round out of `repeat_tasks`. Both are null with one round. Compare equal round counts.
- `mean_seconds` averages all attempts. `cost_per_success_usd` divides spend across all attempts by successful attempts. A missing measurement makes the corresponding summary null. Cost per success is also null with zero successes.

The runner makes no network calls. The sample answers in [the tests](../tests/test_eval_lab.py) are synthetic grader fixtures. These three tasks have narrow coverage and public answers. Keep results separate from published rankings.
