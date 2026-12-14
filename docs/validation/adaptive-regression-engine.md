# Adaptive Regression Engine · Cloud integration record

**Scope** · Codex authored the patch and ran these checks on 14 December 2026 in Codex Cloud. Relay has no new authority to edit policy, delete tests, approve or publish. The candidate is for independent review. There is no new model-quality or release claim.

**Starting point** · The initial clean Cloud checkout was `250f6626362ccd1d2beeb374e502fd20036cfd74`. A fresh GitHub fetch established `origin/main` at `a1916acac766f59102845024fd86215aea6c6d4f`. The dedicated branch is `codex/adaptive-regression-engine`. The [source comparison](adaptive-evaluation.md#scope-and-evidence) covers the six requested commits through `c4f01c72e3c7e6d27279d47be45090fbe0903ee6`. Only the evaluation changes and supporting inputs were taken. Neither the entire branch nor its execution changes were integrated.

## What changes in practice

Previously `scripts.test_offline` required a lane, a missing module assignment failed discovery, and developers manually chose subsets. Linux pre-commit validation, the installed post-commit hook, the hosted push and a PR merge could each exercise both offline lanes. [Main run 49265595726](https://github.com/razmazlih/agents-system/actions/runs/49265595726) had seven successful jobs, including an earlier push group. Additional named receipt commands overlap the offline inventory. For example, the candidate's repository fixture selects 9 cases, the app fixture 55, project skills 151 and the improvement lab 61. These are optional focused scopes, with distinct evidence purposes. They do not all run on every push.

Use [the development command](../../TESTING.md#adaptive-development-checks) while editing. The [module map](../../ARCHITECTURE.md#adaptive-development-validation) and [trust boundary](../../SECURITY.md#adaptive-verification) describe ownership. The planner works at test-method granularity for inventory and at module granularity for static reachability. A symbol or class match is a review lead. It is insufficient evidence that a behavioral contract is complete.

| Input or observation | Decision |
| --- | --- |
| Markdown or reStructuredText under docs or at root | Include the validation input control and detected document consumers. Repository instructions receive full checks. |
| Mapped Python change | Follow reverse import edges, relative imports, package initialization, literal resource paths and affected test modules. Include relevant indirect controls and previous nonpasses. |
| Known sensitive boundary, unknown input, removed file, unsupported type, unmapped change, missing baseline difference | Run both offline lanes. Fixtures, package locks, schemas, migrations, execution, routing and the selector itself fail toward wider coverage. |
| Test nonpass | Keep the initial result, execute remaining offline IDs once, block delivery. Cancellation, missing IDs, unavailable prerequisites or changing inputs stop the attempt. |
| Planner exception | Attempt full offline validation. Mark the delivery decision blocked. Discovery failure stops the run. |
| Explicit shadow | Predict before testing, observe all offline results and list missed nonpasses. Hosted lanes do this within their existing run and retain aggregate counts in the sanitized receipt. |
| Passing local run | Offer the candidate for independent gates. Browser, OCI, Compose, real-model and owner decisions remain independent. |

Mixed modules retain the original most-specific lane rule. New top-level unittest modules and component suites under `ops/*/tests` default to integration with disposable PostgreSQL. Existing OCI selectors take precedence. Unclassified mixed cases, stale assignments, failed imports, empty modules and duplicate IDs remain errors. New environment-specific tests need explicit assignment. Node and browser inputs are separately inventoried. Static analysis cannot reliably resolve arbitrary runtime loading, generated dispatch, hidden filesystem inputs or a changed external service. The full hook and required CI lanes intentionally remain authoritative.

## What evidence survives

- The local supervisor pins the comparison SHA, HEAD, tracked and nonignored new file bytes and modes, Python executable/version, distribution versions, SQLite, platform and a digest of the filtered runner environment. It rechecks the snapshot before saving results. A worker uses a fresh bytecode path and disposable database for integration. Concurrent edits or a moved comparison ref invalidate the run.
- The local `watch` session keeps successful observations only in memory. It excludes protected, integration, OCI, stateful and uncertain cases. The usual key includes exact HEAD and effective contents. A closed static unit dependency set can cross commits when the only content differences are unreferenced Markdown under docs. A new process has no reusable pass. A test, fixture, configuration, environment or policy change invalidates affected observations. Time limit is 15 minutes. This is a convenience for trusted local development. Arbitrary code running as the same user can compromise that user.
- `git rev-parse --git-path relay-regression.sqlite` locates aggregate runtime, run counts, failures, last tree and outcome. SQLite transactions serialize updates. History can add work, never authorize reuse. A broken store disables reuse. Preserve a corrupt file outside Git before starting an empty local history. Never reset the evaluator ledger this way.
- [Mac delivery](adaptive-delivery.md) binds operator signatures to a specific branch tip, image, reviewed policy and hour. Only matching non-main push tips can reuse. PR merge trees and every earlier SHA still run. Matching intermediate revisions avoid a redundant dependency installation. Changing the per-SHA execution policy requires owner approval.
- [Evaluation](adaptive-evaluation.md) distinguishes deterministic checks, smoke, model integration and fresh protected assessment. No model can veto a required software test. The ledger records failures and interrupted exposure. Internal diagnostics can be reviewed against fresh, complete observations with a 24-hour cutoff. The external evaluator still owns the private oracle and adoption decision.

## Observations

[Benchmark, methods and reproduction](adaptive-benchmark.md) · [Consolidation and mutation evidence](adaptive-lifecycle.md)

The original isolated 500 unit and 1,208 integration tests passed in 325.882 s combined on Python 3.12.14, Linux x86-64, PostgreSQL 17.12. The expensive integration lane took 315.311 s. The first-result time for a cold selection was worse than the original unit lane. Across three independent changes, the final replay ran 42 tests in 39.975 s total. An unchanged second request reused 19 eligible unit results in 0.373 s. These measurements are development costs on shared hardware. They are neither hosted billing data nor a projection of annual savings.

The held-out edits and supplementary sensor case exposed nine failing method observations across six faults. The shadow proposal included all nine. One narrow failure expanded from one case to all 20 and blocked delivery. The original and consolidated page-routing tests each caught all five additional mutations. No claim extends beyond these samples.

A real gap surfaced when discovering the standalone Inspector. Running `python -m unittest discover -s ops/run_inspector/tests` found one failed method with two language subtests among 45. The archive timeline projected `run.request` and `model.route` as unknown. The adapter now preserves the kind and still strips every payload field. The unchanged bilingual integration assertion and strengthened privacy control passed with all 45 tests. The ordinary integration lane now includes them. Existing archives, application data and live services were untouched.

The historical [source diagnostic](https://github.com/razmazlih/agents-system/blob/c4f01c72e3c7e6d27279d47be45090fbe0903ee6/docs/validation/adaptive-diagnostic-2026-12-14.md) reported 36 dispatches, 38,793 tokens, 254.066 request seconds and three verified successes from six tasks. Including failures, this was 12,931 tokens and 84.689 s per verified success. This change required zero live calls. No inference saving or improved model quality was measured.

### Pre-commit Cloud results

| Scope | Observation |
| --- | --- |
| Offline unit | 33.16 s for 530 methods with no failures or skips. The shadow plan selected all 530. |
| Offline integration | 324.845 s for 1,254 methods with disposable PostgreSQL and no failures or skips. The shadow plan selected all 1,254. |
| Node | 25 passed with `node --test tests/*.test.mjs`. |
| Browser | The first full scripted run failed at `chat-shell.js`, checkpoint `saved_failure` after 101.076 s. Both the chat shell and history passed a focused rerun. Require the full browser job on the recorded revision. |
| Container | Compose persistence and restore passed in 185.602 s with Docker 29.9.2 and Compose v2.40.3. The separate restart lifecycle passed in 46.251 s. Generation was scripted. |
| OCI | Blocked before execution of all 31 methods. The execution image built, but the local daemon lacked memory, swap, CPU quota and PID enforcement. Keep the independent hosted OCI gate. |
| Host | Validation input scan, archived scorecard, workflow syntax and CPU, GPU and vLLM dry runs passed. Service verification requires hosted systemd access. Local `systemd-analyze verify` lacked access to the system manager. |
| Delivery | The clean hook, hosted push and PR merge are later gates. Use their exact revision receipts. No change to repository trust or model evaluation thresholds. |

An earlier combined run of 1,784 methods had two failures in `RuntimeLifecycleTests`. They reproduced on the pristine base after local VFS image builds consumed most of the cgroup's memory as file cache. After releasing the temporary build layers both checks passed on both revisions without changes to resource admission, fixtures or thresholds. This is a host-sensitive observation. The initial failures remain part of the record.

The working-copy checks ran before the recorded commit. The integration measurement predates a final tightening of planning failure status and local evidence eligibility, plus CLI argument handling. A planner error now yields a blocked status even if the fallback suite passes. The clean clone hook rechecks both lanes on the complete commit. A successful comparison of a full plan has little power to assess narrowing. Use the separate fault replay for that question.

A disposable checkout of the expanded inventory selected and passed one validation input check for a new documentation page in 15.677 s. The explicit audit found 112 groups with overlapping assertions, no identical whole-method bodies, one mock-only watchdog control and zero unassessed cases. Retain that denial control. The candidate adds 12 modules under `scripts/regression`, including the isolated benchmark. Discovery plus graph computation is the main fixed cost. Periodically repeat the catalog experiment and examine first-result latency, memory and comparison misses before widening reuse. No per-test manifest maintenance or new package installation is needed.

## PR 49 review and correction

The measurements above apply to `e4e157bb4f2ad17c5d5002d59f8c95bd24882d0d`. Its [hosted push](https://github.com/razmazlih/agents-system/actions/runs/49277081680) passed all six applicable gates. The first clean hook reported an unidentified integration failure. Both the clean retry and hosted integration passed. Full clean Chromium also passed.

Independent review exposed a local selection gap outside the original fault sample. For a change to `ops/run_inspector/__main__.py`, the plan included three direct tests and missed six tests that invoke the CLI. The graph now resolves literal `-m` targets in list and tuple arguments, including helper functions. The same plan selected all nine relevant tests after the correction. A focused test failed before and passed after for a package, a nested namespace package and a standalone module. Dynamic command construction remains a limitation.

Keep full hosted checks. The optional Mac image does not explicitly install `strace`, now needed by two Inspector checks. Confirm tracing inside the restricted image before enabling its hook. For multi-turn internal diagnostics, verify attribution on the scored turn separately. The task-wide model call total alone cannot establish which turn used a model. These diagnostics have no release authority.

## Candidate checks and handoff

The original implementation has Git subtree `c6322aeaba9114536943dd2b19511e832fa95470` under `scripts/regression`. Resolve the reviewed correction and compare the whole branch against the recorded base. Keep clean-commit, branch push and merge-tree results distinct from the working-copy observations.

```sh
sha=$(git log -1 --format=%H -- docs/validation/adaptive-regression-engine.md)
base=a1916acac766f59102845024fd86215aea6c6d4f
git rev-parse "$sha" "$sha:scripts/regression"
git merge-base --is-ancestor "$base" "$sha"
git status --short
.venv/bin/python -m scripts.test_offline plan --base "$base" --output output/validation/plan.json
.venv/bin/python -m scripts.test_offline all --with-postgres
```

The candidate requires independent review of selection, grading, lifecycle, signing and CI changes. If any development feedback is suspect, use the last command directly. Keep hosted validation on every revision. To stop hosted comparison, omit `RELAY_REGRESSION_SHADOW` in a reviewed workflow change. Missing Mac trust already falls back to full hosted execution. Preserve all private reservations, failed receipts and operator records through rollback.

For an authorized Apple Silicon check use this exact `sha`, the pinned image and the [installed v2 check twice](adaptive-delivery.md#reproduction). A different policy requires hosted fallback. A fresh live model diagnostic or capability campaign is outside this infrastructure change. No modification to branch protection, permissions, secrets, trusted variables or production is required for hosted fallback.
