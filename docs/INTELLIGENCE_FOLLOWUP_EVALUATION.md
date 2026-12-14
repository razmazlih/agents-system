# Follow-up evaluation of Relay chat

**The preregistered blind result was 4/12 for both Relay revisions.** The final candidate gained one case and lost one. Raw Ollama passed 3/12; the final candidate retained those three passes and added one. Public development improved from 8/20 to 13/20 and the reused private regression set improved from 2/6 to 4/6. The matched run demonstrates better performance on the development set and no net gain over the previous Relay on the newly blinded cases.

The trusted evaluator registered 12 fresh bilingual cases at 23:07:35 UTC on 6 December 2026 (7 December in Jerusalem), while the checkout was clean at `1df575a9e64015ebd821b1495083cea3104a9f7d`. The preregistered file SHA-256 is `0bb86f056768a88bc88aaa63595968a727772a12fb7432c1e23cdcbd828368e6`. Its private prompts and answer keys stay outside the checkout and its cases were withheld from runtime authors. The primary outcome is the paired count of strict whole-answer successes, counting terminal failures and missing turns as incorrect. Newly hidden tasks, the 20 public development tasks and the six previously evaluated private tasks are three separate groups.

## Historical command

This study used a repeated-input protocol. Its recorded command applies only to the archived evaluator. For a new study, follow [single-use evaluation](validation/adaptive-evaluation.md) and preserve the original acceptance thresholds.

```sh
.venv/bin/python -m scripts.intelligence_eval \
  --baseline-ref 1df575a \
  --arms before after \
  --holdout /path/outside/checkout/new-cases.json \
  --regression-holdout /path/outside/checkout/previous-cases.json
```

The runner exports the old revision, snapshots the current runtime and submits each request through authenticated Auto/Medium chat with disposable application state. Model work uses the pinned local Ollama digest, serial execution, 4,096-token context and existing heat, power and memory admission limits. No benchmark file, score or answer key is sent with the prompt. Built-in scoring, token and call accounting and server-side visible TTFT follow the [original evaluation protocol](INTELLIGENCE_EVALUATION.md). The receipt also reports explicit node retries and planning fallbacks, plus tokens and wall time per strict success across all submitted tasks, including failures. A zero-success arm has no defined per-success ratio. An optional raw arm uses the same model's native chat API.

The predeclared rubric and historical scores remain available independently of the follow-up. Foreign network integrations are disabled. A test of open-web corroboration or executed generated software requires its own inputs and evidence.

## Interpretation

The public fixture influenced development. The previously evaluated private set checks regressions on familiar task families. The new cohort was written and scored by a separate Codex evaluator and kept from the runtime authors. These are short synthetic tasks with deterministic output contracts. Passing them does not demonstrate general coding ability, live source verification or production task completion. Outcomes include content accuracy, adherence to requested format and successful completion of every turn. A semantically correct answer with disallowed extra text is a strict failure.

The earlier evaluation compared raw Ollama, `902ca67` and the implementation now contained in `1df575a`. On the public cohort their historical scores were 7/20, 9/20 and 9/20. On the previous private cohort they scored 3/6, 1/6 and 2/6. This follow-up repeats the preceding Relay revision with unseeded production sampling and separately measures raw Ollama against the new hidden cases. Repeated generations on a single model may differ across runs. The development ablation used selected public failures and controlled prompt variants. Its scores use a different workload and generation settings. [Historical results](INTELLIGENCE_EVALUATION.md)

## Measured results · 7 December 2026

