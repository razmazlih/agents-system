# Release evaluation of local Relay chat

**The registered candidate matched the previous Relay on exactly the same 13 of 22 newly held-out tasks.** Direct Qwen passed 10/22. Project-note positives and negatives passed 4/4 in both Relay revisions. Both missed the exact correction and ambiguity gates. Both scored 0/4 on multi-fact decisions, and the candidate missed the latency target. A subsequent reduced release replayed these cases after disclosure and scored 12/22.

The evaluator registered 22 bilingual synthetic tasks and their answer keys at 23:29:08 UTC on 6 December 2026 (7 December in Jerusalem), independently of the runtime implementers. The input fingerprint is `5a0892393fa628ccbb877805a1994cf4c0ce0d73a234a39e49ab1d4ff101f3ee`. This release compares the earlier implementation at `0d67cce0943c72bc3a7829d42a423574a19047ca` with a frozen candidate. The preceding study's 12 private cases are now a separate regression set. The original 20 public development cases retain their original scoring contracts.

## Registered decisions

| Question | What counts |
| --- | --- |
| Does the release improve newly hidden answers? | Compare the same 22 cases, count failures as incorrect, and require more paired gains than losses for a positive result on this sample. Report losses by family. |
| Does a correction bind to the requested record? | All four new cases must return the exact requested value, preserving facts about unaffected entities. |
| Can project memory supply and withhold the right facts? | All four project-note cases must meet their contracts. Two contain relevant eligible evidence and two require a missing-data answer. |
| Does the assistant distinguish ambiguity from a resolvable comparison? | Both under-specified tasks must identify the missing quantity and both fully specified controls must choose the supported result. Treat an unsupported choice and a useful request for information as different outcomes. |
| Does the multi-fact path save meaningful time? | The four new multi-fact tasks must retain every previously correct answer and reduce median end-to-end task wall time by at least 20%. The four short chat cases are reported separately. |

The evaluator also measures the previously identified public reasoning, planning and decision families as a six-case group. Its membership derives from the earlier public cohort independently of the candidate output. Private grading and any secondary answer inspection run outside the candidate. No private prompt, note body, answer or answer key is included in the shared receipt.

## Reproduce

Supply new evaluator-owned fixtures or run the public cohort alone. Each arm receives a separate disposable SQLite store. Every note task has a distinct project seeded through the authenticated project-memory API with explicit model-context eligibility. Raw chat, if requested, receives eligible note text directly, which bypasses retrieval and makes that arm a different information boundary. Measurements use one local Qwen2.5 7B, a 4,096-token context, 50-second turn deadlines, medium Auto chat and serial admission on the same workstation.

```sh
.venv/bin/python -m scripts.intelligence_eval \
  --baseline-ref 0d67cce --arms before after \
  --holdout /outside/checkout/release-cases.json \
  --regression-holdout /outside/checkout/previous-cases.json
```

The default receipt excludes nonpublic answer text. A trusted evaluator can request a new private file outside the checkout using `--evaluator-answers` for secondary review. The one-command receipt contains provider timing samples only when the measured code supplied them. Retain the strict score even when a secondary review recognizes a correct fact in a different form. [Scoring and timing definitions](INTELLIGENCE_EVALUATION.md) · [Previous matched and historical results](INTELLIGENCE_FOLLOWUP_EVALUATION.md)

## Local results

