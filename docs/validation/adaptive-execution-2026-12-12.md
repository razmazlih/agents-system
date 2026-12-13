# Adaptive execution validation · 12 December 2026

**Release blocked.** The final implementation `139f157210b20ff27d1ad7559404ee0cf686f1b9` and its baseline each verified 9/20 in their matched independent round. The required 18/20 was not reached. The successful website continuation below is a concrete improvement in one control, with no demonstrated improvement across unseen tasks.

## What was stopping execution

The [historical run](relay-execution-stability-2026-12-10.md) verified 18/20. Two runs exhausted the design path before a browser receipt. A rejected interaction specification could end a build before the model had a page to inspect. The previous per-file adapter required a predetermined inventory and accepted a single write per path. Recovery could repeat a schema that did not fit the available context. In repository work, a provisional file count constrained the entire run. An oversized read history could be discarded as a unit.

The v4 conversation path lets a first valid action or a rejected advisory design move into scoped draft work. Its [journal](../../orchestration/engineering_actions.py) and [broker](../../execution/engineering_explore.py) support multiple revisions and real tool feedback. Repository progress can extend the initial allocation within the user's ledger. A failing baseline identifies the original revision and leaves the latest usable source ranges visible. Verification still runs against the actual candidate. The check designer receives the request and structural locators separately from the development transcript. Retained page checks replay alongside new checks.

## Comparable public runs

Calls and tokens are totals over recorded turns. The expected no-broker denial has no model accounting in every run.

The feature branch started from upstream `544bfe0b6e096a355bb8dc9add0c627095202719`. This is a later revision than the historical report. Each [public regression](relay-next-acceptance.md) ran in a clean checkout with authenticated Auto, a disposable project per case, native Gemma 4 12B, context 8,192, seed 241029 and external fallback disabled. The limits were 180 seconds, 24,000 accounting tokens and 14 model calls per turn with one active task. Times sum the measured case durations. Different local residency, scheduler load and output variation can affect comparisons.

| Runtime | Verified | Blocked | False successes | Calls | Tokens | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `544bfe0` | 20/20 | 0 | 0 | 65 | 52,706 | 232.147 |
| `6ede7b4` | 18/20 | 0 | 0 | 72 | 58,412 | 266.533 |
| `2b7e967` | 18/20 | 0 | 0 | 64 | 49,444 | 228.740 |
| `1da4a1b` | 19/20 | 0 | 0 | 58 | 48,634 | 222.440 |
| `1b27c76` | 19/20 | 0 | 0 | 58 | 49,559 | 220.122 |
| `139f157` | 18/20 | 0 | 0 | 59 | 46,637 | 236.771 |

Both the starting and final runs began with cold model residency, nominal thermal and normal memory pressure. The final public run passed the initial numeric threshold but lost two previously verified continuations. Intent, build and repair each verified 5/5. Continuation verified 3/5. Both `unicode-prefix` and `allow-empty` first recorded an output limit. Their terminal codes were `model_unavailable` and `verification_failed` respectively. No unverified completion was counted. Summed case time rose 2.0% and accounted tokens fell 11.5%. The lower usage does not compensate for the missed work.

Public receipt SHA-256 values were `546947f81e4c3f92c7ce70f3469a5b14e278cffd1f83705a3c8dbe4193418a65` for the baseline and `e9a95060da58bc6895d170999516281dd779c874b8f73c3f4c36bf8769c0fb8c` for the final run. The cases, order, evaluator, model, image and settings matched.

The first candidate stalled on a repeated read after a failed baseline. A separate continuation exhausted its budget. A two-case diagnostic reproduced the repeated read, while the continuation passed unchanged. At `2b7e967` all five repair cases passed, but two continuations failed. The first hit the software engineer's default output cap and the second exhausted repair attempts after a malformed reply. The final runtime sizes literal edits from available source and the registered 2,048-token ceiling. Routine repository inspection retains the smaller 512-token request. The gateway can shrink these requests to fit hardware and task limits. No operator budget was increased.

At `1da4a1b` one continuation still hit output limits. Two small-context transport controls exposed that the enlarged cap also applied to non-edit answers and reports. Both controls failed against the earlier profile and passed after restricting the allowance to repository actions. The scoped runtime `1b27c76` still stopped on one continuation. Its diagnostic replay passed with no changes, so the original failure remains scored. The next revision compacts only the recovery schema following an output cutoff. It does not limit normal edits to one file.