All runs used Qwen2.5 7B at model digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e` on the same Apple M3 Max with 64 GiB unified memory. The final tested runtime SHA-256 was `5370ef9bbdd3e6d2f2b7001a16b73dad57dda8c5e45428d63fe0a75b90298206`. The intermediate snapshot was `b571be03bf340803330f788d520f9a3dbdb5ad8cc2ba7ed868a2065860f65832`. Identical evaluator and trial fingerprints, cohort fingerprints, cold/warm subsamples, resource readings and local receipt hashes accompany the [sanitized evidence](validation/intelligence-followup-2026-12-07.json).

| Cohort | Arm | Strict passes | Run errors | Median TTFT | Median task time | P95 task time | Calls | Node retries | Input / output tokens | Tokens / pass | Wall s / pass |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| New blind | Raw model | 3/12 | 0 | 0.213 s | 0.334 s | 6.684 s | 13 | 0 | 1,075 / 247 | 440.7 | 4.87 |
| New blind | Previous Relay | 4/12 | 1 | 0.208 s | 0.665 s | 2.313 s | 14 | 0 | 2,692 / 138 | 707.5 | 3.11 |
| New blind | Intermediate | 3/12 | 1 | 0.281 s | 0.664 s | 2.597 s | 13 | 0 | 2,354 / 139 | 831.0 | 4.25 |
| New blind | Final Relay | 4/12 | 1 | 0.339 s | 0.767 s | 3.699 s | 13 | 0 | 2,363 / 156 | 629.8 | 3.94 |
| Public development | Previous Relay | 8/20 | 0 | 0.207 s | 0.605 s | 2.279 s | 23 | 0 | 4,452 / 200 | 581.5 | 2.28 |
| Public development | Intermediate | 14/20 | 0 | 1.672 s | 2.023 s | 4.086 s | 21 | 1 | 3,554 / 737 | 306.5 | 3.02 |
| Public development | Final Relay | 13/20 | 1 | 1.443 s | 1.915 s | 3.510 s | 20 | 1 | 3,304 / 721 | 309.6 | 3.12 |
| Previous private | Previous Relay | 2/6 | 1 | 0.259 s | 1.241 s | 2.977 s | 8 | 0 | 1,484 / 123 | 803.5 | 4.55 |
| Previous private | Intermediate | 5/6 | 1 | 2.652 s | 2.461 s | 3.788 s | 7 | 1 | 1,193 / 208 | 280.2 | 2.81 |
| Previous private | Final Relay | 4/6 | 1 | 2.417 s | 2.290 s | 4.358 s | 6 | 0 | 945 / 201 | 286.5 | 3.39 |


**What changed on the public set.** Three new passes corrected factual outputs for the Python loop, SQL null-counting and a choice constrained by duration. The other two restored the requested JSON field name and removed brackets around the reference ID. A Hebrew filename correction had returned the correct name in extra prose on the baseline. The intermediate arm passed that case, but the final replay ended with `verification_failed` and no final answer. It remained a strict miss and introduced a public execution failure. The final run retained every previous public strict pass.

**Timing and cost.** All matched cases started with the same model resident, AC power and a fair thermal reading. Cold-start performance was unmeasured in this follow-up. Answer-visible TTFT is a persisted Relay event or the first raw content fragment. A later failed run can still have previously emitted text. TTFT excludes cases that produced no visible content. Task-time medians include every case and cover all turns. The two median populations can therefore differ. On the new blind set Relay's accounted tokens per success fell from 707.5 to 629.8, while seconds per success increased from 3.11 to 3.94. The raw arm accounted for 440.7 tokens and 4.87 task seconds per success. Its long-tail response and the small three-success denominator affect the latter ratio.

**Execution evidence.** The final Relay arm used zero registered tools and zero planning fallback events on all 38 cases. It logged one explicit node retry on the public set, none on either private set. Each Relay revision encountered one pending public-source approval in each private cohort. These were recorded as failed cases. Node retry events measure explicit application-level retries; total model calls also include ordinary planning and generation.

**Supplemental local tool check.** The authenticated chat API queried a synthetic authorized shared note for the calibration label `ATLAS-314`. The preceding revision returned the label. The first final run returned an unrelated ID while passing the identifier-format check. A traced final rerun confirmed the label was present in the evidence supplied to the model and returned it correctly. Each attempt used four model calls and recorded two tool dispatch receipts. This shows that the local tool path runs and that a correctly formatted identifier alone cannot establish grounding. These three attempts are outside the scored comparison.

## Four-version public comparison

The two historical rows use the original completed receipts. The last two use the same follow-up observer and scoring run. The previous Relay revision historically scored 9/20 and scored 8/20 on its repeat run.

| Version | Strict passes | Median wall seconds | Tokens / pass | Wall seconds / pass |
| --- | ---: | ---: | ---: | ---: |
| Raw Ollama, historical | 7/20 | 0.294 | 353.1 | 5.39 |
| Relay `902ca67`, historical | 9/20 | 0.645 | 499.1 | 1.99 |
| Relay `1df575a`, repeated | 8/20 | 0.605 | 581.5 | 2.28 |
| Relay follow-up, frozen final | 13/20 | 1.915 | 309.6 | 3.12 |

## Public answers from the matched runs

Every answer below comes from the saved public receipt. “Pass” uses the preregistered evaluator, including the requested format.

| Case | Previous answer | Final answer | Previous / final strict |
| --- | --- | --- | --- |
| product | `391` | `391` | pass / pass |
| quotient-he | `17/4` | `17/4` | pass / pass |
| batch | `54` | `60` | miss / miss |
| time-he | `23:43` | `00:43` | miss / miss |
| records | `violet` | `violet` | pass / pass |
| superseded-he | `309` | `309` | pass / pass |
| unknown | `unknown` | `unknown` | pass / pass |
| ambiguous-he | `Q4` | `הנתון חסר` | miss / miss |
| dependency | `YZX` | `XYZ` | miss / miss |
| capacity | `09:30` | `10:30` | miss / miss |
| loop | `3` | `4` | miss / pass |
| sql | `3` | `2` | miss / pass |
| filter | `["AX","CP"]` | `["AX","CP"]` | pass / pass |
| json-he | `{"עיר":"חיפה","qty":3}` | `{"city":"חיפה","qty":3}` | miss / pass |
| constraint | `Beta` | `Gamma` | miss / pass |
| tradeoff-he | `4` | `2` | miss / miss |
| remember | `PINE-42` | `PINE-42` | pass / pass |
| correction-he | `שם הקובץ העדכני הוא גפן.` | verification_failed | miss / miss |
| evidence-id | `[S2]` | `S2` | miss / pass |
| conflict | `conflicting` | `conflicting` | pass / pass |

**Post-hoc indicators.** Two public cases lacked the evidence needed for a determinate answer. On the delivery question both arms correctly answered “unknown”. On the price question the old arm guessed Q4; the final arm said that data were missing, but omitted the required field, price. Unsupported determinate choices were 1/2 before and 0/2 after. This measures these two cases only. Across the other 18 answerable public cases, none of the 18 baseline answers or 17 available final answers asked for unnecessary clarification. The final empty answer on the remaining case was unassessable for that indicator and counted as an execution error.

The new private rubric records complete formatted answers and run failures. A failed strict score can reflect an incorrect fact, an incorrect form, or both. Private transcripts were discarded, so semantic versus formatting misses, unsupported answers and unnecessary clarification on private cases have no measured rate.
