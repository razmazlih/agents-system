# Post-draft verification and recovery · 2026-12-14

## Incident and attribution

Fetched main was `250f6626362ccd1d2beeb374e502fd20036cfd74`.
The clean working branch matched `origin/codex/ground-draft-reads` at
`f44a19f3294224fbe936c707ed1049a4a83dbd6b`, four commits ahead.
The active app image did not embed its Git SHA. All 386 compared runtime files
matched that branch and 15 differed from main. The broker revision was not established.
The feature branch starts at this runtime match. No live database, service, model
preference, approval or permission was modified.

The supplied request and submission IDs matched the saved request and HTTP logs.
The POST was accepted at 06:10:44 UTC. The status read at 06:11:13 returned 200.
Read-only event and checkpoint inspection showed the following execution path.

1. Auto selected a fresh engineering build with Medium depth. Scoped inspection
   succeeded. Design chose incremental construction. The implementation checkpoint
   already contained the HTML, script and stylesheet after three successful writes.
2. The design step inside implementation planned browser assertions for that draft.
   The full action grammar did not fit the local 4,096-token envelope. The rejected
   request was never dispatched. The retry used generic JSON.
3. The first verifier output used 573 input and 13 output tokens. The saved
   diagnostic was `proposal_schema / extra_forbidden`. A reconstruction using a
   temporary export of the starting revision, synthetic controls and real local
   Gemma matched that draft's SHA-256 and counts.
4. The retry changed to scenarios, lost the rejection feedback and used a general
   design prompt. Its 535 input and 636 output tokens were not truncated. The
   stored failure was `invalid_design`. The reconstruction reached the same
   rejection class in the scenario map validator with a different digest and
   872 output tokens. Raw historical outputs were unavailable. The exact bad
   selector, type or field on the historical retry cannot be recovered.
5. The implementation node failed before `engineering.verify`. The final
   `correct` stage described an attempted recovery. The 53 events account for five
   measured local calls, 2,692 input and 2,224 output tokens, 27.949 seconds.
   Nothing in this trace indicates a transport error, missing development environment,
   exhausted run tokens or a failing browser execution.

## What the checks caught

The compact grammar alone reached the broker on a new run of the original request.
That run still failed. The model guessed row punctuation, the site overflowed at
390 pixels and an attempted repair consumed more context. A short collection
request now assigns field selection to the local model and uses the existing
compiler interface for rendering and evidence. Paths, controls, data fixtures and
expected changes remain code-owned. The source method is recorded. This path
measures model-assisted compilation separately from unconstrained source generation.

Experiments found primitive field types for status and currency, unrelated required
fields, and an over-specific scheduling prompt that produced the same form for
different subjects. The retained prompt asks for fields for one record. Known
primitive labels are normalized before layout validation. The isolated watering
case exposed a unit suffix such as `(ml)` rejected twice. Short alphabetic units
are converted to plain text and rechecked for duplicates. Model-selected fields
can still be unnecessary. The task form included a required budget field and the
expense form included a status.

An earlier rectangle calculator passed with its result hidden. Both live clicks
and exact assertions accepted the hidden DOM value in the regression fixture.
A second draft wrote text into a readonly input where it could not be seen.
The driver now requires a rendered result and protects hidden text from mismatch
diagnostics. New staged pages can use output elements for empty, unnamed
readonly fields with an ID before the script is written. Explicit input requirements and
populated or configured controls remain intact.

A third draft passed the calculation but measured 402 pixels at width 390.
The action path modified working JavaScript and ran out of context. Replaying the
actual failed candidate through adaptive verification with a fresh real broker
and no model showed 402/1280 before repair and 390/1280 after. Only CSS changed.
The layout helper and candidate loop retained the original checks. A separate
fresh model run passed on the first candidate. These are different observations.

## Local Auto/Medium verification

All model runs used temporary operator credentials, conversations and SQLite
state, the normal HTTP submission and status endpoints, a Unix broker and an
enforcing networkless OCI execution image (`f1f03a905f7c`). External integrations
were denied. The isolated loopback Ollama service used the installed Gemma 3 4B
blobs, one available model, no pin, one worker, 4,096 context, a 36,000-token
run budget and a 480-second run limit. Its manifest digest started `01e634c54b8d`.
The desktop service advertised `68ceab7e468a` for the same tag. Exact historical
weight identity is unconfirmed. A preliminary task probe stopped during host
pressure. Final serial runs used normal pressure and nominal thermals on AC.
No other resident model was stopped. The isolated Ollama service was shut down.