- Local model digest `sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6`
- Execution image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b`
- Public cohort `198b6513bd5e36705f1928a9140f10e9a0df8d49cd1eda785d7d91b5294fce7b`
- Public evaluator entry point `b5049a84f414445878d7d14058d4cb11dfb5b3ce67ff7abeebedbe0ba31a0681`
- Combined protected evaluator `77f605030856d9dee0f44b55008b96511b490f58557dbc77738aedf373a11ec3`

## Independently held tasks

Each independently authored intake included ten Hebrew and ten English tasks, interactive stateful applications and recovery. The first registered package digest was `e8190aa30e834c339847ad3a4394b043fdf7b6b2e3622e5cc1c5896af8f18f27`. A separate reviewer matched the blind review, package, ledger, settings, evaluator and finalized receipts. Both arms scored all 20, with no blocks or false successes. One initial fixture failed a preflight in each arm and stayed scored. Both had one unverified completion.

| First round | Intent | Build | Repair | Continue | Verified | Calls | Accounted tokens | Task seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `544bfe0` | 4 | 3 | 3 | 3 | 13/20 | 80 | 77,287 | 378.959 |
| `1b27c76` | 4 | 0 | 3 | 2 | 9/20 | 84 | 66,671 | 264.057 |

**Both arms failed the 18/20 gate.** Nine verified in both arms and seven failed in both. Four regressed and none improved. Failed builds account for 109.994 s of the 114.902 s reduction. The lower total time is not evidence of faster delivery. Two calls per arm lacked direct usage measurements. The accounted tokens per verified task increased from 5,945 to 7,408.

The review exposed early schema rejections. Inspection of the public execution path showed that the adaptive branch discarded native design schemas and tied early drafting to team selection. The revised path keeps feasible structured planning for an explicit interface, allows a changed proposal format, and still transitions into draft work without a complete plan. The original private evidence remains closed. Any later rotating intake is a different population.

### Second preregistered intake

A different, independently reviewed package was frozen at `10672c83daf5ff217366508ec60b83cbd927909aa7a5b3e2a63dde9dd70d3ddd` after fixture eligibility checks. The pair used the same settings and unchanged evaluator. The reviewer recomputed the verdicts from the original receipts, six blinded packets, frozen reviews and matching ledger. There were no retries or replacements. Compare arms only within this intake.

| Second round | Intent | Build | Repair | Continue | Verified | Calls | Accounted tokens | Task seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `544bfe0` | 4 | 1 | 2 | 2 | 9/20 | 58 | 44,157 | 174.808 |
| `139f157` | 4 | 0 | 3 | 2 | 9/20 | 61 | 47,633 | 198.429 |

**Neither arm qualified.** Eight passed both, ten failed both, one repair improved and one build regressed. All seven starting-state digests matched per arm. In each arm one HTTP 503 before dispatch was counted as a failure, 23/24 turns have accounting, three completions lacked confirmed model provenance, zero cases were blocked and zero false successes were recorded. The three unverified outcomes do not count as passes. Task time increased 13.5% and accounted tokens 7.9%. Provider measurements covered 57/58 and 59/61 calls respectively. Both local API cost counters were zero. These figures exclude hardware and electricity.

The independent reviewer found that four of the five candidate builds had no tool receipt. Two had a recorded missing browser effect. Build terminal codes included one verification failure and one failed check. Repository terminals included two scope denials, a stall and an unconfigured execution path across the repair and continuation families. First failures may be recovered and are not necessarily final causes. No hidden instructions, expected results or per-case content were returned to development.

### Restart point

Resume from `139f157`. Reproduce the gap with independently authored public projects. Trace route selection and admission before the first tool call separately from artifact validation. Distinguish deterministic responses and unconfirmed inference from measured model work. For scope denials verify project binding and editable files with synthetic owners, and preserve the denial if the requested edit is outside scope. Any future qualification must follow the [rotating protocol](../CODEX_COMPARISON.md#rotating-relay-acceptance-for-each-iteration). No rerun of these sealed tasks can qualify a different runtime.

## Chrome and sandbox diagnostics

A separate local diagnostic drove the normal Auto composer in system Chrome 158 and installed Chrome for Testing 159 with no explicit runtime and checked the visible assistant answer and download identity. It requested a responsive three-file offline page with a named input and greeting, then a second button preserving the original interaction. It used the website lane's ten-call cap and the same 24,000-token, 180-second limits. The browser grader exercised two separate inputs on both the ZIP and preview policy at 390 and 1,280 pixels. Model-generated JavaScript ran only inside the execution sandbox.

- Baseline design failed three times before delivery in 10.62 s. The dependent edit was blocked.
- `6ede7b4` delivered the initial page in 27.47 s. All 36 independent checks passed. The edit failed the retained narrow-screen replay after consuming ten calls. Delivery stayed closed.
- `b5bbe6e` passed the first page again but rejected a repeated proposal error after inspecting another file. The journal now distinguishes new contiguous source coverage from a repeated observation. These development diagnostics are outside the scored cohorts.
- At `6255740` the edit failed a real browser check, recovered with a changed file and passed all 60 independent checks on the updated archive and preview. The Chrome controller disconnected before the second download could be checked. The interface diagnostic therefore failed even though the independent artifact checks passed.
- At `2b7e967` the initial delivery and its renewal passed. The follow-up exhausted the ten calls after a truncated replacement and failed the responsive replay. Its UI target closed during polling. The final correction removes redundant source bodies when recovering from an ambiguous replacement.

### Final Auto interaction

The same browser controller exited after 30–32 s on an idle synthetic page without Relay or inference. The installed Chrome for Testing 159.0.8154.6 stayed connected in the idle control. Using it instead of system Chrome affects the interactive timing comparison. The earlier failure preceded any delivered page. The website lane, execution image, assertions, model, limits and independent ZIP/preview checks were retained.

The final runtime `139f157` passed both turns with no reconnect, resubmission, page errors or horizontal overflow. Each response added one visible assistant message. The controller verified current revision links, renewal identity, downloaded URL and bytes. The edit used the retained revision through the broker. The initial rejected behavioral plan transitioned to real draft work. The two widths and two delivery surfaces passed all 96 browser checks in total.

| Operation | Calls | Tokens | Seconds | Checks | Download SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- |
| Build | 7 | 5,253 | 35.84 | 36/36 | `b792188614ba36c5f51f1bb0624446081bf36a83e422c97a6e1b91ebe723b557` |
| Continue | 7 | 7,463 | 39.68 | 60/60 | `7b31c62c0c291b8507b1ba6abef93a24b878cf1e52614ef33f6d4ce49e8eef29` |

Two simple requests in Hebrew and English also reached a single visible correct reply through the Auto composer in a development run. The UI diagnostic used the pinned model. It does not measure the quality of automatic model switching.

## OpenHands

One additional website diagnostic used the same Gemma identity, context, time, call and token caps. The baseline stopped after three design rejections (11.646 s). The first Relay candidate `6ede7b4` reached verification after one design rejection but did not deliver (67.867 s). The isolated OpenHands SDK 1.67.0 worker received HTTP 500 from Ollama on its first tool request. It had no delivered artifact or reliable token total. No comparative speed or completion advantage was established. No SDK dependency was added to Relay.

## Validation boundaries

The implementation follows the iterative tool-result pattern described in [the Codex loop](https://openai.com/index/unrolling-the-codex-agent-loop/) and [OpenHands actions and observations](https://docs.openhands.dev/sdk/arch/agent). Relay keeps its existing graph, budget, broker, project authorization and publication mechanisms. This change introduces no new inference provider, model weights or host shell. A named sandbox profile and an approved dependency environment still constrain what can run.

Codex wrote and reviewed the runtime and regression tests. The public Auto runner and the Chrome diagnostic drove Relay. Scripted transports tested malformed proposals, multiple drafts, failure diagnostics, immutable evidence, consent, project boundaries and recovery. These are separate from real local inference. A separate author and reviewer held the private package, its tests and its grading material throughout development. Only aggregate results are reported here.

A Docker Desktop image check originally failed because the CLI template errored on a missing Volumes key. The maintenance change retains the full digest, requires valid image configuration and rejects declared volumes. The installed hook uses the repository's hosted fallback when validation inputs change. No trust setting, operator secret, release threshold or protected verifier was changed.

### Automated checks

- The offline Linux image passed 1,592 Python tests including PostgreSQL integration, and 23 Node tests before the retained mount fix. The final edit then passed 281 focused unit and integration tests. The [final runtime push](https://github.com/razmazlih/agents-system/actions/runs/49004063878) passed all eight jobs on `139f157210b20ff27d1ad7559404ee0cf686f1b9`, including the complete unit, integration, browser, container and OCI gates.
- 23 local enforcing OCI checks passed against the implementation's unchanged sandbox and service paths. The selection included the new real Chromium probe, isolation and preview/service tests. The [first hosted push](https://github.com/razmazlih/agents-system/actions/runs/49001183377) passed all eleven jobs, including earlier revisions, browser, integration, OCI and container validation. It covers `2b7e967`, before the later model sizing changes. The final PR has its own required checks.
- Negative controls include stale or mismatched reads, permission forgery, leaked credentials in observations, prompt injection, stale revisions, canceled work, changed dependency locks, incomplete replays, output limits and rejected proposals. A non-delivery cannot become a learned success.
