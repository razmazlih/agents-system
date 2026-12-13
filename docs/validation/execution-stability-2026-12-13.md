# Execution stability review · 2026-12-13

## Reference and scope

The clean starting branch matched the remote at f85c380, three changes over main 250f662.
The earlier receipts cover [rejected proposals](proposal-recovery-2026-12-13.md),
[staged sources](staged-source-2026-12-13.md) and [unlisted draft reads](empty-draft-2026-12-13.md).
The last probe reached submission but had no verified delivery. The original rejected report
was unavailable. A new controlled CLI probe exposed an ambiguous verification format after
submission. These observations cannot identify the exact earlier model output.

## Resources and isolation

* On this 64 GiB Mac, 20 idle samples over 96 seconds reported 39,061–39,651 MiB
  available on AC with normal pressure, nominal thermals and stable swap use.
  Desktop Compose cannot read native Ollama headroom. Its missing host reservation
  deliberately selects 8,192 MiB and caps a requested 16,384-token context at 4,096.
  The cold admission ceiling was 6,963 MiB. Only gemma3:4b fit.
* The operator chose 30 GiB for isolated evaluation. That permits 26,112 MiB after
  policy reserves, 16,384 context tokens and one call. Both installed 27B profiles fit
  individually when cold. The 35B profile remained excluded. No profile or persistent
  server setting was changed. This is a machine-specific measurement.
* Before the guard, sequential calls could leave two 27B models and a classifier
  resident together. The monitor stopped the probe with constrained pressure and
  7,449 MiB available. Waiting for idle runners to expire restored headroom.
  Admission now accounts for other loaded models and rejects unknown running inventory.
  The process-local monitor remained independent, stopping on constrained or critical
  pressure, serious thermals, less than 8 GiB available or over 512 MiB new swap-outs.
* The existing tagged execution image lacked the locked React toolchain. The isolated
  broker used an untagged build of the repository Dockerfile (sha256:f1f03a905f7c)
  with the pinned Vite and TypeScript versions. No running service was replaced.
  Real requests used the authenticated operator chat API with project-local temporary
  storage, a fresh app per case, the Desktop policy, native Ollama through loopback,
  and enforced OCI execution. Only initial fixture import used administrator approval.

## Diagnostics

A controlled post-submission Python check failed with malformed plans on Gemma and
an object mismatch on Qwen. After binding the unambiguous entry and runtime, Qwen3.8
specified stdout 48 on its first attempt. In OCI the multiplication passed and an
addition producing 26 failed. Source and exploration were supplied in this control.
It is separate from autonomous acceptance.

The development budget was five initial cases, at most three pairs of targeted
reruns, and a single frozen five-case evaluation. The initial harness inherited
standalone defaults of 24,000 tokens, 180 seconds per run and 120 seconds per model call.
Subsequent trials used the measured server limits of 36,000, 480 and 180 respectively.
Initial results are diagnostic only. Elapsed seconds include the chat submission.
G denotes gemma3:4b, A denotes qwen3.6:27b and B denotes qwen3.8:27b.
Token counts are run accounting, including any uncertain reservations.

| Trial | Models in dispatch order | Seconds | Tokens | Observation |
|---|---|---:|---:|---|
| Initial 1 | Unknown | — | — | HTTP 503 before a usable run receipt |
| Initial 2 | G G G G G B B B | 180.25 | 24,000 | Two failed browser checks including missing selectors, then deadline. One uncertain call, 14,289 measured tokens |
| Initial 3 | B B G G B B | 75.57 | 9,140 | Invalid edit fields, revised React draft, resource block before next dispatch |
| Initial 4 | Unknown | — | — | HTTP 202, missing strategy in the harness output. Unscored |
| Initial 5 | None | 0.71 | 0 | Resident runners prevented admission |
| 1.1 | G in separate reproduction | 1.47 | — | HTTP 503, no saved run. Reproduction returned an invalid plan/source pair |
| 1.4 | G | 1.96 | 435 | Current project classified correctly but repository scope refused the imported page |
| 2.5 | G A A A A G | 98.63 | 9,326 | Three staged files. Conflicting verification plan then missing evidence across reload in a scenario retry |
| 2.2 | A A A A G | 120.19 | 11,089 | Browser contract rejected, then invalid scenario design. No candidate check |
| 3.1 | A ×11 | 55.71 | 9,891 | Two failed checks. The proposed input lines ran together and a protocol field was requested as an output file. Repeated source then local resource refusal |
| 3.4 | G A A A A A G A A A A | 67.02 | 14,638 | Scoped edit admitted. Repeated inspection after writing two files stalled before design |