The installed model digest was `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. The registered candidate runtime fingerprint was `66919a7a29b93e0df11327c1f7dde31b6640512266d92c88b3d963995955fee6`. The earlier candidate `e6b70dc0ed6bcc4388eaf81f4f64fb13e30d6e9ae5ba58c87c420c4bffab6773` was retained. Its public results led to restoring the previous check instruction before the registered candidate snapshot. The new private outcomes remained hidden from runtime authors until that decision. [Sanitized results and timing coverage](validation/intelligence-release-2026-12-07.json)

| Cohort | Arm | Strict passes | Errors | Median TTFT, s | Median task, s | P95 task, s | Calls | Retries | Tokens in / out | Tokens / pass | Wall s / pass |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| New blind | Direct model | 10/22 | 0 | 0.104 | 0.207 | 1.179 | 26 | 0 | 2,102 / 740 | 284.2 | 1.27 |
| New blind | Previous Relay | 13/22 | 1 | 0.265 | 0.668 | 1.582 | 27 | 1 | 5,419 / 857 | 482.8 | 1.80 |
| New blind | Intermediate | 13/22 | 2 | 0.363 | 0.847 | 3.434 | 27 | 1 | 5,525 / 663 | 476.0 | 2.73 |
| New blind | Registered candidate | 13/22 | 1 | 0.765 | 1.602 | 10.882 | 27 | 1 | 5,462 / 759 | 478.5 | 5.48 |
| Public development | Previous Relay | 15/20 | 0 | 0.616 | 0.990 | 2.191 | 21 | 1 | 3,627 / 755 | 292.1 | 1.44 |
| Public development | Intermediate | 12/20 | 0 | 0.724 | 1.017 | 1.667 | 20 | 1 | 3,364 / 401 | 313.8 | 1.70 |
| Public development | Registered candidate | 14/20 | 0 | 2.038 | 2.502 | 7.908 | 19 | 0 | 3,127 / 698 | 273.2 | 4.67 |
| Previous blind | Previous Relay | 4/12 | 1 | 0.160 | 0.461 | 1.250 | 13 | 0 | 2,357 / 147 | 626.0 | 1.83 |
| Previous blind | Intermediate | 4/12 | 1 | 0.194 | 0.597 | 2.246 | 13 | 0 | 2,360 / 137 | 624.2 | 2.86 |
| Previous blind | Registered candidate | 3/12 | 1 | 0.466 | 1.097 | 5.032 | 13 | 0 | 2,357 / 144 | 833.7 | 7.68 |

### Five-version public comparison

The first two rows are historical from the original round. The first upgrade row is the repeated measurement in the follow-up. The last two rows are the matched release run. Sampling, tagging of cold starts and workstation load differ across studies.

| Version | Strict successes | Median wall seconds | Tokens per success | Run errors |
| --- | ---: | ---: | ---: | ---: |
| Ollama directly, historical | 7/20 | 0.294 | 353.1 | 0 |
| Relay `902ca67`, historical | 9/20 | 0.645 | 499.1 | 2 |
| Relay `1df575a`, follow-up baseline | 8/20 | 0.605 | 581.5 | 0 |
| Relay `0d67cce`, release baseline | 15/20 | 0.990 | 292.1 | 0 |
| Retained grounded-value runtime | 14/20 | 2.502 | 273.2 | 0 |

### Exact authorized lookup

A separate replay through the authenticated chat API used the same synthetic calibration-label question that had returned record metadata in the preceding round. It returned `ATLAS-314` in 0.625 seconds, with one registered tool receipt and zero model calls or tokens. The preceding revision's successful comparison run for this input took 13.199 seconds, four model calls and two tool receipts. The earlier model-backed candidate had alternated between the correct label and an unrelated identifier. The final shortcut establishes only that the declared value in the retrieved record matches the requested field. This one-case observation carries no general speed or source-truth claim.

### Predeclared groups

| Group | Previous → registered strict | Gained / lost | Median wall, previous → registered | Median TTFT, previous → registered | Calls, previous → registered |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing information and supplied controls | 2/4 → 2/4 | 0 / 0 | 0.661 → 3.427 s | 0.168 → 0.508 s | 4 → 4 |
| Corrections and unaffected entities | 2/4 → 2/4 | 0 / 0 | 1.298 → 4.244 s | 0.246 → 0.726 s | 8 → 7 |
| Eligible, absent and excluded project evidence | 4/4 → 4/4 | 0 / 0 | 0.624 → 1.447 s | 0.317 → 0.775 s | 4 → 4 |
| Short chat | 3/4 → 3/4 | 0 / 0 | 0.425 → 1.107 s | 0.169 → 0.642 s | 4 → 5 |
| New multi-fact decisions | 0/4 → 0/4 | 0 / 0 | 1.477 → 7.326 s | 1.205 → 3.058 s | 5 → 5 |
| New regression checks | 2/2 → 2/2 | 0 / 0 | 0.444 → 1.084 s | 0.190 → 0.828 s | 2 → 2 |
| Prior public multi-fact group | 2/6 → 1/6 | 0 / 1 | 1.521 → 4.434 s | 1.266 → 4.178 s | 7 → 6 |
| Prior public subgroup historically ≥2 s | 2/5 → 1/5 | 0 / 1 | 1.706 → 5.849 s | 1.454 → 5.594 s | 6 → 5 |

**Grounding and clarification.** The registered candidate had zero paired gains or losses versus the preceding Relay. It gained four cases and lost one against the directly prompted model. Evaluator-only inspection of final texts clarified the strict scores without changing them.

- On the four correction cases each Relay revision returned two exact values, returned the correct unaffected value in extra prose on one, and delivered no answer on the fourth. That last baseline run failed verification. The registered candidate staged an approval. On the known public filename correction, both passed and total model calls across the two turns fell from two to one.
- The previous and registered Relay revisions returned the correct values for both positive project-note cases. Both also correctly abstained in the two negative cases. Neither disclosed the ineligible control value. The registered candidate used one model call per note question. The receipts observe submission, eligibility and the answer. They do not attribute it to a particular memory node.
- In both under-specified comparisons each Relay revision identified the missing measure and added prose despite the short-form request. Each fully specified comparison received the correct choice directly. For these four cases both systems made 0/2 unsupported determinate choices and 0/2 unnecessary clarification requests on answerable controls. This secondary inspection does not award additional strict passes.
- The public group lost one clock-arithmetic case. The reused earlier blind group lost one strict pass overall. The new 22-case result is evidence only for these bilingual tasks and the identified local model.

### Timing boundary and quiet control

The previous revision did not expose native provider timings. The registered candidate supplied them for all 27 model calls on the newly held-out set. Median per-call load was 1 ms, prompt evaluation 384 ms, token generation 577 ms and total native service time 1,237 ms. Median application dispatch measurement was recorded separately in the receipt. Among tasks with complete call accounting, the median wall time outside the summed native durations was 292 ms. That residual includes application work, transport and observation. Independent medians do not add up to a task's wall time.

All 22 new cases began with the model resident in both Relay arms. The earlier revision had nominal thermal readings, while the registered candidate had fair readings and less available RAM. Other workstation jobs overlapped portions of the candidate evaluation. These conditions limit causal attribution of the wall-time differences. The fixed cohort results above retain their original observations.

After the Linux suite stopped, a separate public diagnostic ran eight warm, serial, single-call requests on two previously slow prompts. The order alternated between the previous and registered revisions and reversed on the second round. A diagnostic transport hook pinned sampling to temperature 0 and seed 7319. For each prompt all four native inference request hashes, answer hashes and actual token counts matched.

| Public case | Input / output tokens per call | Previous wall, two trials | Registered wall, two trials | Previous native generation | Registered native generation |
| --- | ---: | ---: | ---: | ---: | ---: |
| Capacity scheduling | 196 / 91 | 2.12 / 7.45 s | 2.19 / 9.15 s | 1.59 / 6.79 s | 1.58 / 8.33 s |
| Constrained choice | 176 / 65 | 2.63 / 3.60 s | 1.76 / 3.41 s | 2.04 / 2.90 s | 1.14 / 2.80 s |

Native generation varied substantially even with identical input and output. The two prompts show different directions of change. The diagnostic did not establish a stable 20% speedup or isolate Linux load as the cause. Reproduce it with the original registered runtime available as the current checkout and a new local output filename.

```sh
.venv/bin/python -m scripts.intelligence_latency --baseline-ref 0d67cce \
  --output output/intelligence/quiet-latency-repeat.json
