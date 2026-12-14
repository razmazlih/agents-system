# Local intelligence comparison

Run one internal diagnostic arm at a time from a prepared Relay checkout. Use a running Ollama at `127.0.0.1:11434` and an installed local chat model. First follow [fresh evaluation setup](validation/adaptive-evaluation.md#custody-and-history) and prepare a [new external JSON cohort](validation/adaptive-evaluation.md#running-a-fresh-diagnostic). Set `private` to the evaluator's absolute, owner-only directory outside the checkout. The default model is `qwen2.5:7b`. Select another installed model with `--model`.

```sh
.venv/bin/python -m scripts.intelligence_eval --arms after \
  --holdout "$private/chat.json" --output "$private/chat-results.json"
```

The command requires `--holdout`. Choose exactly one of `after` (default), `before` or `raw`. The last two need the baseline commit available locally, selected with `--baseline-ref` if necessary. For a comparison, freeze the assignments ahead of time and use disjoint cohorts matched for difficulty with separate receipts. Multiple arms in one invocation, public fixtures and `--regression-holdout` are blocked for live inference. The old identical-input comparison remains historical.

The evaluator reserves the full cohort before dispatch, uses a disposable worker per task and checkpoints each scored case. Without `--output`, receipts go to ignored `output/intelligence/`. Use `--evaluator-answers` with a distinct, new external filename to retain final answers privately for review. Check the planned count and completion flag after an interruption. Preserve incomplete rows and unused reservations in the denominator. Run grading, denial and transport tests offline with `.venv/bin/python -m unittest tests.test_intelligence_eval`.

## What this measures

| Arm | Entry point and settings |
| --- | --- |
| Raw | Native loopback Ollama streaming chat with the user messages and actual conversation history. No custom system prompt, 512-token response cap. For synthetic memory tasks the evaluator supplies eligible records directly. |
| Before | A Git archive of `902ca67f5ea4dc973df95e6f7cd3074372d3959c`. Authenticated Relay chat submission and SSE via the in-process ASGI API, Auto mode, Medium strength. |
| After | The same application entry points and settings on an isolated snapshot of the candidate runtime. The receipt records the Git revision and a content hash over the supported runtime source/configuration files. |

All arms use a 4,096-token context and 50-second turn deadline. Relay also has a 12,000-token aggregate turn budget and its normal stage-specific response caps. Each task starts a new conversation. Memory cases can supply up to six synthetic `notes`, each with `title`, `content` and a Boolean `eligible`. Relay stores these as project notes subject to eligibility. Report raw chat's direct access to eligible records when comparing retrieval.

Use one key per `grade` object. The evaluator checks all definitions before reservation. Use unique JSON keys and finite, losslessly represented numbers.

| Key | Required value and final-answer rule |
| --- | --- |
| `exact` | One nonblank string. Chat ignores case and surrounding answer whitespace. |
| `one_of` | A nonempty array of nonblank strings, with the same comparison as `exact`. |
| `number` | A number or numeric string. Equivalent decimals and fractions with nonzero denominators count. Booleans are invalid. |
| `calculation` | An object with numeric `value` and a reviewed `expression` regex without capture groups or an empty match. Accepts the result alone, a matching equation or a supported short conclusion. |
| `json` | A JSON value. Object key order is immaterial. Types and array order must match. |

All turns must complete. The grader checks the whole final answer, so additional prose can fail. A pass also requires attributable local calls on the selected model with reliable accounting. A correct answer from an application-only calculation cannot earn local-model credit. Review missing evidence as unverified. The main receipt omits answers. The worker receives that task's prompts and optional notes, with no rubric or sibling tasks. This developer-visible evaluation requires a trusted local environment. Independent acceptance needs separate evaluator custody.

**Time and usage.** For raw chat, TTFT measures elapsed time to first visible content in Ollama's stream. For Relay it measures submission to the server's first persisted `answer_delta`; if only the final result becomes visible, the receipt labels that separately. This excludes browser paint and network transit. Task wall time and token/call counts include every turn. For multi-turn tasks the displayed TTFT is for the scored final turn. Per-task residency comes from matching the selected name and digest against Ollama's running inventory before the first prompt. Cold means the model was absent then. It does not measure disk-cache state. Model calls and accounted input/output tokens are distinct from registered tool receipts. In-process application calculations can consume zero of both. A missing provider count is recorded as unknown.

**Boundaries.** The runner uses disposable SQLite, synthetic credentials, a denied public integration transport, one active task, one inference at a time and no external provider configuration. It makes no unload calls. Pending operator reviews and turn observation deadlines count as failures. The runner cancels the affected disposable run and preserves its usage. Sampled power, thermal state, pressure and available RAM gate each task, with up to one minute for transient pressure to clear. A cold load needs the on-disk model size plus 4 GiB reported available. A warm task needs 2 GiB. Relay's resource manager independently enforces its normal policy. System load, Ollama sampling and model residency can change between arms.

## Measured on 7 December 2026

These numbers use the earlier repeated-input protocol and its original scoring rules. The 20 public tasks covered arithmetic, reasoning, source grounding, missing information, dependency planning, code comprehension, JSON extraction, constrained decisions, conversation continuity and attribution. Two included a second turn. Code tasks asked about program behavior and grounding tasks supplied the records. They did not exercise program execution or browsing. Preserve the scores below as measured, including any credit for application calculations.

The single local model was `qwen2.5:7b`, digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`, on an Apple M3 Max with 64 GiB unified memory, Ollama 0.40.21, macOS 27.2.1 and Python 3.12.12. The final frozen candidate runtime digest was `976e60e3ecc6e91bd29b104fa3675b95cbac51520be402dd0cd34b8d79b4971e`. The evaluator authored the public and six private synthetic cases and kept the private cohort from the runtime implementers. The private cohort is a small internal screen. Both candidate revisions used it, with one trial per revision and case. Generation used the servers' normal sampling defaults. [Sanitized receipts and cohort fingerprints](validation/intelligence-2026-12-07.json)

| Cohort and arm | Strict passes | Run errors | Median visible TTFT | Median task time | P95 task time | Model calls | Input / output tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Public · raw Ollama | 7/20 | 0 | 0.049 s | 0.294 s | 8.675 s | 22 | 1,593 / 879 |
| Public · baseline Relay | 9/20 | 2 | 0.242 s | 0.645 s | 1.826 s | 23 | 4,292 / 200 |
| Public · intermediate Relay | 8/20 | 1 | 0.148 s | 0.462 s | 1.278 s | 22 | 4,256 / 198 |
| Public · final Relay | 9/20 | 0 | 0.234 s | 0.692 s | 2.102 s | 23 | 4,452 / 199 |
| Private · raw Ollama | 3/6 | 0 | 0.048 s | 0.458 s | 2.760 s | 7 | 485 / 118 |
| Private · baseline Relay | 1/6 | 1 | 0.171 s | 0.875 s | 2.689 s | 8 | 1,482 / 109 |
| Private · intermediate Relay | 2/6 | 1 | 0.289 s | 0.929 s | 1.569 s | 8 | 1,481 / 120 |
| Private · final Relay | 2/6 | 1 | 0.237 s | 1.126 s | 2.812 s | 8 | 1,484 / 121 |

| Cohort cost per strict success | Raw Ollama | Baseline Relay | Final Relay |
| --- | ---: | ---: | ---: |
| Public · accounted tokens | 353 | 499 | 517 |
| Public · task wall seconds | 5.39 | 1.99 | 2.18 |
| Private · accounted tokens | 201 | 1,591 | 803 |
| Private · task wall seconds | 1.66 | 8.01 | 4.27 |

These ratios divide total task wall time or accounted tokens across all submitted cases, including failures, by the count of strict successes. Raw public wall time includes a long-tail response. The private Relay denominator changes from just one successful case to two, making per-success estimates highly sensitive to a single answer.

**Observed changes.** Baseline Relay scored 10/26, the intermediate candidate scored 10/26 and the final candidate scored 11/26. The single gain over baseline was on the reused six-case private screen. All 20 public cases retained their baseline strict pass/fail classification on the final revision, although both baseline run errors became completed answers. The evidence is insufficient for a broad quality or speed improvement.

- The two arithmetic requests returned 391 and 17/4 in 5.8 ms and 5.1 ms with zero model calls and zero tokens. Baseline Relay answered both correctly with one inference per answer in 1.254 s and 0.582 s. Raw Ollama included both correct numeric conclusions in explanations that missed the strict rubric. The final arithmetic answers are attributable to application code.
- The baseline staged a public-source approval for a Hebrew correction. The final candidate answered with the corrected filename גפן in a sentence despite the request for the name alone. The baseline also rejected a missing-information question at its resource gate. The final candidate made one model call and guessed an order identifier even though the necessary prices were absent.
- The Python loop received the correct value 4 on the baseline and final revisions. The intermediate revision answered 3. A separate scripted capture of the OpenAI-compatible transport found the same single direct request body on the baseline and final trees (SHA-256 `891f0cb3a230320762a327d63f68149b48fab9471402f6a0dede49490baa8b6b`). That fixture result and the variation in native answers leave the cause of the intermediate miss unresolved. Every arm reported zero registered tool calls. The public program-comprehension and decision cases remain limited evidence of practical engineering and planning ability.

**Timing limits.** Baseline public data included one cold task. Its 19 warm tasks had median TTFT of 0.238 s and median wall time of 0.597 s. Three final public tasks started with the model absent. The arithmetic pair completed without loading it. The first actual cold final inference was a different word problem at 3.062 s TTFT and 3.395 s total. The final 17 warm tasks had median TTFT of 0.234 s and median wall time of 0.696 s. Each private cohort was fully warm. The cold subsets do not provide a matched task-level inference comparison. All dispatched Relay tasks had AC power and normal memory pressure at admission. Thermal readings, other workstation work and unseeded generation varied across runs. The Relay API does not expose provider-internal Ollama load duration. The measured raw arm predates capture of that optional field.

**Retained attempts.** An initial high-frequency status observer hit the disposable API rate limit after 12 baseline public cases. Its complete raw cohort scored 6/20 and 2/6, illustrating sampling variation. Its one cold raw case took 6.981 s total and 4.155 s to first content. The SSE observer then completed the raw comparison reported above. Its initial baseline run reached an outstanding approval after 17 public cases. The final observer records pending reviews as failures and cancels the disposable request. A memory guard stopped the next run between cohorts, so the private baseline ran separately after normal headroom returned. The intermediate candidate used runtime digest `a5c97b94afceaa6048e4166970edd73c498601d85d7dcafdb2441725fb696472`. Its public resource failure prompted a runtime change that could omit optional visual guidance when it exceeded context capacity; both cohorts were then rerun on the frozen final snapshot. The table uses every case from a completed cohort and includes each run error. The receipt lists the input filenames and hashes. This screen supports the arithmetic call saving and the measured answer/latency breakdown. Broader intelligence, browser paint latency, live source research and executable coding quality need separate evidence.