Classifier-only probes on Gemma sometimes paired a planning intent with a source
target. Several prompt changes traded that error for other wrong targets or failed
the compact-context controls. The classifier prompt was restored. Explicit imperative
requests for a program with a runtime and behavior now use the existing early
source route. Advice, repository limits and prohibitions still take precedence.

## Changes evaluated

* Keep the desktop allowance fixed. Recheck inventory on admission and count idle
  residents once even while other calls are active. A 24,682 MiB runner plus a
  fresh 3,328 MiB workspace could no longer fit the 26,112 MiB ceiling. For a cold,
  unpinned runner Relay can request zero retention when keeping the full workspace
  would prevent reuse, during recovery or for transient classification. This can
  cost extra load time. Already warm and pinned models are left alone.
* Preserve the project's authority boundary. An approved, standalone static import
  can use scoped engineering after matching complete broker inventories. A repeated
  inspection can supply the complete changed source if it fits without replaying
  the same action. The model still has to submit and the broker still has to verify.
* Bind post-draft checks to unambiguous script entries and visible selectors.
  Validate fixture paths, line boundaries and requested stdout before freezing a CLI
  plan. Keep the same checks during context reduction. For software replanning,
  prefer another coding-capable profile when possible. Form persistence can
  replay an exact changed value from any current input, including a field filled
  before the final field. A superseded input cannot supply evidence.
* The earlier failures establish categories, routes and broker observations. They
  do not prove the exact rejected selector or value when those were discarded.

## Frozen independent cases

The five synthetic requests were fixed before development. Their input manifest
has SHA-256 bbd61c5b2c4b35928df70fc5d618eae5ed952d1eb8e2b250ccf7443c033d1af4.
The evaluator and raw inputs stay outside Git. A success requires an autonomous
verified delivery with matching archive and source digests and independent checks.

1. A Python text-file calculation. Exercise zero boundaries, an ending run,
   empty input, decimal input and distinct sequences in OCI.
2. Interactive workshop registration in Hebrew. Exercise creation, distinct
   participants, duplicates, full capacity, cancellation and remaining places.
3. A React, TypeScript and Vite weekly meal planner. Exercise daily totals,
   adding, filtering and removing meals across days.
4. Continue a supplied catalog, adding favorites and a filter while preserving
   search, data and existing styling.
5. A reading journal. Exercise progress calculation, invalid values, persistence,
   reopening and deletion on multiple records.

### Final results

The Python patch relative to f85c380 was frozen for these five tasks
(SHA-256 beb1b1dbe6ef3aa50f02229e8e13b99023b4478a96721b85457901145e313838
of the local Git diff, including tests). Only reports were edited during sampling.
The final harness observed the rejection category and Python call site without
recording rejected model text. All tasks began with an idle runner inventory.
Times below exclude independent grading.

| Case | Models | Calls | Seconds | Tokens | Evidence |
|---|---|---:|---:|---:|---|
| 1 | A | 5 | 33.47 | 2,708 | Passed. Rejected the first invalid verification design. Second design used real line breaks and stdout. First candidate passed. Source e5e62ae7fd43, archive 311d106d51a2. All five independent OCI checks passed |
| 2 | A ×7, B | 8 | 175.85 | 17,619 | Failed. First static candidate failed an exact text transition. Two reads then repeated actions stalled repair. No publication |
| 3 | A ×7, B, A, B | 10 | 189.69 | 18,869 | Failed. Compiled React. Missing selector in both viewports, invalid read range, repeated source reads. Repair stalled. No publication |
| 4 | A seen resident | — | ≥46 observed | — | Unverified. HTTP 202. No broker calls in the operator run. The observer hit its 500-event ceiling after a terminal response and before returning the record. The temporary store closed. No resubmission |
| 5 | G, A ×9, B, A ×2, B, A | 15 | 293.18 | 30,010 | Failed. Conflicting plan, scenario replan, then a composite text mismatch in both viewports. Repair stalled. No publication |

