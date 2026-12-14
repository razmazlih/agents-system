# Fresh Relay evaluations

Use a different task for every real-model capability trial, including diagnostics, model comparisons and later sessions. Keep the original graders, fixtures, simulated transports and saved evidence for deterministic regression checks. A fixed or identical-input protocol that reports `fresh_prompt_required` has no live result. A new diagnostic cannot close that historical gate.

Run evaluator commands from a full checkout with its prepared Python environment. In the examples, set `private` to an existing, owner-only directory at an absolute path outside all candidate checkouts. Use `umask 077` and new output paths. Keep the evaluator files and ledger out of deployed app containers.

## Custody and history

The evaluator owns a persistent SQLite file outside both Git and the candidate. All internal diagnostic runners use `~/.relay-evaluator/fresh.sqlite3`. Provision it **once** under the evaluator account on first installation.

```sh
.venv/bin/python - <<'PY'
from scripts.fresh_evaluation import DEFAULT_LEDGER
from scripts.relay_next_rounds import initialize_ledger

DEFAULT_LEDGER.parent.mkdir(mode=0o700, exist_ok=True)
initialize_ledger(DEFAULT_LEDGER)
PY
```

Keep the directory owner-only and the file mode 0600. Retain the original file across sessions and worktrees. If a previously provisioned ledger disappears, restore its verified backup before further evaluation. Never start a new series to avoid a conflict. The runners open the existing ledger in read/write mode and fail if it is missing, linked or publicly accessible. Initialization refuses to overwrite any existing file.

The protected Relay Next series retains its own original ledger, pinned history, approved evaluator, private packages and separate runtime identity. Its live `new` claim records fresh tasks and original round commitments in **one transaction**. Live replay and the same-input paired arm conflict with freshness. Recorded evidence, package validation and judgment review remain available. Keep the original protected ledger and answer keys with the trusted evaluator. Developer diagnostics cannot use that series.

### Upgrading a protected series

Older protected rounds recorded whole conversations. A repeated follow-up could therefore be missed when the opening changed. New live claims now stop until the evaluator has indexed every prior round at the individual turn level. Rounds registered with per-turn reservations already meet this requirement.

For each older round, the trusted evaluator can call the following API offline. Supply the original series ledger, the exact archived package in an evaluator-owned file with mode 0600 in a private directory outside the checkout, and the independently approved `history_sha256` for the full series before the next claim.

```python
from scripts.fresh_evaluation import backfill_protected_round

backfill_protected_round(
    ledger_path, archived_package_path,
    round_id=original_round_id, history_sha256=approved_history_sha256,
)
```

The operation verifies the history pin and the package bytes, round ID and case fingerprints against the original ledger. It stores only fingerprints and index metadata. It is safe to repeat and creates no model calls, attempts or grades. The original history commitment stays unchanged. If the archive is missing or cannot be verified, keep live evaluation blocked while recovering the original files. Evidence-only review remains available.

### Coordinating evaluator histories

A transaction serializes writers to **one file**. Different accounts, machines and protected series have separate histories. Before freezing a plan, the trusted evaluator must check authorized prior exposures across those boundaries and coordinate any concurrent series. For internal historical synthetic inputs, call `register_history(DEFAULT_LEDGER, prompts)` in the evaluator process. This idempotently adds fingerprints of individual turns. Record gaps when earlier inputs are unavailable. Never collect private conversations to complete the history.

## Before dispatch

* Freeze the code, model policy and configuration, all assignments, substantive behaviors, grading criteria, sample size and stop rules. Use distinct tasks at matched difficulty for separate arms. Keep plans and oracles private. A developer-visible run is internal evidence.
* Check the entire task, including every follow-up. The registry checks public fixtures, exact digests and normalized forms of wording, numbers, quoted labels, selectors and names. These checks may flag close alternatives and miss paraphrases. Review structure and meaning separately. Substantive novelty requires changed requirements, domain, logic or combination of capabilities. Different wording of the same objective can establish semantic equivalence only.
* Use a clean isolated conversation and state for each task. Seed only designated synthetic context for continuity checks. Keep criteria, sibling tasks, scripts, ledger, answer keys and previous outcomes outside Relay's inputs, memory, tools and retrieval paths. A local diagnostic worker does not provide the separate OS identity used for protected acceptance.
* Preserve failed, partial, blocked and interrupted tasks in the planned denominator. Internal model calls, retries and same-run recovery count against the same task. A crash consumes the entire reservation, including any rows still marked `reserved` or `exposed`. Report unfinished rows as incomplete. Never silently resample.