These are the observed runs for each affected path. Times include chat execution
and broker verification. Token totals include classification when used. Provider
cost was zero. A development failure or a repeated request is not included in
these per-run totals. The first four results preceded the adaptive layout-only
change and never entered repair. The converter was built before the visibility
change and its original archive was checked again with the stricter driver.

| Request | Calls | Input + output | Seconds | Independent checks per delivery mode |
| --- | ---: | ---: | ---: | ---: |
| תבנה אתר לניהול משמרות | 1 | 164 + 95 | 4.07 | 42 + 44 |
| תבנה מערכת לניהול משימות | 2 | 530 + 159 | 4.62 | 44 |
| תבנה מערכת לניהול הוצאות | 2 | 530 + 120 | 4.62 | 44 |
| Build a website to track plant watering. | 1 | 161 + 107 | 4.05 | 38 |
| Build a website to calculate the area of a rectangle from its width and height. | 4 | 1,632 + 1,088 | 19.18 | 24 |
| Build a website that converts kilometers to meters. Use one numeric input, a Convert button and a visible numeric result without units. | 5 | 2,975 + 1,200 | 20.69 | 16 |
| Create a website to track bicycle repairs. | 1 | 161 + 128 | 5.06 | 44 |
| תבנה לי אתר קטן שמקבל מילה ומציג כמה אותיות יש בה בלחיצה על כפתור. הצג רק את המספר בתוצאה. | 7 | 3,363 + 1,786 | 25.22 | 16 |

The converter was a new task outside the form path. An inadequate first proposal
was rejected for `browser_effect_missing`. The next proposal passed and Relay
generated the three files. The original request's downloaded ZIP was 9,096 bytes,
SHA-256 `36ac0071a140c42091f54d7c69d011f5ddff566c7a265473c58160bba40e2cec`.
The [screenshot](../screenshots/record-form-example-he.png) contains only synthetic inputs.

For each result the evaluator downloaded the issued archive, verified its digest
and file fingerprint, fetched preview assets and compared the actual bytes.
Separate OCI Chromium checks served the extracted files and replayed the preview
headers on loopback with origin substitution. The 624 successful checks include
HTTP status and responsive width at 390 and 1280 in each mode. This is a policy
replay, with no claim of Safari, physical-device or hosted deployment coverage.

* Save an overnight interval, reload, edit the end from 06:00 to 07:00, verify
  eight then nine hours, remove and reload. Reject equal times. Save two other
  shifts and check both rows and their combined 13 hours after reload.
* Move a task from open to done. Check persistence, search and removal.
* Sum 12.34 and 7.67, filter to the first item, remove it, refresh and verify
  the remaining 7.67 belongs to the other record.
* Save a plant and frequency, advance its watering date and retain its notes.
* Check area for 8 by 9, 2.5 by 3 and an invalid negative width. Convert
  3.142, zero and 19.75 kilometers to 3,142, zero and 19,750 meters.
* Create a repair, reload, edit the issue in place, verify the count remains
  one, remove and reload. Count letters for בלון, מטרייה and Map on a single
  page and require exactly 4, 6 and 3 in that order.

The eight successful deliveries used 23 calls, 14,199 tokens and 87.51 seconds
in aggregate. These are path-specific runs during development. They do not
measure first-pass reliability or a full matrix on a single Git revision.
The final offline suite and archived contract checks cover later shared changes.

Two ordinary Hebrew explanations completed without engineering delivery. The
HTML/CSS answer used 565 tokens in 4.54 seconds. It distinguished structure from
presentation but invented Hebrew acronym expansions. The save-before-close
answer used 1,037 tokens in 6.05 seconds and overgeneralized editor autosave
and backup behavior. These demonstrate routing only. General factual answer
quality is outside this engineering fix.

## Generalization and recovery boundaries

The final two requests and acceptance actions were set aside before testing
(criteria SHA-256 `7bca1b3f2bdb4619b3caf806c311e36f555d5d85dbd851ed262168f1b3ced465`).
The bicycle case passed first try. The model chose a customer, bike model,
issue, cost and date. The bounded collection route recognizes short briefs
in two languages. The subject does not select a preset list of fields.
The compiler shares the form and persistence code. It cannot determine whether
every plausible label is necessary or sufficient.

The Hebrew text task became a regression case. Its first 45.97-second run
spent 10,726 tokens. A click was expected to change an initial zero to zero.
Additional assertions treated input values as rendered result text. Another
attempt expected two different counts for the same word. The component
responsible for verification could exhaust the correction budget editing a
working calculation. A separate draft actually restricted input to ASCII.
Across nine development runs of this case, including the successful run, the
model used 61,465 tokens over 257.91 seconds of chat execution. These were
separate investigations of failed runs. The runtime attempt limits are unchanged.