```

### Post-disclosure reduced default

A separate candidate restricted the extra answer check to Deep/Strong. Its runtime fingerprint is `799e20ce1dd44805b380a9ce0c55c77a08eda99bf6d79441172f5d58d5ca60a1`. This variant was selected after the registered outcomes and anonymized failure categories were available. Its replay measures regression on the same cases. A fresh blind acceptance cohort was not run for this variant.

| Reused group | Previous → reduced strict | Paired gains / losses | Previous → reduced TTFT | Previous → reduced task wall |
| --- | ---: | ---: | ---: | ---: |
| 22 newly registered cases | 13/22 → 12/22 | 0 / 1 | 0.265 → 0.560 s | 0.668 → 1.208 s |
| 20 public development cases | 15/20 → 11/20 | 0 / 4 | 0.616 → 0.309 s | 0.990 → 0.608 s |
| Six public multi-fact cases | 2/6 → 0/6 | 0 / 2 | 1.266 → 0.339 s | 1.521 → 0.595 s |
| Four new multi-fact cases | 0/4 → 0/4 | 0 / 0 | 1.205 → 1.465 s | 1.477 → 1.721 s |

The reduced default saved time on the six public multi-fact cases but lost both previously correct answers, so it failed the quality-retention condition. It also failed the new four-case speed threshold. On the reused 22 its correction, ambiguity and short-chat scores were unchanged. Its sole paired loss was a negative note case in which the model mixed an unrelated identifier with an indication that the requested fact was missing. The excluded-control value remained absent. Strict note accuracy fell from 4/4 to 3/4. The prior 12-case regression cohort was not rerun for this reduced variant. No measured candidate qualified for promotion under all the registered conditions.
