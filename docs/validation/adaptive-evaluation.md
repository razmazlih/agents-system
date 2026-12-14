# Adaptive model evaluation

The `evaluation` field in `python -m scripts.regression plan` is advice for a separate evaluator. Planning never starts inference, authorizes downloads, changes budgets, approves a candidate or closes a release gate. Fix deterministic failures and resolve blockers first.

| Level | Useful next evidence |
| --- | --- |
| `software` | Use the affected software lanes. Changes to tests, grading or CI also need independent review. |
| `review` | Resolve an uncertain model boundary before spending tokens. |
| `smoke` | Verify the affected transport with an authorized, installed, pinned local model and the existing smoke protocol. |
| `integration` | Run the affected routing, resource and budget controls, then an authorized diagnostic with real local calls. Preserve the route, usage and weight identities. A pinned chat trial alone cannot establish automatic model switching. |
| `capability` | Use a new protected Relay Next round, private grading and the existing acceptance thresholds. |

A transport change can reach the entire engine through imports. Start with the affected transport. Escalate on route, attribution, behavior or cost discrepancies. A shared runtime adapter reaching model execution requires integration evidence. Any claim of improved generalization requires independent fresh evaluation regardless of the recommendation. Fixed smoke, mock and replay controls retain their original narrow scopes.

## Custody and history

Private evaluators own their checkout, input packages, rubrics, answer keys, receipts and original SQLite ledger outside developer and candidate control. Keep independent backups. The existing Relay Next custody checks still require independently approved digests, separate principals and a clean pinned evaluator. Only use reviewed code for internal diagnostics. Their subprocesses run under the same user and provide no security boundary against malicious code. Never expose a protected ledger, oracle or model endpoint to a PR workflow.

Under the **diagnostic** account, initialize the persistent ledger exactly once. A missing existing file requires recovery from a verified backup. The initializer refuses replacement.

```sh
umask 077
.venv/bin/python - <<'PY'
from scripts.fresh_evaluation import DEFAULT_LEDGER
from scripts.relay_next_rounds import initialize_ledger
DEFAULT_LEDGER.parent.mkdir(mode=0o700, exist_ok=True)
initialize_ledger(DEFAULT_LEDGER)
PY
```

Keep the directory owner-only and the regular file mode 0600. Import authorized earlier synthetic turns with `register_history(DEFAULT_LEDGER, prompts)` in the trusted evaluator process. A single ledger serializes concurrent reservations. Separate machines, accounts and protected series require coordinated exposure review. Never collect private user conversations. Histories and turn signatures cannot establish semantic novelty. The evaluator must review paraphrases, translations, underlying scenarios, prior development use, frozen assignments and stopping rules.

Protected `scripts.accept_relay_next` retains its original ledger. New live rounds reserve all case IDs and individual turns in the original claim transaction. Before another new round, index each older package missing its complete turn index. Supply its archived owner-only file, original round ID and independently approved full-series history hash. A missing archive, incomplete index or changed pin blocks the new claim.

```python
from scripts.fresh_evaluation import backfill_protected_round
backfill_protected_round(ledger_path, package_path, round_id=round_id, history_sha256=history_sha256)
```

This validates the original bytes and case commitments, preserves the history pin and makes no calls. Explicit `paired` and `replay` modes keep the pre-existing pins and claim checks. Their repeated inputs count only within that historical protocol and never as a new exposure or improvement claim. They cannot rewrite the sealed first outcome.

## Running a fresh diagnostic

Use a clean checkout and an already approved loopback Ollama model. Set `private` to an owner-only absolute directory outside Git. Freeze an external JSON array with 1–100 synthetic tasks, each containing an opaque unique `id` (up to 83 characters), `family`, 1–3 nonblank `prompts` (up to 4,000 characters each) and one [grade](../INTELLIGENCE_EVALUATION.md#what-this-measures). Use only safe ASCII identifiers and synthetic notes. Record the plan pin independently using `fresh_evaluation.commitment(intelligence_eval.load_cases(path))`. Capture the installed weight digest separately before running.

```sh
.venv/bin/python -m scripts.intelligence_eval --arms after --model "$model" \
  --holdout "$private/chat.json" --output "$private/chat-results.json"
```

Reserve distinct reviewed tasks for each arm. The ledger rejects public fixtures, reused turns and cosmetic variants before dispatch. A worker receives one task's prompts and eligible setup, with no grade or sibling tasks. Per-task receipts record call counts and observed model identities. Correct text without reliable local attribution remains unverified. Failures, partial results and interrupted reservations stay in the denominator. Keep unknown usage unknown. Do not resample or replace an outcome. Use `record(ledger, task_id)` to inspect the original outcome, and `mark_development(ledger, task_id, used_for_change=True)` to permanently flag later use for a fix.

Review the exact `after` receipt without another model call. Supply independent 64-character lowercase hexadecimal plan and weight pins.

```sh
.venv/bin/python -m scripts.regression.evaluation --receipt "$private/chat-results.json" \
  --model "$model" --plan-sha256 "$plan_sha" --weights-sha256 "$weights_sha"
```

The reviewer checks the clean commit, runtime content, Python environment, grader, policy, runner, complete planned set and every row against the original ledger in one snapshot. A result used for a fix, older than 24 hours, incomplete, altered or unverified cannot substitute for another diagnostic. Recomputed cost per strict success includes failed tasks and retries. Missing totals and zero-success ratios stay undefined. Exit 0 requires all diagnostic tasks verified, 1 reports observed failures and 2 rejects incompatible evidence. None confers release authority. Review cannot certify current server readiness, changed weights or another environment.

## Scope and evidence

Source `codex/design-contract-recovery` at `c4f01c72e3c7e6d27279d47be45090fbe0903ee6` supplied the reservations, evaluator, diagnostic worker and denial controls in `48b6172` and `038ac0f`, public-input distinction in `c8a2e8f` and indexed-history requirement in `4548517`. The later attribution work in `579cddc` and `0ed5656` informed the explicit transport requirement. Missing or injected transport receives no model credit. The execution engine, application logic, protected scoring criteria and fixed release protocols remain separate.

The [historical internal sample](https://github.com/razmazlih/agents-system/blob/c4f01c72e3c7e6d27279d47be45090fbe0903ee6/docs/validation/adaptive-diagnostic-2026-12-14.md) recorded 36 local dispatches, 38,793 tokens and 254.066 request seconds across six trials, including failures and an interruption. Three verified outcomes cost 12,931 tokens and 84.689 seconds each. These are historical measurements on another revision. The adaptive regression implementation made no model calls. Its deterministic checks use temporary ledgers, synthetic evidence and scripted transports.

```sh
.venv/bin/python -m unittest tests.test_regression_evaluation tests.test_intelligence_eval \
  tests.test_relay_next_acceptance tests.test_relay_next_state
```
