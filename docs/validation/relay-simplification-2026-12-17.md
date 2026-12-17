# Relay engineering simplification · December 17, 2026

The starting revision was `7297ff2a10f95603b8869109313ea5159534bd18` on local and upstream main. The [baseline CI](https://github.com/razmazlih/agents-system/actions/runs/50027814250) passed unit, integration, browser, container and enforcing OCI. No pull requests were open at inspection. A detached development worktree had an uncommitted browser and engineering experiment. The candidate uses a separate worktree and keeps those changes outside the patch. The recent validation and timing work authored by Ben was kept outside this change. The code and scripted evaluations in this change were prepared by Codex.

## Changes and retained contracts

- Browser proposal arities now use the same compact-action fields as encoding and decoding. Each context still chooses its existing action allowlist. Raw JSON serialization matched on 19 schema variants.
- The browser host and sandbox driver share the private-input classification. The driver has one receipt path for ordinary and adjacent appearance checks. A replay of 16,000 synthetic action sequences matched the original receipts and browser-call order. Failed input privacy, skipped dependent actions and adjacent appearance diagnostics remain enforced.
- Focused engineering repair uses the same visible-anchor replacement path and local-context fallback handling across equivalent cases. Preserved the original error propagation for other provider failures. In a 37-test comparison, all 30 recorded generation requests matched in system text, prompt, generation limits and attempt order.
- Compiled engineering recipes share design normalization and source staging. Each still admits only its original request shape and revalidates the corresponding plan when reconstructing a checkpoint. The persisted source methods, retained checks, exact source inventory and form-state and FAQ-specific requirements remain in place.

The 33 browser modules account for 5,746 lines and 246,366 bytes. The recipe audit found active design, checkpoint or source paths and tests covering zero-model compilations. Compiled recipes already share the static shell. History ties retained interactions, visibility diagnostics and input privacy to concrete acceptance failures, including `2cc8512`, `bf641f3` and `9098ac9`. Those behaviors stay covered. The three similarly named reload helpers implement different checks for reuse eligibility, storage isolation and change after reload. Dependency resolution passed `pip check`. No dependency or recipe module was established as safely removable.

The v4 path already gives a bounded set of work actions and a draft-check proposal to the local model. The new shared paths simplify validation around that choice. A generalization or autonomy claim needs paired previously unseen tasks with an independently scored outcome. Increasing model calls or replacing exact checks and low-cost deterministic paths requires separate evidence. Broker scope, authorization, resource caps, frozen check contracts and verified publication remain the authority boundaries.

## Before and after

| Measurement | Baseline | Candidate |
|---|---:|---:|
| Tracked production source lines | 93,699 | 93,663 |
| Tracked orchestration lines | 22,835 | 22,802 |
| `engineering.py` lines | 6,219 | 6,186 |
| `engineering.py` bytes | 401,649 | 398,442 |
| Tracked test source lines | 70,740 | 70,740 |
| Documentation lines | 15,358 | 15,453 |
| Documentation probe source lines | 876 | 876 |
| Maintenance script lines | 20,141 | 20,141 |
| Python decision points in production | 26,874 | 26,866 |
| Python decision points in `engineering.py` | 3,155 | 3,147 |
| Focused implementation exception handlers | 13 | 8 |
| Exact eight-line token windows duplicated across files | 1 | 1 |

Line totals count physical lines in tracked source extensions, including comments and blank lines. The count separates every tests directory, maintenance scripts and documentation probes from production source. Documentation lines count tracked Markdown and reStructuredText. The Python AST decision count includes conditional branches, loops and branch-bearing comprehensions, exception handlers, match cases and short-circuit terms. The generated Chromium driver is a Python literal and is represented in source lines, outside this AST count. The exact-clone measure omits comments and blank lines and compares eight tokenized lines with at least 32 tokens across files. It exposes long exact duplication and misses the small variations in the four consolidated contracts. The remaining window is shared directory traversal in two different security boundaries.

## New scripted project journey

The Bench Template scenario used an authenticated operator, the Auto inbox submission path, a disposable HTTP server and Unix broker, and real Chromium with reviewed source fixtures. The first build created a project. After both services reopened against the same saved state, a new conversation amended it on the exact observed parent revision. The prior revision's renewed links served the same original bytes. Both revisions' Preview and extracted ZIP independently passed the behavioral assertions at 390 and 1280 px. Source and archive digests reconciled to broker evidence and matched between baseline and candidate for each turn. Foreign file and link reads returned 404. A stale-parent write returned 409.

| Scripted measurement | Baseline | Candidate |
|---|---:|---:|
| Verified build and continuation turns | 2/2 | 2/2 |
| Independent Chromium assertions, including original reopen | 56/56 | 56/56 |
| Initial turn through HTTP delivery parity | 1.311 s | 1.382 s |
| Follow-up through HTTP delivery parity | 3.133 s | 2.595 s |
| Model requests supplied by fixture | 6 | 6 |
| Scripted token totals (input + output) | 900 + 600 | 900 + 600 |

Timings are one local observation per revision on each turn. Fixture-supplied usage tests accounting and cannot estimate actual inference cost. The measurements do not establish a performance gain. The independent assertions score the produced bytes; the source and model responses in this lane were authored as fixtures.

## Installed-model comparison

The same first request and cross-chat amendment ran once per revision through native Ollama `qwen3.6:27b` at effective context 8,192. Both started cold and used manifest `sha256:fb512b7f3368cd3078cc3a0fcf6c31386f7db2c98e3d2b3a020f8a29b45974ec`. Broker checks ran in the same preinstalled networkless Linux ARM64 OCI image `sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b` under Docker Desktop. No external model route was configured. Independent Chromium checks ran on the exact delivered Preview and extracted ZIP. The candidate runtime was the detached snapshot `eeaeca065ef91cc519b0e75c5c03bfb588d2f47a`.

| Measured outcome | Baseline | Candidate |
|---|---:|---:|
| Verified real-model turns | 1/2 | 1/2 |
| Completed two-turn journeys | 0/1 | 0/1 |
| Initial independent Chromium assertions | 16/16 | 16/16 |
| Initial turn through HTTP delivery parity | 32.471 s | 27.844 s |
| Initial model calls / measured tokens | 4 / 2,298 | 4 / 2,424 |
| Follow-up server run time | 93.704 s | 70.255 s |
| Follow-up model calls / measured tokens | 9 / 12,072 | 7 / 9,898 |
| Follow-up terminal stop | `checks_failed/no_progress` | `checks_failed/repair_limit` |
| Follow-up candidate checks / repair attempts / strategy switches | 3 / 3 / 2 | 2 / 3 / 2 |

Both follow-up runs stopped before delivery. Different generated source and repair paths, one pair and the failed second turn limit the comparison. The observed times and usage are descriptive. Proposed strategy changes need a new matched cohort with different project types and a trusted evaluator, including the failed two-chat flow as a regression. Do not treat the scripted success as real-model completion.

## Candidate verification and restart point

The offline Linux ARM64 image ran the standard unit lane (753 cases) and PostgreSQL integration lane (1,563 cases) with no external network. Both returned VERIFIED with zero reused cases. On the Mac, the complete 753-case unit lane, 366 focused regressions and 25 JavaScript tests passed. The candidate also passed the tracked-input guard and Git whitespace checks. The pinned Linux test image lacked Playwright CLI, so Chromium ran separately with the repository's locked CLI on the Mac. Nineteen browser scenarios passed on the candidate there. Both baseline and candidate hit the same managed application timeout because private preview startup requires a non-root Linux broker with pidfds. That timeout stopped the application follow-up on the Mac. Both managed application turns passed in the isolated Linux browser, including real service restart and data persistence, editor and reader roles, and verified portable release archives. The laboratory scenario stopped at the same fixture CLI failure on both Mac checkouts and passed on isolated Linux. Across the two hosts all 22 browser scenarios passed, including the separate application follow-up. The native Mac full invocation retained its failed status.

Four targeted OCI browser cases passed with that image. They covered private input failure at one viewport, read-only checkbox observations, denial for ambiguous and ineligible controls, and rendered background checks.

The native macOS integration diagnostic on the baseline produced platform and loopback harness failures. The Linux PostgreSQL lane is the comparison for the candidate. Hosted CI and the complete rootless OCI suite have evidence for the starting revision; the candidate's OCI evidence is scoped to the local broker and the cases recorded here.

Local review commits `078b585` and `b1476a1` contain the same production file bytes as the tested snapshot. The report is a separate documentation commit. Review starts from these commits and the recorded real-model follow-up failures.