* **Planning** rejects invalid layouts, changes proposal format or continues
  with a draft when the broker allows it. A failed post-draft verifier keeps
  the earlier writes. Its error identifies the verification plan separately.
* **Verification planning** binds simple submissions to observed controls
  when the source inventory is complete. Source and runtime values cannot
  supply the expected answers. The staged manifest had disabled independent
  checks that already existed in the compact plan path. A regression fixture
  with a script that echoes feet and a verifier predicting 25 and 35 now
  requires 24 and 36 inches for 2 and 3 feet. Numeric-only measurements of
  plain letters, words or characters can use the same fixture mechanism.
  Equal results get an additional contrasting submission while retaining both
  original checks. Explicit user examples are left intact. Ambiguous intent
  and unsupported computations can still produce bad model assertions.
* **Implementation** uses the browser failure evidence. A separate replay of
  the failed live draft preserved its four original actions and added two
  contrasting actions before freezing the plan. The initial input handler
  duplicated the click handler. Removing just the duplicate restored the
  transitions. At width 390 the successive document widths were 402, 402,
  400 and 390. The 1280 view stayed at 1280. The last CSS repair used the
  rejected alternative's measured overflow and the actual margin declaration
  in its existing media query. All six actions stayed fixed across the four
  isolated Chromium checks. No inference or publication occurred in the replay.
* **Environment** failures retain their existing stop conditions. A simulated
  missing Chromium runtime, unavailable retained replay and contradictory
  successful receipt led to zero model repair calls and zero deliveries.

The final text app used JavaScript string length. It passed the specified
ordinary Hebrew and Latin words. Combining marks, emoji and punctuation
were outside this word-only test. Arbitrary Unicode grapheme segmentation
and broader text processing remain unproven.

## Regression gates

The pre-change 4,096-token transport test dispatched generic JSON and the
overlapping-selector chat failure reported only `invalid_design`. The corrected
paths preserve a closed schema where it fits, retain the checked sources,
sanitize feedback and decline delivery after an unresolved selector conflict.
Local browser failures are independent from transport simulations.

An intermediate suite passed 1,717 tests. After adding the second group of
regressions, one of 1,723 checks failed. Restricting field selection on a
partially observed revision prevented a previously valid verifier retry.
The restriction now requires a complete inventory. The original test for
the partial project and a new counterexample both passed. Chrome 159 also
checked that the shareable failure report carries the verification layer
and omits the private diagnostic sentinel.

The final Linux offline gate passed all 1,723 tests in 131.310 seconds
with disposable PostgreSQL 17, no network, four CPUs and 4 GiB of RAM.
The tested tree was the tracked feature snapshot. Only this evidence
summary was updated after that gate.

For each retained success we compared the original prompt digest, ZIP hash
and extracted source fingerprint to the run receipt. The updated validators
reproduced the same eight browser contracts. Regenerating the five compiled
apps from the recorded labels and types reproduced all delivered bytes.
This last comparison did not rerun inference or substitute for browser tests.

Two style fixtures initially stopped at the new visibility check before reaching
their existing computed-style assertions. For each opacity-zero page the test
now requires a failed text assertion, a skipped downstream style check and a
separate style-only failure for a hidden target with the correct CSS. The
incorrect color, alpha, duplicate selector, zero width and incorrect font size
controls remain in place. A separate hidden-descendant test checks two-part
text and prevents a mismatched hidden value from appearing in diagnostics.
Of 22 OCI tests, 20 passed in that run. The two revised style tests, the new
hidden-descendant case and the affected SQLite observation test all passed in
the serial follow-up. The Chrome chat flow used synthetic saved events, Mock
inference and an injected first-send failure.

## Reproduction and remaining gates

Use a clean project and a separate conversation per request. Select Local,
Auto and Medium. Verify that the broker offers scoped draft exploration. Preserve
the same actions when replaying a failed candidate. Check the preview and the
download independently with the inputs above. Inspect the run's model transport,
source method, proposal diagnostics, verification events and archive digest.
The controlled tests in [TESTING.md](../../TESTING.md) cover a valid first plan,
a rejected extra field followed by recovery, conflicting selectors with no
delivery, and unchanged source during a layout-only correction.

This focused evaluation does not resolve the [previous release gate](execution-stability-2026-12-13.md).
The next qualification step is a separate, independently graded evaluation of
unrestricted development and edits, including multiple eligible model routes.
