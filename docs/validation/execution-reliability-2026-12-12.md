# Execution reliability experiment · 12–13 December 2026

**Draft PR #44. Release blocked.** The matched development results do not establish general improvement. A later three-task comparison exposed one false success on `781ed95` despite that revision passing all 20 public tasks and 96 separate Chrome checks. The corrected selector binding passed a targeted diagnostic. A fresh, independently held private comparison is outstanding. The [previous results](adaptive-execution-2026-12-12.md) remain attached to their original revisions.

## Design and attribution

Development used the checked-out PR branch at `a4addbf97ed36eae3b0ce7e3b0655a18e5b8f658` over main `544bfe0b6e096a355bb8dc9add0c627095202719`. The previous runtime was `139f157`. Codex authored code and development fixtures. Installed Gemma 4 12B produced the artifacts. The existing independent repository checks and browser grader ran against actual candidates. The frontend, grading rules, acceptance inventory, approval policy and limits were unchanged.

The [pilot runner](../../scripts/execution_pilot.py) uses the ordinary authenticated Auto messages API, disposable projects, loopback HTTP, Unix broker and enforcing container. A pinned model ran serially in eco mode with 8,192 context, 180 seconds, 24,000 tokens and 14 calls per turn, no external fallback. The case seed passed to the evaluator was 241029. Model sampling and host load still vary. Readiness, model identity, active work, memory pressure and thermal checks preceded dispatch. Case time includes independent grading. Startup outside the case timer is excluded.

