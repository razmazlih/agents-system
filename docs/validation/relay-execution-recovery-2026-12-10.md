# Relay Next execution recovery

The feature branch starts at `d87dd02f0bd2ef24a8c3c228cad266ccd330abeb`. The integration and main refs matched GitHub at the start. PR #39 was a draft. The prior integration baseline at `b326b2abca25fdad6e58e74bcaa2aaf475112fbc` scored 15 of 20.

The `d87dd02` Mac run used installed Gemma 4 12B, context 8,192, seed 241029 and one task at a time. It scored 13 of 20 with zero false successes and zero blocked cases. It took 390.747 summed case-seconds, 111 model calls and 120,564 accounting tokens. The seven failed cases accounted for 273.312 seconds, 60 calls and 67,006 tokens, including the first turn of the two-turn repository case.

| Case | Earliest retained signal |
| --- | --- |
| `split-total` | Exact-text assertion failure. On a targeted replay the plan required `0.00` and later `100.00` before a button click, where the request only governed the result after the click. The broker observed the initial placeholder and the last computed value respectively. |
| `reading-time` | The implementation stage received an invalid tool call. The compact receipt does not identify the terminal source defect. |
| `queue-board` | Exact-text assertion failure. On replay the plan expected both names before clicking to append the second, and asserted a fabricated comma-separated aggregate. It later contained consecutive incompatible count assertions. |
| `temperature-card` | Exact-text assertion failure. The original receipt retained neither the expected nor observed value. |
| `packing-count` | The design validator rejected missing effect evidence. The recorded rejection could precede a later accepted design. |
| `shipping-rounding` | The broker denied an edit under `source_profile`. The receipt does not distinguish a non-changing patch from disallowed source. |
| `time-label` | Model output was invalid on the repository continuation turn after a successful acknowledgement. The retained first failure does not identify the precise repository substage. |

The frozen evaluator uses disposable per-case state and only records selected diagnostics. The targeted replay observed verification evidence at the engineering boundary without changing the grader, cohort or acceptance criteria. Those replays also failed both selected cases. The observations explain the failures in those replays.

The static planner can derive a compact change check from a previous exact result, and the shared repair loop reuses the best candidate's source and broker evidence after a tied or worse check score. The existing maximum checks, stagnation limit and checkpoint size remain in force. A focused replacement that fails proposal validation can use a complete-file proposal within the existing attempts. The browser returns a bounded reason for failed actions without changing the action predicates. The repository controller retains fixed edit-denial guidance with additional scoped observations and requests a closed Ollama review schema, followed by the existing validation and approval path.

## Development evidence

An intermediate seven-case run independently verified `reading-time` and `shipping-rounding`. Four builds still failed. `time-label` hit local resource admission before any model call while the Mac thermal state was fair. A targeted rerun after recovery passed both turns in 22.706 seconds with six model calls. These observations span development trees.

The intermediate diagnostics observed a successful conversion click whose output stayed empty, and a packing plan that copied illustrative selectors and tried to fill a numeric input with example prose. The final planner prompt omits concrete placeholder actions. A separate source reviewer checked the frozen contracts and found a duplicate checkpoint payload that could exceed the existing byte limit. The feature branch preserves the verified starting point in that condition, and coverage includes a forced oversized staged edit.

The affected OCI suite passed nine checks using the installed image. The Chrome delivery replay on the working tree passed the shifts and converter fixtures. The private journal browser fixture failed on both the baseline and working tree. The first native offline run exposed the same 11 failures and 13 errors when replayed on the baseline. The supported Linux integration gate and hosted CI remain open.

## Committed candidate

Runtime `60f0ca184e67be56bdcf37e3332888d72a22ad53` was tested from a clean checkout on the Apple Silicon Mac. The original 20-case run scored nine passes and five failures before six cases were denied resource admission. The full rerun waited for nominal thermal state, AC power and normal memory pressure before entering each case. It used the same grader, OCI image, Gemma pin, context, seed and per-turn limits.

| Measurement | Integration baseline | Committed runtime with between-case cooldown |
| --- | ---: | ---: |
| Verified | 13/20 | 15/20 |
| Failed / blocked / false successes | 7 / 0 / 0 | 5 / 0 / 0 |
| Model calls | 111 | 92 |
| Accounting tokens | 120,564 | 88,228 |
| Summed case-seconds | 390.747 | 506.605, including approximately 162.8 seconds of cooldown |

`reading-time`, `shipping-rounding` and `time-label` passed the cooled frozen run after failing on the baseline. `split-total`, `queue-board`, `temperature-card` and `packing-count` failed. The first two terminated in planning without broker checks. `temperature-card` reached an exact-text failure. `packing-count` passed the initial committed run and failed the cooled run after a design correction and broker checks.

The previously passing `allow-empty` continuation failed in the cooled run and the targeted retest of the initially blocked cases. Both observations stop at the repository action output boundary. An additional diagnostic replay on the same SHA passed after producing a scoped exact replacement, so the result still varies across attempts. `slots-order` failed in the initial warm run and passed both after cooldown and in the cooled cohort. Across the retest of the six initially blocked cases plus `slots-order` and `shipping-rounding`, seven of eight passed.

The separate Qwen 3.6 27B comparison used digest `sha256:fb512b7f3368cd3078cc3a0fcf6c31386f7db2c98e3d2b3a020f8a29b45974ec`. It failed `queue-board` during design and passed `shipping-rounding`, matching Gemma's two results in the cooled cohort. Both remained within the same caps. This small comparison does not establish a routing advantage.

The exact runtime revision passed 378 unit tests and nine OCI checks. The complete native offline pass attempted 1,316 tests and reported 11 failures, 13 errors and six skips. The 24 failures and errors match those reproduced on the integration baseline. Separate source review verified the checkpoint bound and preservation of checks and approvals. This review is distinct from an evaluator-held workload. The 18 of 20 merge gate, independent held-out evaluation and hosted checks on the feature revision remain open. PR #39 stays in draft.

## Reproduce

Use `scripts.accept_relay_next --case` for diagnosed cases and omit selectors for the frozen full cohort. Retain the receipt outside Git. The baseline pinned digest was `sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6`. Its preinstalled OCI image was `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`. Provide the real operator-state path to prevent concurrent workbench inference. The 18 of 20 gate also requires zero false successes and independent verification on the final candidate. [Protocol](relay-next-acceptance.md)