### Browser investigation, outside acceptance

Diagnostic replays used the original first rejected candidates. They were isolated
from external network access in Chrome 158 at 390 and 1280 CSS pixels. No working
copy of the generated app was edited. No rejected candidate earned delivery credit.

* **Workshop registration.** The broker expected an empty string on an empty-state
  label after creation. The app correctly hid the label but its DOM text remained.
  The independent grader initially missed the displayed remaining/total format.
  Separate direct interactions confirmed the capacity sequence 2 → 1 → 1 → 0 → 0
  → 1 → 0 across duplicate, overflow, cancellation and re-registration, plus a
  separate workshop. The sandbox blocked the duplicate warning dialog and logged
  an error. Keep that failure visible.
* **React.** Rebuilding in the locked environment reproduced the three compiled
  artifact digests. The plan used display text as a result selector and clicked a
  heading. Both viewports reproduced the missing target. With the actual controls,
  separate days, additions, vegetarian flag, filtering, deletion and daily totals
  worked without browser errors. Relay did not verify or publish this candidate.
* **Reading journal.** The plan expected the book title as the exact text of a
  composite container. The container included controls and progress. The individual
  title matched, including after reload. Progress, deletion and reopening worked.
  A real defect was also present. From page 20 of 80, negative and over-limit
  updates replaced the saved progress with 0% and 100% respectively.

The common issue is freezing an ungrounded browser assertion, then asking for
source repairs with those checks fixed. Observations establish a planning defect
and a stalled recovery pattern alongside application defects. They cannot tell
us why the models chose their locators. The next experiment should validate
action targets and distinguish visibility from exact leaf text **before**
freezing a plan. Preserve explicit user checks, the original independence of
expected results, scope controls and denial paths. No extra trials on this sample.

## Decision

**1 of 5 verified. Merge blocked.** Three explicit failures and one unverified
case prevent acceptance. There was no observed false delivery. A zero false-success
claim across all five is unsupported because the terminal state of case 4 is missing.
For case 5 only, the observer was given its existing optional accounting receipt
so a terminal state could survive an event-limit exception. No cap or check changed.

Across the final sample, the minimum sampled available memory was 16,819 MiB.
Pressure was normal, thermals nominal or fair, and swap-out counters did not
increase. The 30 GiB reservation was process-local. Retain the conservative fallback
on unknown machines. This result does not authorize increasing any persistent limit.
After the sample, Ollama reported no loaded runners and the Mac reported 40,920
MiB available, normal pressure and nominal thermals. The active app still had no
host override and requested 16,384 tokens. Its conservative effective cap remains.
The storage, source and model settings of the running instance were left untouched.

## Other validation and restart point

* Offline unit and integration lanes passed all 1,710 tests in 131.950 seconds
  with temporary PostgreSQL 17, an unprivileged user and networking disabled.
  The focused development suite passed 376 tests. The last added inspection
  control passed separately and in the full suite.
* Chrome 158 passed the chat flow with real HTTP and simulated model responses.
  Nineteen enforcing OCI preview tests passed. The scripted React OCI test first
  lacked a required socket variable, then passed on the local Unix socket.
  These are distinct from the real-model runs above. Safari was not tested.
* The tracked-input check and archived audit scorecard passed. The original
  eight green checks belong to f85c380 only. The candidate does not qualify
  for a PR or merge. No post-merge result exists.
* Authoring and independent checks were performed by Codex. Candidate code in
  the sample came from Relay with local models. Use the branch revision containing
  this report as the review point. Retain the original evaluator limits, save
  terminal metadata before fetching paginated events and collect a separate
  receipt on overflow in a future evaluation.
