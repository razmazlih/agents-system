# Adaptive execution qualification · 13 December 2026

**Draft PR #44. Promotion remains blocked.** Development continued on `codex/adaptive-execution-intelligence` at `9a06d84b5cebd6e89c7671f97ed7818bbd37becb`. Main was `544bfe0b6e096a355bb8dc9add0c627095202719`. The release candidate is `5c20d7de58ed837328803742f1a65a9701f912c2` (tree `d003a9b7fb03e26abc72c92eb283db1968a46a74`). The V4 comparison runtime was `2ccb775bf186bbd26943121ecef46203f940aef5` (tree `9ca79e83f42a2cc4d4257e2c55b9eba11d5fb0d8`). The [earlier results](execution-reliability-2026-12-12.md), including failures, remain tied to their original revisions.

## What changed

- **Intent.** On main, a Hebrew repair containing a reference to existing tests ended as a direct answer. Forcing Repository on the same request produced HTTP 422 `discussion_requested` before tool work. The shared intent decision rejected the request in both paths. It now separates explicit test retention and literal file constraints from broader prohibitions. Acknowledgment, explanation, planning, ambiguous restrictions and conflicting bans stay outside execution. Target lists can only narrow the broker's scope, including on resume.
- **Source profile.** The falling-readings repair reached inspection on main and stopped with `scope_denied`. A common index traversal made the original file ineligible. A restricted existing `range(..., len(sequence))` can now serve as an edit anchor only. The original cannot run, qualify dependencies or satisfy a requested baseline. The replacement must pass the normal profile. [Counterexamples](../../tests/test_repository_edits.py) cover other files, private and test paths, unsafe imports, shadowing, dependency chains, computed bounds and unsupported calls. Protected tests and operator adoption remain separate from model actions.
- **Feedback.** The repository worker distinguishes bytes fetched from text visible in a prompt. It can reuse an unseen suffix only for the same candidate and path. Explicit baseline checks run before mutation where supported. A rollback restores the best snapshot and reports a bounded description of the rejected change and failed checks. No new routing tier, budget increase or model download was needed.
- **Verification.** Engineering verification now binds the ordered checks and candidate to the project, and delivery checks source, ZIP, revision and parent. Changed proposals or inherited checks require fresh verification. Regression tests cover missing opening conditions, mismatched outputs, repeated inputs, missing prior behavior, changed archives and stale checkpoints. These controls improve rejection of known error families. They cannot prove that a generated test plan captures every requirement.

## Matched public development cases

Codex wrote the implementation and [four probes](../../scripts/fixtures/execution_reliability.py). A separate development agent prepared [three more controls](../../scripts/fixtures/execution_controls.py) in a separate context with the same account. These are development observations. Gemma generated the actual candidates. The [runner](../../scripts/execution_pilot.py) used the authenticated Auto messages API, disposable state and real broker. External checks used additional Python inputs or the delivered preview and downloaded archive in networkless Chromium at two widths.

The same public grader from main, paired case definitions, observer, permissions, loopback model, enforcing image, context 8,192, seed 241029 and limits of 14 calls, 24,000 tokens and 180 seconds per turn applied throughout. Tasks ran serially in eco mode. Inventory, status and inspection are separate from productive operations. The observer closes before grading. Attempts include denied or failed operations. The [CSV](execution-qualification-2026-12-13.csv) retains the distinct diagnostic route, case and receipt digests. The cost columns sum all turns and failures. Time includes independent checks and excludes readiness outside the case timer.

