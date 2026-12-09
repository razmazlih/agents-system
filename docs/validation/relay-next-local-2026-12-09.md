# Relay Next local validation · 2026-12-09

The development branch started at the GitHub `main` revision `06cdb3a6a57f561db548b01e02c20265c13708e4`. The evaluation used an arm64 Mac with 64 GiB of unified memory, local Ollama, Docker Desktop 29.10.1 and an existing execution image `sha256:48b0c1565452d265741cbcaa2651b28232d235888cb3fe8056bdcb082bb89cea`. AI calls were serial, the context limit was 8192, and SQLite, PostgreSQL and project fixtures were disposable. [Reproduction commands](relay-next-acceptance.md)

## What reached the ordinary chat path

| Area | Evidence |
| --- | --- |
| Intent and capability awareness | Regression tests exercise indirect bilingual requests, explicit discussion, read-only checks and project-bound broker readiness. The authenticated local app reported the broker as configured and correctly identified a project with no repository attached. |
| Deterministic actions | The live development endpoint initially sent `37 * 14` to a local model, which answered 478. After the parser change, the same Auto request returned 518 with zero model calls. |
| Model selection | The native launcher reported Automatic. An authenticated request selected installed `gemma3:4b` with `lightweight_fit`, answered Tokyo, and recorded 125 tokens in one real model call. Run `64d3f3dbf8434ea589b817b19eb90ae2`. The pinned-model cohorts measure workflow performance on fixed weights. |
| Recovery | An application-owned correction cursor keeps a checked candidate, failure observations and staged edits. Regression tests check progress, repeated bytes, interruption and reuse. Chrome exercised one failed behavior check and a successful repair with a scripted provider. |
| Delivery | Three scripted websites passed UI, preview and downloaded ZIP behavior checks. Three Qwen-generated sites passed independent browser checks on the exact delivered bytes in the enforcing local execution image. |
| Project learning | The existing memory store can record observed browser and CLI outcomes bound to the delivered source digest. The new CLI path has a regression guard. Learning-policy adoption remains separately reviewed. |

## Baseline on installed Qwen

The clean upstream revision used `qwen3.6:27b` with digest `sha256:fb512b7f3368cd3078cc3a0fcf6c31386f7db2c98e3d2b3a020f8a29b45974ec`.

| Existing smoke case | Observed outcome | Wall time | Model calls |
| --- | --- | ---: | ---: |
| Short chat | Verified | 5.675 s | 1 |
| Repository repair | Verified, including independent checks of adopted source | 33.101 s | 7 |
| Website | Verified in two widths on exact ZIP | 52.683 s | 4 |
| Expense app and search follow-up | Initial app passed, follow-up failed after a sandbox check with `budget_exhausted` | 129.975 s | 10 across two turns |

The initial Relay Next Qwen cohort verified 7 of its 20 tasks in that run. This included three model-generated websites. One row failed because the evaluator initially omitted semantic-classification receipts from provenance. That check was corrected and passed under Gemma in a separate run. Twelve Qwen rows reached `local_resources` during or after the host moved from nominal to fair thermal conditions. Ollama reported a roughly 34 GB resident process. The resource limit remained in effect. This run did not establish a paired performance delta against the four-task upstream smoke.

## Matched Gemma comparison

The comparison used `gemma4:12b` with digest `sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6`. Both arms used the same prompts, acceptance inputs, context, budgets and execution image. Relay Next ran the intent and continuation groups in separate sessions. All measured cases in this comparison started at nominal thermal state.

| Group | Upstream | Relay Next |
| --- | ---: | ---: |
| Intent, capability and safe blocking | 5/5 | 5/5 |
| Existing repository continuation | 0/5 | 3/5 in the context-fix replay |
| Claimed deliveries or reviewable candidates that failed independent grading | 1 | 0 in the paired subset |

The capability probe took 7.982 s on upstream and 2.525 s on Relay Next. The short conversation follow-up took 1.732 s and 3.468 s respectively, where Relay Next used four model calls to upstream's two. The results measure these cases and do not establish a system-wide latency improvement.

In the separate 20-task Gemma screen, the first run stopped admitting cases when another test instance briefly loaded a model. The three blocked builds and ten blocked repository cases were replayed after that instance stopped. Gemma passed the five intent cases and three of five repair cases. All five website designs failed before a broker check. The original continuation arm passed one of five and had two false successes. After wiring prior user requirements into repository decisions and review, the replay passed three of five with zero false successes. A later review guard incorrectly treated an unavailable cached route preview as a context limit. With required context routed through live admission, the three previously verified cases passed again. The two remaining cases failed with repository policy and scope errors.

## Browser and sandbox evidence

Implementation revision `d0ef1d3c5f4573b195e3dc81b5f6e58a46eac76b` passed 1,205 offline unit and integration checks with disposable PostgreSQL. The macOS commit hook passed 345 unit tests against that commit.

Chrome 158.0.8127.108 with Playwright CLI 0.1.25 exercised authenticated chat streaming, reconnect, cancellation, a Hebrew capability question, and three scripted website deliveries. The website replay checked both the private preview and exact downloaded ZIP at 390 and 1280 px. Those runs used reviewed site fixtures and scripted responses. The live cohort ran generated source only within the enforcing OCI path and independently graded behavior.

The development workbench ran Auto for both task routing and model selection on the bill splitter. It selected `gemma3:4b` for one call and `qwen3.6:27b` for four calls. The private preview and ZIP matched, and the independent OCI evaluator passed 18 assertions at phone and desktop widths. Run `05b32cc474704f9eb1aecda59758ef0d`, source digest `229435659ea79ded7d9162537b81f2d8943acb1f7cf069e07c4676dc67ad640a`. Open **Relay Next development → Auto-built bill splitter** in the local workbench to review the result.

## Open acceptance gates

The 18-of-20 target and equivalence to OpenHands remain open. OpenHands had local state directories, but no runnable installation was found for a matched isolated experiment. The architecture review referenced the official SDK's workspace and event interfaces. Relay continues to use its own scheduler, registered tools and revision-bound broker. [OpenHands Software Agent SDK](https://github.com/OpenHands/software-agent-sdk)

The remaining work includes a common native tool-calling loop across arbitrary projects and non-development strategies, persistent private runtime links for arbitrary generated backends, measured multi-agent and model-switch benefits, and regressions across a fresh evaluator-controlled cohort. The shared production database is outside these disposable checks.

The local development smoke used `http://127.0.0.1:18780/` with the native launcher and a separate private broker. It used its own SQLite state and one model slot. Start another local instance with the existing launcher and the documented broker settings. The upstream SHA is the local rollback reference. [Native launcher](../SINGLE_MACHINE.md) · [Broker setup](../ENGINEERING.md)