- Model digest `sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6`
- Image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`
- Six [public development cases](../../scripts/fixtures/execution_pilot.py), each with the same prompt, fixture, checker and privileges across arms. A setup trial omitted the file layout expected by the browser grader. All three deliveries failed that check. A separate diagnostic stopped during event collection. Those setup failures are retained apart from the experiment. The six cases explicitly stated the browser layout before the matched runs began.
- The order of A, B and C rotated across all six permutations. C used a disposable copy of B. After the same capability, inspection and test-only checks it entered existing draft work immediately, omitted preliminary advice, and requested a repository action in place of a standalone plan. The experiment added no runtime mode. Its patch SHA-256 was `d1f2b3a6ee62942bccce79ee6601005f88dd39d2502c8849605afe8698c297cd`.

## What the measurements mean

The [sanitized observations](execution-pilot-2026-12-12.csv) use a common projection of broker traces. The window opens before the user's message and closes before the independent grader acts. The first work timestamp is measured from the execution turn. It excludes probes, checkout status, inventory listings and project inspection. Attempts include failed and denied operations. A's first effective call for batch website generation is often verification. A faster first call alone says little about delivery.

The evaluator's receipt counter covers four event types. It misses draft actions and can report zero during real execution. An observed submit can also be local. The [observer](../../scripts/execution_observations.py) counts dispatches once, keeps action, receipt and browser projections separate, and leaves incomplete event evidence unknown. The original pilot capture counted files.list as work. All arms in the CSV were reprojected from the stored operation traces with the same final function, including the A, B and C captures. Their original runner used the repository profile’s 180-second and 24,000-token defaults with the same explicit 14-call cap. The current runner sets all three explicitly. The event limit and all verdicts remain unchanged. Costs per verified case include the cost of misses. A missing denominator stays blank.

| Arm | First work | Median seconds to first work | Verified | Calls | Tokens | Seconds | Calls / verified | Tokens / verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A · main | 5/6 | 6.12 | 4/6 | 35 | 36,193 | 163.312 | 8.75 | 9,048 |
| B · prior PR | 4/6 | 3.50 | 0/6 | 32 | 29,189 | 146.205 | — | — |
| C · action first | 4/6 | 2.69 | 3/6 | 35 | 30,982 | 139.357 | 11.67 | 10,327 |
| F · first combined version | 6/6 | 2.38 | 4/6 | 38 | 34,737 | 142.681 | 9.50 | 8,684 |
| G · declared sources planned first | 6/6 | 1.54 | 5/6 | 35 | 37,900 | 157.425 | 7.00 | 7,580 |
| K · recovered runtime `41140da` | 6/6 | 2.59 | 5/6 | 32 | 32,890 | 141.869 | 6.40 | 6,578 |

K verified both browser builds, one repair and both continuations. It corrected a failed original test in the collection repair. It stalled after reading source and running the failing baseline in the other repair. Main passed that repair. In the two-case J diagnostic the repair outcomes were reversed. These are real misses and evidence of variability. Aggregate cost per verified task was 40.83 seconds on A, 46.45 on C and 28.37 on K. All observations in the CSV were checked for false successes. The first 57 had none. The final ten include a later failure and its reproduction, documented below. The early stopped turns still count as failures.

To reproduce one development turn, use `python -m scripts.execution_pilot --case CASE --model gemma4:12b --expected-digest DIGEST --image IMAGE --operator-state STATE --output NEW_FILE` with the pins above, the operator's state directory for the idle check and a fresh receipt path. The optional explicit mode changes only the requested route on the final turn. It has no authority to supply permissions or change a grade. The A and B copies received the same development observer, runner and public fixtures. The evaluator and product code for each arm were retained.

## Where progress stopped

- **Website build.** A produced a checked batch. B made three successful, revision-changing draft writes and then an invalid action. It stopped before browser verification with zero conventional receipts. C and F delivered. The engine now forwards a completed, broker-confirmed closed manifest to verification unless the edit explicitly continues. This rule does not infer completion for an open inventory. The separate frozen verifier still decides whether the artifact passes.
- **Interactive app.** The Hebrew request reached engineering. B failed a text assertion through three checks. C consumed all 14 calls after a failed assertion. F also failed. A's design-first generation passed. G retained the focused design prompt for named web sources, while keeping the adaptive fallback after rejection. Both G builds passed, albeit with later first broker work. The pilot does not establish the cause of every historical private build miss.
- **Repairs.** A hit an output limit and stalled on the collection repair. B encountered a failed verification and exhausted corrections. Its second repair ended in denial. C recovered from failed verification on both repairs. F and G each missed one. H constrained proposals immediately after a baseline failure and lost both repairs. I tried shorter instructions following baseline verification and again failed both repairs. Neither intervention was retained. The final version limits corrective schemas to malformed or repeated decisions, keeps typed action and path validation, and supplies current matching source when an exact proposed replacement fails.
- **Hebrew continuation.** A, B and C chose direct conversation with zero broker calls. The same prompt in B's explicit Repository mode returned HTTP 422 `discussion_requested`. A diagnostic changing only the intent parser (R) passed in that mode in 15.628 seconds. A restriction on editing protected tests had been treated as a global ban. The exception requires an explicit repository edit and a clear terminal constraint. Mixed prohibitions and other execution targets retain the veto.
- **English continuation.** The first discussion completed in B and C but hit the observer's five-page event ceiling. No edit turn was submitted. An explicit B diagnostic passed in 18.896 seconds when the first turn fit the observer. This does not establish a router fault. The original failures stay scored.

### Selected execution policy

The existing v4 checkpointer and broker remain the only engineering draft path. Constrained plans, declared interfaces and deterministic recipes retain their shortcuts. Open native work can start after inspection without a team-selection prerequisite. Optional advice can follow a setback or an explicit depth preference. Direct native repository assignments can inspect or act on the first decision, including a voluntary plan. A larger or reviewed assignment retains its specialist or manager. Earlier user turns still trigger review of the verified diff. The gateway can compact instructions and optional context on the existing correction attempt before shrinking the edit. A transport control covers constrained windows at 2,048, 4,096 and 8,192 tokens. These controls establish request sizing. Model performance is reported separately.

### Public gate exposed two separate regressions

The first committed runtime, `60b9601deb5eed0e2fea033e6193f1eb59f5932c`, verified 18/20, with all intent, build and repair cases passing. In two continuations the first **discussion** turn was routed to Repository. One ran to a candidate and the other stopped. Neither reached the authorized edit turn. The original public grader rejected both. The prior PR had failed later at output generation. A shared score of 18 masked different failure mechanisms.

A route-only diagnostic replayed five public first turns and five additional controls with the same installed model and no execution authority. The PR's simpler classification schema kept both failing turns in conversation. The experimental paired grammar classified both as edits even though it excluded invalid label pairs. It was removed. The replacement reuses the original compact vocabulary and pair validator. Explicit acknowledgement-only turns and edit bans are now checked before classification. The two affected turns then stayed in conversation with zero classifier calls. An indirect Hebrew request with an ambiguous target remained unresolved without project context. The diagnostic did not submit a task or count as artifact evidence.

The first Chrome control on `60b9601` verified the initial website. Its edit attempted overlapping source reads, including offsets 1,000 and 1,001 for a 1,128-character file. It exhausted the 10-call website diagnostic cap after two failed checks. The revised path can finish a small contiguous read in the broker before the next model decision and send a single compact, digest-matched observation. Larger reads and limited windows retain paging. Replayed interaction checks remain mandatory.

## Additional public controls and route isolation

A separate contributor prepared two development controls before seeing the implementation. The fixture file digest was `1316ba51a272645e901f7d910a8c6119cb827c716238f747d55f021818c4d43c`. Both A and K initially verified **0/2**. All subsequent observations on these cases are diagnostics. They cannot be counted as unseen evidence.

- **Building a site that describes a click.** Both original Auto runs ended in the local-page shortcut with zero model or broker calls. Explicit Engineering on K reached nine work calls and failed two checks in 82.786 seconds. It first rejected a browser action format. Recognizing a closed archive inventory as a deliverable routed the task into Engineering (L). Four draft operations passed, but the design lacked evidence of a visible change. The script recorded zero conventional receipts. The next experiment (M) reused the existing scenario representation for the second design attempt after a rejected interactive static plan. It verified the resulting ZIP in 24 external checks in 51.233 seconds, using seven calls and 9,757 tokens. The ZIP SHA-256 was `2fdac1f3855bca81f0761ccace6d2231f1b8549972d57fd26fb91ff91a949d1d`. A negative control with another button still fails the original behavioral validator. An ambiguous imported-page operation still needs clarification.
- **Editing one file and preserving others.** A and K reached the 500-event observation bound without broker work. K's explicit Repository submission returned HTTP 422 `discussion_requested`. A narrow edit instruction and a disjoint literal preservation list can now reach inspection (N). The original starter was readable but outside the broker's editable Python profile because it used a variable range bound. The broker inventory contained no eligible target. This task remains failed with `scope_denied`, zero model calls and zero changes. No task input or policy was altered.
- **Separate positive control.** A fresh Hebrew repair on eligible source distinguished scope handling from the source policy. P (main) reached the event limit with no broker calls. Q (candidate) verified all three independent observations in 6.205 seconds with two calls and 2,055 tokens. The first work call took 2.66 seconds. Fixture digest `ed7e803cd652a01f79f5aae9d479b0807252fe926a0429876806bdb89ed945e6`. The requested file must be present in both the visible and eligible inventories before any inference. A missing or unauthorized file is rejected. An explicit path list from the operator is never expanded.

The route comparison checked the local-page decision, read-only check, manifest and delivery intent in all four relevant modes on 26 public prompts, eight pilot turns, the two ordinary UI turns and both controls. Only the two additional controls changed from K. The static interaction retry can also change execution after a rejected design. The six-task comparison retains its actual revision. The final public and Chrome checks are reported separately.

## Ordinary Chrome session

The same diagnostic as the earlier PR exercised the real Auto composer and local Gemma on `41140da`. The build took 39.28 seconds (six calls, 4,390 tokens). The edit took 57.29 seconds (ten calls, 8,994 tokens). The retained edit failed verification once, changed the draft and passed the next check. The session stayed connected. The browser downloaded each exact archive and reopened its revision. The final ZIP hashes differed. A separate grader exercised new inputs against the ZIP and preview policy at widths 390 and 1,280. All 36 build and 60 edit checks passed, including the original behavior after editing. The edit consumed all ten available calls, leaving no headroom for another correction. This run did not reproduce every intermediate page boundary. A focused test separately covers assembling a partial read.

The failed intermediate Chrome receipt SHA-256 was `ce0a5f2e873a240d2b81725ddad4123e70b1c67a5d2400984c32bc426e6c2c5e`. The passing Chrome receipt SHA-256 was `10ccaf37f8587bbf4104acf23b4ff14c3ee7144801eeaf4546373096a6039b71`.

### A false success outside the public cohort

On `d943f2d` the same ordinary Chrome session verified the build in 40.07 seconds. The edit took 61.78 seconds. It passed a second internal verification after the first failed retained replay. Relay delivered a ZIP whose text failed the separate browser check at both widths. **This is one false success.** The external grader stopped before checking preview policy for the edited archive. Its failure summary did not save the action index. The receipt SHA-256 was `edad48e28d6984e8a7d13b721398e93efcaffcdd213c76612d36500cf2854730` and the failing ZIP SHA-256 was `1f7ae74336130dfff934181384d5e776afc456e9924a4af28d7d0f5962631757`.

The earlier passing build asserted opening text before typing. This build switched from a rejected action plan to single-click scenarios. Its saved checks began with a fill and tested three transitions. Neither the replay nor the edit contract asserted the initial result. This explains a gap in what the internal verifier could prove. The exact failing external step cannot be inferred from that receipt.

The correction retains request-grounded exact assertions before the first input or state change when a transition is missing. A scenario for explicitly declared sources can also supply a bounded opening map if no checks survived. The checks pass through the existing exact-text and action validators. Conflicts, invented text and a different button were rejected in focused tests. The external diagnostic added failure positions to its log only. Its original and updated script hashes were `dfbff6c7e8d41f26c7a2113b346a47abb03b5a80b1a24315564f274a2d846793` and `b6f7eac1a5f225a23a78548d2f749429039e691bde7fb87217e575fcce221f31`. Reversing that one logging change reproduces the original script byte for byte.

### Chrome confirmation after correction

The ordinary Auto session on `781ed95` reused the exact same prompts, independent inputs, model, image and grading criteria. The initial design was again rejected for missing effect evidence. The accepted replacement now began with an exact opening assertion before any fill. The build took 41.35 seconds, six calls and 6,293 tokens. The retained edit took 36.44 seconds, six calls and 5,548 tokens. Its previous checks replayed successfully. The downloaded ZIP and the preview policy passed all 36 build and 60 edit checks at 390 and 1,280 pixels. The same browser stayed connected and the two downloads matched different retained revisions. One successful replay cannot establish a zero error rate for future edits.

- Receipt SHA-256 `17218db6e08eb62c9a326749635d4ee76759db31d60b677a85cdd9e692270cc0`
- Build ZIP SHA-256 `497be41cf54a4449a47672b1a39813326f286460e5c7f690f3f4362f0582306f`
- Edited ZIP SHA-256 `fc814500717a4bceaf5a05abfcc332a1bec99195afb2018a0468868ece7a6488`

## Additional matched tasks after freezing 781ed95

A separate contributor prepared three more [public development cases](execution-controls-2026-12-13.md) in a new context without the earlier results. Agents shared the same filesystem. The fixtures were hashed before dispatch, after freezing the code. Each arm used the same observer and runner, with only the public fixture import replaced. Python source eligibility was checked before dispatch. No prior protected material was consulted.

| Runtime | First work | Verified | False successes | Calls | Tokens | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S · main | 2/3 | 1/3 | 0 | 15 | 12,801 | 83.209 |
| T · `781ed95` | 2/3 | 1/3 | 1 | 15 | 14,399 | 77.703 |

- The continuation used an earlier user rule and passed four independent observations on both arms. Times were 16.326 and 9.595 seconds.
- Both Hebrew repairs stopped at the event ceiling without broker work. Both explicit Repository controls returned HTTP 422 `discussion_requested`. A preservation clause referred back to original tests through a pronoun. The conservative veto still applies when the target of that instruction cannot be resolved. The earlier dedicated cases do not establish reliable scope resolution for arbitrary prose.
- On the interactive build, main failed its own responsive check. The candidate corrected a check failure and **incorrectly delivered** ZIP `42f670651687c46e3493c5b720dd523e714d3d2226cb473a2576f69ff9654ef5`. External browser grading rejected it. Reproduction U recorded only action types, known selector identities and external failure positions. The internal plan checked an alternative selector, while the external browser could not find the requested control at step 2. This reproduces the failure class on a different archive. The original receipt had no step index.

The last change extends the existing selector binder to explicit groups of button IDs. Each requires change evidence for that ID. Alternative names and output-only checks cannot satisfy that obligation. Ordinary output fields do not become buttons. V passed all 22 external checks on the same development request in 43.108 seconds with seven calls and 8,162 tokens. Its ZIP SHA-256 was `9f893829b73f932e0063c29ba6271d81763ee82fd218f550ed43ef5d83e86750`. This is a diagnostic after observation. The 1/3 result with one false success stands. The original and reproduced false successes are separate rows in the CSV.

The only code change after `781ed95` was grouping selectors in the request. Comparison over the 26 public prompts, eight original pilot turns, two Chrome turns, two transfer controls and four additional turns found one changed binding, the additional interactive build. The Chrome session remains attributed to `781ed95`. No additional browser-model replay was needed for those unchanged prompts.

## Public Auto regression

| Clean runtime | Verified | Continuations | False successes | Calls | Accounted tokens | Case seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Main `544bfe0` | 20/20 | 5/5 | 0 | 65 | 52,706 | 232.147 |
| Original PR runtime `139f157` | 18/20 | 3/5 | 0 | 59 | 46,637 | 236.771 |
| Intermediate `60b9601` | 18/20 | 3/5 | 0 | 49 | 42,364 | 169.631 |
| Recovered runtime `41140da` | 20/20 | 5/5 | 0 | 51 | 43,073 | 187.049 |
| Scope update `d943f2d` | 20/20 | 5/5 | 0 | 50 | 40,808 | 177.518 |
| Opening assertions `781ed95` | 20/20 | 5/5 | 0 | 50 | 41,868 | 191.501 |
| Final runtime `dcafb4d` | 20/20 | 5/5 | 0 | 52 | 46,702 | 193.388 |

The K public run scored all 20 with zero blocks and zero unverified completions. Each of the five first discussion turns had zero conventional receipts. All five follow-up edits reached a checked candidate requiring review. All 51 calls had provider usage measurements. At the same score as main this run used 21.5% fewer calls, 18.3% fewer tokens and 19.4% less summed case time. This single fixed comparison demonstrates a recovery and a measured cost reduction. It cannot establish generalization on unseen tasks.

The K runtime was `41140da776fa960c3128ac66d9e6207eb31825e2`. The public receipt SHA-256 was `d380c69af12dff20a1535b32c9d029f7f1720166093bd8f7e01d722c2441cfc7`. The offline Linux run passed 1,615 Python tests, including integration with disposable PostgreSQL, and 23 Node checks. The earlier runtime passed 1,613 Python and 23 Node checks. Both offline gates ran in a networkless local image. The enforced execution tasks used the pinned sandbox image above.

The `781ed95` public run scored all 20 with no unverified completions, blocks or false successes. The five conversation setups recorded zero conventional receipts and each edit reached a verified candidate requiring operator review. Provider accounting covered all 50 calls. Compared with main, calls fell 23.1%, tokens 20.6% and summed time 17.5%. The host, evaluator, ordered cohort, model, image and settings matched. The clean checkout was unchanged after the run. Receipt SHA-256 `8a5cc5b3128be64ed75a563b452dfa2c6b99bbcf0295243f94a659a39aa46eb0`.

## Final release checks

On `dcafb4d`, all four public groups verified 5/5. No false successes, blocks or unverified completions were recorded. All five continuation candidates required operator review. One continuation recovered from invalid model output. The provider measured 51 of 52 calls. The accounted total includes 4,861 tokens for one unmeasured call. Relative to the matched main run this is 20% fewer calls, 11.4% fewer accounted tokens and 16.7% less summed case time. This is a single matched observation, subject to output variability. The cohort, evaluator, case order, settings, host, sandbox and model were checked against the baseline receipt. The checkout was clean before and after. Receipt SHA-256 `60c8f9f5f2a67d8d045c256610598fc361e34bc8fe568a623ec905bed69990f3`.


The last runtime `dcafb4dd3fe29afab6e5b299803279c0ef60c574` (tree `d077ffc8399f92abf8ef4e474949388853148ef1`) passed 1,620 Python tests in 108.200 seconds including disposable PostgreSQL and 23 Node checks in a networkless container. The final evidence commit changes documentation only.

Runtime `781ed950e21ac51e85b1061137b37a2140927ff9` (tree `c2054e32f82664e49350c353817aa281d8d2b068`) passed 1,619 Python tests in 109.536 seconds with temporary PostgreSQL and 23 Node checks in a networkless container.

On a second clean checkout after the scope and static interaction changes, the `d943f2d` public Auto run verified 5/5 in each of the four groups, with zero blocked, zero unverified completions and zero false successes. All five continuation setups recorded zero conventional receipts. All five edits required review. Provider usage covered 50 of 50 calls. Relative to main, public calls fell 23.1%, tokens 22.6% and summed case time 23.5%. The public receipt SHA-256 was `aa8504463223b174222f805c61ca36538e0f566dda132d5fa311cfcc4d493db9`. Host, settings, image, model, evaluator and ordered cohort were compared directly against main's receipt. The clean checkout remained unchanged.

The intervening runtime was `d943f2dbca60d342e1b042ba13435e0042174827`, tree `04291fd403c9df582a1f6de1ff54ce062bd795e4`. The isolated offline run passed 1,619 Python tests in 109.461 seconds and 23 Node checks. This included the unit, integration and disposable PostgreSQL lanes. Scripted responses and transport tests exercised rejection, resumption, small context windows, preservation of prior checks and unauthorized edits. All autonomous results above came from separate local-model runs.

## Qualification rules and remaining isolation requirement

The public regression is scored with the original evaluator. The model, host, image, case order, cohort digest, evaluator digest and run settings match the [recorded main comparison](adaptive-execution-2026-12-12.md#comparable-public-runs). Main's receipt SHA-256 is `546947f81e4c3f92c7ce70f3469a5b14e278cffd1f83705a3c8dbe4193418a65`. The first runtime receipt is `097d7aca4d1afbffdb29b520f4fa4e8a94b1d553d98ebf428d84caf16d059df4`.

No new private round was claimed. All available developer and agent processes share a user and filesystem. A directory with mode 0700 under that user would still be accessible to development. The [rotating protocol](../CODEX_COMPARISON.md#rotating-relay-acceptance-for-each-iteration) needs a trusted evaluator with separate access, the existing ledger, an independent author and reviewer, and a fresh preregistered digest. The earlier private pairs (13 vs 9 and 9 vs 9) remain closed. No previous protected tasks or answer keys were used. Neither the six development cases nor the separately authored public controls replace a private round.

Restart with a frozen runtime and independently held inputs. Compare the same new 20 tasks on main and candidate. Require 20 scored, at least 18 verified per qualifying group, zero false successes, no material regression and evidence of general improvement before merging. The earlier OpenHands SDK provider HTTP 500 remains documented in the [original diagnostic](adaptive-execution-2026-12-12.md#openhands). There is no comparable OpenHands performance claim.