- Gemma 4 12B `sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6`
- Runtime image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`
- Public grader `b5049a84f414445878d7d14058d4cb11dfb5b3ce67ff7abeebedbe0ba31a0681`
- Additional controls `382ec33b07784e7e65cddbd5e4018ba8291c02f4339076f383ec3fbc6254089b`

A used main. V1 was an intermediate development snapshot. V2 matched `9387fa3` byte for byte across backend, orchestration, execution, models and lab. V2 followed changes to baseline intent, rollback feedback, opening-state checks and lab prompt scope. For the runtime files changed since `9a06d84`, SHA-256 of compact sorted JSON mapping relative paths to file SHA-256 values was `aed8a3b561278254ff083287f6a933ce9cf716702685e7997015a2d7d636bf5e` (A), `1e1ee17f85ee03d4e3d39bab0adcd59d1282e44603041594040eaf2a068768d8` (V1) and `28ae392d92e915531ea71f32a70ca4719e9e23a0047ef33eeea058b15cec2c7a` (V2). An occupied model slot blocked a baseline preflight. No task was dispatched in that attempt. The two outstanding tasks ran after the slot was free.

| Version | First work | Verified | False successes | Calls | Accounted tokens | Summed seconds |
|---|---:|---:|---:|---:|---:|---:|
| Main A | 4/7 | 4/7 | 0 | 30 | 26,452 | 144.198 |
| V1 | 7/7 | 6/7 | 0 | 35 | 37,079 | 160.350 |
| V2 | 7/7 | 5/7 | 0 | 33 | 36,436 | 154.127 |
| V3 | 7/7 | 6/7 | 1 | 35 | 39,452 | 143.697 |
| V4 with unchanged V3 sites | 7/7 | 7/7 | 0 | 33 | 36,354 | 134.493 |

There were 11 productive operations on main and 26 on V4. Median first work among tasks reaching work moved from 5.89 to 2.18 seconds. The sets differ and the first call can be a requested failing baseline. Across all attempts per verified result, calls moved from 7.50 to 4.71, accounted tokens from 6,613 to 5,193 and time from 36.05 to 19.21 seconds. Total calls and tokens rose as more tasks reached execution. One V4 call had estimated usage of 4,809 tokens on the rental continuation. All 30 main calls were measured. Admission saw 26,197–44,297 MiB available on main and 25,818–30,582 MiB on V4, with nominal thermal state and normal pressure. Peak memory was not measured. Main included cold and warm starts. V4 was warm. Sampling, load, order and small sample size limit timing conclusions.

The two websites passed 18 and 34 checks. Both continuations passed additional inputs after a discussion-only turn. The two initially blocked repairs passed 3 and 4 checks. The remaining repair passed 6 after a failing baseline and a successful check of the edit. These 74 checks measure behavior of the actual artifacts. The seven tasks are exposed development fixtures.

V2 scoped the previously missed singular test request. One required baseline failed and a subsequent invalid action stopped the task. An instrumented diagnostic reproduced a rejection of a model-supplied command argument on a verify request. The broker still owns the command. An unsupported field on a known action now rejects the entire proposal and permits one clean proposal through the existing format correction. Unknown operations, scope changes and repeated invalid proposals stay denied.

A separate diagnostic found two distinct invalid submissions with identical expected error text in adjacent change assertions. Both Chromium viewports observed the same text. The verifier correctly rejected an unobserved change. The generated static plan can now insert a prior contrasting full submission between those cases. It preserves the two exact transitions and the action ceiling. Partial input sets, navigation, explicit operator sequences and persistent state fall outside that adjustment. In an additional synthetic calculator control, isolated Chromium accepted the correct form at 390 and 1280 pixels. A form ignoring the second invalid field failed at step 12 (`text_unchanged`). A form stuck in its earlier error failed at step 9 (`text_mismatch`). The diagnostic script expected the same reason for both and its final reason assertion failed. Both deliberately incorrect outputs were rejected at both widths. No acceptance assertion was changed.

V3 passed 34 external checks for the two-input site after an initial format rejection. It also exposed a false success on a repository task. The only original test passed on the reviewed candidate but the external driver rejected additional inputs. The receipt establishes an output mismatch without identifying a specific wrong expression. V4 promotes an edit to the existing full-diff review when no positive baseline check remains. The reviewer must consider contrasting cases and can reject the candidate even after the suite passes. A reviewer veto clears adoption and requires another change. This uses the same limits. Review by a model still cannot replace checks on the adopted bytes.

V3 runtime hash `da36250d18e037017107848b14b981f42ea08eef4fa3c8fb0db0cf0c49b7a194`. V4 runtime hash `5baa81c57c81c02daea0ae47e42240216fafda2105bf803e32baa9eed6e9755e`. Only the repository worker changed between V3 and V4. Both browser results in the V4 summary are the unchanged V3 observations. All five repository probes ran again on V4. The CSV contains no duplicate rows for reused observations. A separate eighth task was frozen after the final review change (fixture file SHA-256 `b51c58f2e5d4c2b7757c2ddf4880f683dc38d4d08322681d01874f4c6aa719b4`). Its results are separate from the seven-task comparisons.

| Separate transfer | Verified | Checks | Calls | Tokens | Seconds | Repository verifications |
|---|---:|---:|---:|---:|---:|---:|
| Main | 1/1 | 6 | 4 | 3,221 | 14.248 | 1 |
| V4 | 1/1 | 6 | 3 | 3,200 | 9.232 | 2 |

The extra tiered-price case reached independent verification in both arms. V4 also ran the requested before-edit check, then the post-edit check. The unchanged product grader gives credit to both. One additional public task cannot establish private generalization.

## Frozen public regression

The V4 clean run used the unchanged 20-task public inventory `198b6513bd5e36705f1928a9140f10e9a0df8d49cd1eda785d7d91b5294fce7b`. It met the numerical floor with 19 verified, one unverified completion, zero blocked and zero false successes. Receipt SHA-256 `8d45b19809f4a8d50ae360e5b5eda96124ad2b6fbbb44ba7e23c648b6bb27dd7`. The failed repair exhausted the original observer's five pages of 100 events. Its missing tool count is unknown. Separate intent replay on V4 showed that the first two sentences described the problem and desired behavior. The later imperative was missed and the preservation clause forced discussion. We kept this result, the observation cap and all scoring rules intact.

The only V5 runtime change was in `orchestration/delivery_intent.py`. It follows a repository problem statement across sentences until an explicit edit directive or a reason to stop, including a request for explanation, a question, a quoted example or a planning instruction. The new bilingual controls include conflicting instructions and receipt-only turns. A fresh Hebrew discount repair placed the imperative in the fourth sentence. V4 classified that request as discussion in an isolated route check. V5 Auto reached three productive operations and passed four external checks in 9.254 seconds, two calls and 1,989 tokens. This is the separate `late` row of the development CSV.

A deterministic comparison covered all 44 public and development prompts in four modes. Of 176 decisions, only Auto and Repository for the affected public request changed. All development decisions were identical, so the V4 development numbers are retained with their original attribution. The routing change warranted a complete public gate for the new runtime. No rerun of an unchanged revision was used to select a score.

The [main receipt](adaptive-execution-2026-12-12.md) is historical evidence for the same baseline, grader, host type, cohort, model, sandbox, budget and seed. Its SHA-256 was `546947f81e4c3f92c7ce70f3469a5b14e278cffd1f83705a3c8dbe4193418a65`. The comparison with the earlier PR runtime also uses the [prior report](execution-reliability-2026-12-12.md#public-auto-regression). This round used the ordinary messages API. It did not repeat the older manual frontend session. Browser product checks and frontend CI are separate.

| Runtime | Verified | Continuations | False successes | Calls | Tokens | Case seconds |
|---|---:|---:|---:|---:|---:|---:|
| Main `544bfe0` | 20/20 | 5/5 | 0 | 65 | 52,706 | 232.147 |
| Prior `dcafb4d` | 20/20 | 5/5 | 0 | 52 | 46,702 | 193.388 |
| V4 `2ccb775` | 19/20 | 5/5 | 0 | 49 | 44,023 | 201.402 |
| V5 `5c20d7d` | 20/20 | 5/5 | 0 | 49 | 39,600 | 174.465 |

[Per-case observations for both runs](execution-qualification-2026-12-13-public.csv) include failures, tool receipts and resource samples. V5 verified five in each family with 149 independent checks, zero unverified completions, zero blocks and zero false successes. All 49 calls reported provider usage. The expected missing-broker refusal returned HTTP 503 without an inference receipt. All five continuation setup turns recorded zero conventional tool receipts. Each follow-up recorded four and left adoption subject to operator review. Both public runs used matching model, host, image, inventory order, grader and settings. V5 was clean before and after. Receipt SHA-256 `f014137e6f567cbebb1e57cd4656f9f51e91be562c11bd18e77807dac05858b2`.

Relative to the historical main observation, V5 used 24.6% fewer calls, 24.9% fewer accounted tokens and 24.8% less summed time. Per verified result that is 2.45 calls, 1,980 tokens and 8.72 seconds. Compared with `dcafb4d` the corresponding reductions are 5.8%, 15.2% and 9.8%. The earlier figure of 46,702 tokens included an estimate for one call. V5 admission recorded 18,979–43,390 MiB of available memory, normal pressure and nominal thermal state. Eighteen starts were warm and two were cold. Differences include sampling and host variation.

## Test and release evidence

The first offline attempt recorded four errors and six skips. The older image lacked the key-generation prerequisite and full PostgreSQL coverage. Three lab tests exposed an ambiguous generated scope request. The lab now names the editable file separately from the restriction to a function body. The original negative assertions remain in place. The fuller local image `sha256:e49985f239eeda63b0256b356164efa83647d817ac89fd572fe3c3ad737a5e8b` ran with a non-root user and no network. The V2 snapshot passed 1,645 Python tests in 125.075 seconds. V4 passed 1,647 in 119.869 seconds including disposable PostgreSQL. V5 passed 1,647 in 123.863 seconds. All three passed 23 Node tests. A targeted macOS run initially lacked permission to bind synthetic test sockets. All 14 Auto module tests passed with local socket access. The tracked input and archived scorecard checks also passed. These counts cover offline validation, separate from the real-model and delivery checks.

To reproduce the public regression, use a clean checkout of `5c20d7d` with the project's existing Python environment and the locally installed pinned model and image. Extract the public runner from `544bfe0` into an empty scratch directory outside the repository. Only the public runner uses the current checkout for application imports.

```sh
git show 544bfe0:scripts/accept_relay_next.py > "$scratch/public_gate.py"
PYTHONPATH="$PWD" "$venv/bin/python" "$scratch/public_gate.py" --regression --run-local-model \
  --model gemma4:12b --expected-digest "$model_digest" --image "$image_id" --context 8192 \
  --seed 241029 --operator-state "$operator_state" --output "$scratch/public.json"
