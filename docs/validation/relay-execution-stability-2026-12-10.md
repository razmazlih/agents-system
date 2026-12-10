# Relay Next execution stability

The local feature branch started at `b4c93f59e10825af90720bfdb4cde0983e0d0e66`, which matched GitHub. The preceding tested runtime `60f0ca184e67be56bdcf37e3332888d72a22ad53` scored 15 of 20 with zero false successes and zero blocked cases. The original evaluator, cohort, model identity and isolation image are retained. [Prior evidence](relay-execution-recovery-2026-12-10.md)

## Observed failures

| Case | Evidence and change |
| --- | --- |
| `split-total` | A plan invented values before clicking, or could not demonstrate a change. A checked click now reads the current result in Chromium, operates once and requires a changed exact result. |
| `queue-board` | A real replay planned serialized list markup as visible text. The app rendered the correct item text and failed that check. A later plan expected the count on the list selector while also explicitly checking the stated count display. The designer now rejects unsupported tagged text and contradictory result targets before source generation. |
| `temperature-card` | In the captured old runtime, the listener and conversion ran successfully. The candidate assigned the exact expected value to a readonly input. The browser text stayed empty. Replacing the input with an output passed the unchanged old check at both widths in OCI. The new browser evidence reports that mismatch as a boolean and sends repair toward markup and its binding. A later run also staged a textual source-action envelope as HTML. The source adapter now recovers only the one selected file from that proposal. |
| `packing-count` | An intermediate candidate passed its internal checks and failed independent preview verification. Its unguarded startup storage read ran before click registration. The internal static server lacked the delivered preview's opaque-origin policy. Its browser now applies the shared content policy before delivery. A later plan inserted a redundant plain click before a checked click, contradicting its own expected value. Static planning rejects ungrounded duplicate clicks and retains explicit repeat requests. |
| `allow-empty` | Two prior failures stopped after invalid repository action output. The successful replay used a valid scoped replacement, and discarded failed response bodies prevent identifying the exact malformed bytes. The existing Ollama format retry now requests the closed action schema, followed by the same scope, tests and adoption checks. |

The static planner retains operator-authored sequences and explicitly requested asynchronous state progression. The broker verifies the same exact text rule for legacy assertions. A compound check also requires observable change from the actual prior value. Preview policy remains unchanged on delivery. Proposed tool envelopes are never executed by the source parser.

## Focused qualification

The first transition-only development run verified the split calculator and repository continuation. It reproduced a serialized-markup plan and recorded one false success when the internal static server accepted unguarded browser storage. The next run enabled the shared preview policy, which kept those artifacts from receiving a verified delivery. It identified an extra click in one tally plan and a source envelope in one rendering candidate.

The next five-case run verified four cases with zero false successes. A separate targeted run bound the unique explicitly stated numeric output in the remaining collection workflow. The actual ordered assertions checked the count at each transition and the list entries separately. The independent browser grader accepted that artifact. All five previously failing cases therefore have focused passes across these development runs. The repository continuation passed three focused Gemma runs. The final frozen cohort is a separate gate.

A deterministic Chromium regression reproduced the opaque-origin restriction in the pinned OCI image. A module that reads storage before registering its handler fails. The same module with guarded storage access runs and changes the expected text once. Deterministic regressions also cover inconsistent plans, explicit repeated clicks, named numeric results, fixed-step inputs, readonly value diagnostics, textual source envelopes and repository format correction.

## Final frozen cohort

The clean tested runtime was `de88367c6dd08cd2f093be1b126636ccb7f01418`. It used Gemma 4 12B at digest `sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6`, context 8,192, seed 241029 and the preinstalled OCI image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`. The original evaluator and cohort hashes matched the prior pinned run. The host waited for nominal thermal state, AC power and normal memory pressure between cases, as in the preceding complete run.

| Measurement | Prior candidate | Stabilized candidate |
| --- | ---: | ---: |
| Verified / failed / blocked | 15 / 5 / 0 | 18 / 2 / 0 |
| False successes | 0 | 0 |
| Accounting tokens | 88,228 | 82,712 |
| Model calls | 92 | 89 |
| Summed case-seconds | 506.605 | 441.497 |
| Measured waiting for cooling (seconds, approximate) | 162.8 | 114.5 |
| Case-seconds excluding reported cooling (approximate) | 343.8 | 327.0 |

The complete new run retained all 15 previously passing cases. It added `temperature-card`, `packing-count` and `allow-empty`. The split calculator and queue workflow passed focused runs but still exhausted design proposals in the frozen run. Both terminated before a candidate entered browser verification. Further work should capture the rejected plan drafts together with specific validation feedback under the normal entry point before changing another planning contract.

The exact tested commit passed 382 unit tests and ten enforcing OCI checks. The broad local offline run attempted 1,330 tests and reported 11 failures, 13 errors and six skips. The same 24 failures and errors were reproduced on the preceding Mac baseline. The focused and frozen build successes exercised real isolated Chromium and the original independent artifact assertions. Source review was separate from authorship and did not supply an independently held workload. The numerical 18-of-20 gate passed. Hosted CI on the feature candidate, final independent release review and an independent holdout remain open. PR #39 stays in draft.