## Running a fresh diagnostic

For chat and routing, use a reviewed JSON array of 1–100 tasks. Each task has a unique opaque `id` (up to 83 characters), a short `family`, a `prompts` array of 1–3 nonblank strings of up to 4,000 characters each, and one `grade`. Use ASCII letters, digits, dots, underscores and hyphens for IDs and families, starting with a letter or digit. The [chat guide](INTELLIGENCE_EVALUATION.md) describes grades, synthetic memory notes and how to choose one arm.

Both commands require loopback Ollama with locally installed chat weights. For routing, use exactly one prompt, omit `notes` and assign one `strength` per task from `instant`, `weak`, `medium`, `deep` or `strong`. Routing uses adaptive local model selection and compares `exact` answers case-sensitively after trimming. Select `--mode auto` to exercise Auto or `--mode direct` for Direct. Assign different tasks to each command, arm, mode and depth.

```sh
.venv/bin/python -m scripts.intelligence_eval --arms after --holdout "$private/chat.json" --output "$private/chat-results.json"
.venv/bin/python -m scripts.measure_model_routing --mode auto --fresh-plan "$private/routing.json" > "$private/routing-results.jsonl"
```

Check task verdicts, provenance and the complete planned denominator even when the command exits successfully. A correct string alone cannot establish local inference. A submitted task with missing call accounting stays unverified with unknown attempts. Reserve zero for a known pre-dispatch block or a measured zero. The older fixed `scripts.intelligence_latency` sweep, public benchmark and bilingual live comparisons remain blocked. See [host sampling and simulated regressions](../BENCHMARK_GUIDE.md).

For research use `scripts.accept_research_questions` with the [external question format](../BENCHMARK_GUIDE.md#compare-public-source-questions-through-chat). Its MOCK and REPLAY options describe web sources. Real inference still consumes fresh prompts. Set `MODEL_PROVIDER=mock` for a reusable simulated check. LIVE requires separately authorized public questions and reads. Research results remain unverified pending independent evidence review.

For other evaluator-owned tasks use [fresh_evaluation.py](../scripts/fresh_evaluation.py) and [fresh_engineering.py](../scripts/fresh_engineering.py). Call `reserve_batch` with a task list, revision, evaluation kind, plan SHA-256 and truthful developer exposure. Bind the complete private plan with `commitment`. Use a stable behavior fingerprint in `scenario_sha256` for generalization. Register the same scenario across equivalent formulations. Bind the actual request sequence with `SubmissionGuard` or call `ticket.expose(prompts=...)` immediately before passing one frozen task to its worker. Seal its original outcome with `ticket.finish`, measured call count, observed models, fixed failure code and sanitized receipt digest. Use `unverified` and a null count for missing evidence. Counts include retries. Preflight blockers have zero dispatches.

Inspect a task with `record(ledger, task_id)`. Diagnostic IDs combine the first 16 plan hash characters, a dot and the input ID. Protected IDs combine the round and case IDs. Record subsequent disclosure with `mark_development(ledger, task_id, used_for_change=False)` and set the flag to true when the result informs a code change. These flags are permanent and preserve the original verdict. Keep private evidence outside Git. Opaque identifiers, model names and fixed codes must contain no private text or credentials.

Managed application design and correction calls record their transport on the
terminal event. An injected HTTP response remains simulated. A returned model
name and inventory digest alone cannot confirm a local response when the
transport field is absent. Do not backfill older receipts.

## Readiness and local recall

`python -m scripts.check_server` and `./scripts/start status` check readiness without submitting a task. The former `--inference` probe would write a published task to a running operator server. It now reports `fresh_prompt_required`. For the isolated native diagnostic use a clean, committed Apple Silicon checkout with running Ollama, an installed model and the [existing evaluator ledger](#custody-and-history).

```sh
RELAY_VERIFY_PLAN="$private/recall.json" ./scripts/start verify
```

Use an absolute path to an owner-only regular file outside the checkout without links. Supply a one-element JSON array with exactly `id`, `family`, `prompts` and `grade`. Write two genuinely new prompts. The first introduces a synthetic reference and requests that reference alone. The second asks for it without providing it. Put the exact reference under `grade.exact` (1–120 printable characters without surrounding whitespace). Both replies must match it after trimming and have one attributable local call each. Relay receives only the prompts in a disposable Direct conversation. The evaluator retains the grade and seals this internal diagnostic under the printed task ID. A pass says nothing about the installed server, browser rendering, Auto selection or concurrent capacity.