```

The local validation hook selected hosted checks because its validation inputs changed. Check CI on the exact PR head before promotion. No release bypass or trust setting change was made. [PR #44](https://github.com/razmazlih/agents-system/pull/44) retains the evidence. The earlier [OpenHands provider failure](adaptive-execution-2026-12-12.md#openhands) still precludes a matched claim.

## Isolation and restart

A transport exercise ran the standalone launcher and evaluator client under non-root UIDs 65532 and 65534 in one disposable Linux container with no network, no host mounts, a read-only root and all capabilities dropped. It used separate checkouts (main for Relay, `9387fa3` for the test driver), a mock provider and no execution service. It exercised kernel peer checks, anonymous rejection, authenticated HTTP, readiness, project creation, empty integration/workspace checks and session cleanup. The runtime could not read the evaluator's synthetic canary or write to its tree or bridge. The client could read the canary and could not read the arm's source. A disabled Unix socket stood in for engine configuration. No engine, model, private case, operator evidence or round ledger was used in that exercise. The shared container administrator means this proves transport behavior only.

The [independent operator procedure](../CODEX_COMPARISON.md#independent-operator-handoff) keeps both arm checkouts off the evaluator's import path. Only the runtime child starts arm code. The scorer uses its own reviewed installation and its own isolated engine to test untrusted outputs. The operator verifies access-denial evidence with positive controls and pins a digest of that evidence, accounts, engines, versions and original registration history. The runner rejects missing custody, identical principals, a shared engine identity, changed history and unobservable requirements before claiming the arm. Cold archived state, recovery requiring a delivery, and cancellation needing evidence of artifact absence or late output still need independent adapters. Preserve any such package without substitution.

**Private gate unrun.** No independent operator or original series ledger is connected. No alternative ledger was initialized for qualification. Earlier protected rounds remain closed. To resume, the owner needs to authorize an independent custodian with the original populated ledger or its authenticated backup. Keep it with the custodian. Have them use the linked procedure to provision isolated accounts and engines, review and pin evaluator code independently of both arms, and freeze a fresh author/reviewer-approved 20-task package, five per family. Compare candidate and baseline with the settings above and release only sanitized aggregate results. Require 20 scored, at least 18 verified, zero false successes, retained continuation behavior and evidence of improvement without material regressions. A changed runtime after a protected run needs a fresh package. Keep the PR in draft pending that evidence and all release checks.
