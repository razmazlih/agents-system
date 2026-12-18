# Validation backlog for phases 8–14

## Stabilization phases B–C · December 18

Phase B resource recovery is verified offline only (`test_hardware_resources`, `test_adaptive_gateway`); the offline suite's environmental failures (application 503s, missing Linux `strace`, macOS permission gates) reproduce on base `dc236fe` in a clean worktree and are not attributed to this branch. Phase C adds in-code enforcement in `backend/conversation_runs.py` that a completion status or textual completion claim without bound verified evidence fails the run (`verification_failed`) and retracts the preview; verified offline by 2 new `test_conversation_runs` tests (delivery without verification, forged verification, full-run misleading claim) and an offline suite whose failure set is identical to baseline `dc236fe`. Neither phase reran real-model, browser or independent acceptance gates; Phase F (installed model, qualified hardware, independent verification, operator approval) remains BLOCKED. Treat a misleading completion claim as a failed case in any future cohort.

The [selective integration record](validation/selective-integration-2026-12-17.md) records the pending adaptive runtime and primary research query acceptance gates.

## December 17 follow-up

The [pilot report](validation/relay-daily-2026-12-17.md) keeps the public regression distinct from two separate internal development cohorts (10/20 and 9/20 on different revisions). Keep the later scoped routing comparison separate from both. Preserve the original browser false success. A different draft in an incident replay cannot certify those bytes. Recheck both execution and evaluation under a protected handoff, including event bounds, localized controls, repeated actions at empty history, durable state and an already-correct parent. Keep the SQLite dynamic preview disagreement open until the check owners resolve it. No change here qualifies a runtime learning policy.

## Current acceptance boundary

The [December evidence](validation/relay-stabilization-2026-12-16.md) includes synthetic transport and browser controls, real local model runs and rejected candidates. Recheck project continuity with new tasks under separate custody. Preserve negative outcomes, verify the delivered archive and prior behavior outside the agent, exercise cancellation and loss of the retry receipt together, and treat a misleading claim of completion as a failed case. A separate evaluator must verify privacy, paired transfer and any future learned policy before broader use.

The [engineering evidence](validation/relay-engineering-evidence-2026-12-16.md) records the public 19/20 result separately from the failed local execution, repository, SQLite and research gates. Retain the original fixtures and assertions. Check a changed repository feature against an independent behavior probe, including a broken control that still passes its old tests. Require the exact adopted revision on screen before starting a managed service.

## Project continuity

Use the [two-chat protocol](validation/project-continuity-2026-12-16.md). Keep the original and changed behavior checks separate. A stale write, lost parent, missing browser replay, leaked message or inaccessible old source blocks qualification. The [React continuation diagnostics](validation/project-evidence-2026-12-16.md) exercise a locked framework and revised project decisions. Repeat on the frozen revision under independent custody, including fresh names, changes to the dependency set and an actual permission revocation mid-run. Direct access to user-selected host folders requires separate containment and revocation tests.

## Adaptive regression

Compare predictions with observed failures across hosted lanes. Track cold-start latency separately from total work. Reproduce [native receipt reuse](validation/adaptive-delivery.md) only after operator approval of the trusted installation. Keep independent merge-tree, enforced OCI and model claims distinct. [Restart point](validation/adaptive-regression-engine.md)

## Relay Next execution recovery

Qualify the feature revision with the pinned Gemma profile and unchanged external evaluator. Keep separate evidence for the final fixed cohort, the independent holdout, the browser workflow and the OCI policy checks. [Current evidence and inputs](validation/relay-execution-recovery-2026-12-10.md)

The [focused local page regression](validation/local-page-auto-2026-12-11.md) provides two target bindings and a false-success control. Independent acceptance still uses its own inputs and evaluator.

The [candidate recovery regression](validation/candidate-recovery-2026-12-13.md) proves duplicate suppression and verified recovery through the Auto API with controlled failures. Exercise the same transition on fresh, unscripted installed-model tasks before qualification. Review recurring private recovery summaries before registering synthetic learning cases.

## Software delivery through Auto chat

The authenticated API, scripted Chromium and CLI gates cover natural-language dispatch, failed-check repair, read-only retest, delivery and same-conversation continuation. Repeat with an identified installed local model and an enforcing broker, including independent checks on the exact downloaded artifacts. For a paired comparison, keep context, budgets and hardware constant and include a privately held task set. [Scope and reproducible command](validation/execution-first-chat.md)

## Website delivery through ordinary chat

The exact Hebrew shift request and two other synthetic websites passed with scripted local responses in Chromium. Qualify autonomous delivery through the same chat entry point with an installed model and an enforcing broker. Complete the Safari check on the unchanged shift ZIP from its successful run. [Replay and remaining prerequisites](validation/website-delivery-repair-2026-12-07.md)

## Native chat intelligence

- Repeat the [native chat comparison](INTELLIGENCE_EVALUATION.md) with an independently controlled holdout, including real research, code execution and project delivery receipts.
- Compare single and multiple workers with equal context, time and token ceilings. Compare selected and resident models separately from decision-engine changes.
- Measure cold starts and foreground/background contention on authorized local hardware before changing resident model selection or resource limits. Require exact-policy approval and a matched ordinary-chat benefit before adopting learned strategies more widely.
- The answer-quality follow-up improved the familiar cases and held 4/12 on the new blind set. Qualify strict output under repeated draws, investigate its terminal failure mode, and compare the added check against native reasoning where the installed model supports it. Start from the [paired answers and failures](INTELLIGENCE_FOLLOWUP_EVALUATION.md).
- The subsequent release's new 22-case screen tied the previous version. Retest newly held multi-turn corrections and ambiguity cases before publication. Evaluate multi-fact speed with counterbalanced warm runs and preserve baseline-correct answers. The reduced audit default lost four public successes. [Release evaluation](INTELLIGENCE_RELEASE_EVALUATION.md)

## Continuous Learning gates

| Capability | Status | Next observation |
|---|---|---|
| Independent paired studies | Installed-model qualification open | Pin the model digest, checkout, context and resource budget. Compare baseline and candidate on preregistered, independent development and fresh cohorts on the same host. Keep diagnostic and regression results. |
| Resource headroom | Target measurements open | Submit foreground work while a real study is active. Record wait time, in-flight model behavior, RAM/VRAM and restart recovery. |
| Scoped adoption | Protected quality gate open | Use a separate evaluator for representative real tasks, retain its private inputs, and require scoped administrator review. Check approval, matching conversation behavior and rollback. |

## Adaptive strategy gates

| Capability | State | Gate |
| --- | --- | --- |
| Graph compilation, durable execution and recovery | VERIFIED with scripted model transport | Run `tests.test_dynamic_workflow` and `tests.test_dynamic_conversation`. |
| Generalization and efficiency improvement | OPEN | Use preregistered paired development, fresh and regression queues on a pinned installed model. Require shared coverage and preserve fallback rates and all failed attempts. |
| Hardware qualification | OPEN | Repeat the matched, preregistered comparison on the target machine when model, context, engine or hardware changes. Single-host results support only their measured conditions. |

Dynamic Evaluation has a verified offline/browser workflow and scoped OCI and installed-model evidence. Open gates include an external unseen holdout, public HTTPS corroboration, real-model artifact acceptance and an authorized comparative run. Run output-contract improvement candidates on the same and a disjoint cohort before review. [Current receipts and blockers](validation/dynamic-evaluation-2026-12-03.md)


The coding replacement candidate requires independent outcomes on one pinned revision. Run the installed model through website, CRM and repository checks, prove delivery to the approved temporary GitHub branch, then run the blinded pilot and final paired cohort. Current Cloud runtime qualification is blocked by unavailable local inference and cgroup enforcement. The Codex CLI comparison also needs a permitted connection through its existing account. [Combined delivery checks](MODEL_EVALUATION.md#qualify-delivery-with-one-identified-local-model) · [Comparative criteria](CODEX_COMPARISON.md)

The public-research gate uses a separate evaluator, an installed identified local model and a working approved source transport. Preserve the initial failed runs and grade both revisions on the same dated questions. [Cohort criteria and run commands](../BENCHMARK_GUIDE.md#compare-public-source-questions-through-chat)

For the refreshed four-case gate run the [schema 3 qualification procedure](audits/2026-12-01-model-evidence/REPORT.md). Full-summary grading and malformed-result controls have offline coverage. Installed-model quality, enforcing OCI and attribution of a complete software repair remain open.

Start each phase with the gate for the capability being changed. Update the status when its stated observation changes. The [checkpoint](NEXT_ITERATION_STATUS.md) identifies the tested revisions and receipts. The [contract](NEXT_ITERATION_CONTRACT.md) defines the capability statuses and evidence handling. Previous results describe the machine, actor and workload that produced them. Several Phase 7 receipts lived in an ignored output directory. The tracked [Phase 7 report](PLATFORM_ACCEPTANCE.md) preserves their conclusions.

## Phase 14 exit gates

| Priority and status | Reproduce and decide |
|---|---|
| P0 · BLOCKED · enforcing execution environment | Run the immutable-image OCI gate on an unprivileged rootless broker with delegated cgroup v2 limits. Require positive sandbox jobs and denied privilege/network/path operations. |
| P0 · BLOCKED · autonomous delivery and inference | Run all installed-model challenges with a pinned local digest and zero external fallback. For CRM first run the [selected-profile readiness check](MODEL_EVALUATION.md#reproduce-a-managed-crm-acceptance-profile) in an approved Linux environment, including a qualifying independent guest on Apple Silicon, then retain both turns and the attempted run. Require independent app records, authorization, API, browser and repository checks. |
| P0 · OPEN · native Mac acceptance | Confirm native Ollama/Metal placement, unified-memory headroom under load, restart and recovery after host reboot, and restore from independent storage. If private access is enabled, check allowed and denied devices. Record RPO/RTO against operator targets. [Checklist](MAC_ACCEPTANCE.md) |
| P1 · BLOCKED · live research and remote GitHub writes | Re-run guarded public GETs when DNS/TLS access is available. Use a separate approved disposable test repository for a reviewed branch-based draft write. Reconcile an uncertain result without resending after either branch moves. |
| P1 · IMPLEMENTED_NOT_VERIFIED · current macOS compatibility | Review the native development instructions against the release. Any future hardware validation needs its own operator authorization. Phase 14 development and testing stayed in Codex Cloud. |
| P2 · IMPLEMENTED_NOT_VERIFIED · capacity planning | Establish p50/p95 and error budgets per workload on the target. Measure the SQLite single writer, two execution slots and bounded retrieval before changing limits. |

[Acceptance and replay commands](PHASE14_ACCEPTANCE.md) · [Model evaluation](MODEL_EVALUATION.md) · [Mac acceptance](MAC_ACCEPTANCE.md)

## Capability gates

### Phase 13 controlled improvement

| Capability | Status | Scope and next observation |
|---|---|---|
| Fitted workflow configuration | FAILED | Visible and original held-out scores improved, but the mandatory temporal-word case regressed. Preserve the veto. |
| Fitted specialist routing, release and rollback | VERIFIED | Confirm no case losses, exact stage approval, changed routing behavior and restored incumbent bytes. |
| Outcome collection, schedule, adaptive search, read-only dashboard and verified lessons | VERIFIED | Deterministic project and lab paths, private SQLite, scoped fixture integrations and actual Chromium. |
| Model-led prompt and routing quality, autonomous software candidate generation | BLOCKED | Requires approved local model identities and enforcing OCI for software evaluation. |
| Public metadata protocol | VERIFIED | Scoped transport fixtures exercise license, resource, release and platform reporting. Live sources require their own authorization. |
| Production-representative quality | IMPLEMENTED_NOT_VERIFIED | Evaluate a fresh protected cohort, real tasks and hardware with comparable measurements before proposing any production adoption. |

[Phase 13 guide](GENERAL_IMPROVEMENT.md) · [Results](NEXT_ITERATION_STATUS.md)

### Phase 12 skills, integrations and project intelligence

| Capability | Status | Evidence or outstanding measurement |
|---|---|---|
| Reviewed skills, scoped execution, proven workflow reuse and lifecycle controls | VERIFIED | Exercise actual HTTP/SQLite and Chromium. Require rejected unknown operations, stale/double activation, restricted roles and foreign receipts. Restore a prior version, keep old tests and execute derived work only following a new review. |
| Local cross-language retrieval and evidence history | VERIFIED | Score the frozen independent 16-query cohort, all original-language controls and unrelated queries. Recheck dirty source, edited evidence, opt-out and project boundaries. Record rank by direction, recall and latency. Two Hebrew-to-English cases miss the top three. |
| GitHub, MCP, web, API and monitoring protocols | VERIFIED | Use disposable transport fixtures. Require scoped destinations, redacted secrets, immutable review parameters and persistent handling of duplicate or ambiguous writes. The isolated browser profile has a separate OCI execution gate. |
| Recurring project changes, new issues, test-failure proposals and ongoing research | VERIFIED | Confirm exact project/integration bindings and budgets, held approvals on writes, restart behavior and redelivery suppression. Browser controls and private HTTP run against disposable state. Provider replies use fixtures. |
| Live GitHub/MCP/search/service behavior and real-model quality | BLOCKED | Requires operator authorization and a named nonproduction endpoint, scoped credentials where needed and a zero-spend allowance. The loopback model endpoint must have an approved installed model. Never use an operator account or substitute a model automatically. |
| Language coverage and production scale | IMPLEMENTED_NOT_VERIFIED | Measure a fresh independently held-out corpus and representative project history under concurrent work. Target latency, large histories and extended language coverage remain unqualified. |

[Phase checkpoint and receipts](NEXT_ITERATION_STATUS.md) · [Skill contract](PROJECT_SKILLS.md)

### Phase 11 managed applications

| Capability | Status | Evidence or next measurement |
|---|---|---|
| Private runtime, schemas, REST, authentication and release installation | VERIFIED | Real Cloud workers, independent SQLite and HTTP clients, public synthetic fixtures. Repeat exact-revision adoption, health, expiry, reader write denial, cross-project isolation, concurrent writes, interrupted migration and portable upgrade. |
| Hebrew responsive UI and follow-up on an approved application with scripted generation | VERIFIED | The equipment browser flow submits two prompts, reviews, adopts and restarts, and checks the original record IDs plus the new field. The separate preview checker captures desktop and mobile images in a private directory. |
| Autonomous CRM creation and subsequent priority feature | BLOCKED | The approved local model endpoint refused the requests. Rerun the independent two-turn CRM gate in Codex Cloud with the existing approved model installed, retain every attempt and grade the actually delivered revisions. [Commands](../TESTING.md) |
| Sustained load and target-host qualification | IMPLEMENTED_NOT_VERIFIED | Current limits permit six live private workers. Measure concurrent API latency, resource use, migration duration under contention and recovery at capacity on a representative authorized host. Source-based framework execution retains its separate Phase 10 OCI gate. |

See the [phase checkpoint](NEXT_ITERATION_STATUS.md) and [profile limits](MANAGED_APPLICATIONS.md).

### Phase 10 development environments

| Capability | Status | Gate |
|---|---|---|
| Profile detection, dependency policy, operator review and cache | VERIFIED | Run the offline and browser suites. Require denial of unsupported manifests, unsafe registry URLs, hash/size mismatches, stale source and missing permission. Verify recoverable acquisition and no cross-project grant. |
| Trusted acquisition on the public registry | VERIFIED | Fetch the exact Bottle 0.13.4 wheel through the explicitly selected Cloud registry proxy, compare digest and package metadata, then repeat acquisition without a second transfer. |
| Reproducible full-stack installation, build, test, lint and serving | BLOCKED | On an enforcing Codex Cloud engine, run two fresh rounds. Require both builds to return byte-identical downloadable ZIPs, actual installed-package checks and a browser-observed API result at both widths. [Runbook](../TESTING.md) |
| Expansion of the trusted adapter and package catalog | IMPLEMENTED_NOT_VERIFIED | The code-owned adapter and catalog extension points exist. Each new execution or acquisition profile needs its own approved registry, lock, integrity, deny-path and live reproducibility evidence. Current Node and TypeScript profiles cover supported dependency-free projects. |


### Phase 9 repository engineering

| Capability | Status | Evidence or next measurement |
|---|---|---|
| Iterative decisions and recovery using fixtures | VERIFIED | Exercise the real API, SQLite and Unix broker with deterministic decisions and command outcomes. Require observable failures, corrected candidates, preserved source on conflict, restart on the same run, and continuation from the approved revision. [Repository gate](REPOSITORY_ENGINEERING.md) |
| Revision-bound adoption and rollback | VERIFIED | Require exact administrator approval, rejected replay and stale revisions, and consistent source following forced process death partway through either operation. |
| Autonomous defect repair and coordinated feature | BLOCKED | Use the installed model and enforcing Cloud OCI gate in TESTING.md. Require real authored patches, unchanged public tests, full reviewed diffs, zero external spend and independent behavioral grading on every scenario. [Runbook](../TESTING.md) |
| Long-running representative work at target capacity | IMPLEMENTED_NOT_VERIFIED | Run an agreed multi-stage task on an enforcing Cloud host. Record wait and wall times, role calls and tokens, peak checkpoint and prompt sizes, repair attempts and a restart. Compare direct and reviewed strategies against the same independently graded outcomes before changing ceilings. |

### Carried forward

| Capability and scope | Status | Required observation and next check |
|---|---|---|
| Durable scheduling on native HTTP and SQLite | VERIFIED | Phase 8 pristine base. A timed run and signed synthetic event complete. A due occurrence survives process death, redelivery returns the original run ID and disabling dispatch returns 409. Repeat `scripts.accept_automations` without a model URL. |
| Native restore and schema rollback | VERIFIED | Phase 8 pristine base. Compare authenticated record digests before and after restore, reject the old key, keep automations held, migrate a schema-v5 copy and reopen a separate rollback copy under the old release. Repeat `scripts.accept_restore` below. |
| Task admission and trigger deduplication under bounded synthetic load | VERIFIED | The pristine-base ASGI pressure check admitted 6 of 24 tasks, rejected 18, deduplicated 32 triggers to one run, and drained the queue after one cancellation and five expected timeouts. Mock controlled provider latency. Target sustained capacity remains open. |
| Scoped roles, approvals, model routing, conversations, memory and tool adapters | VERIFIED | Unit and integration checks passed on disposable Cloud state. In particular, another project's records stay excluded, replay of a consumed approval is denied, and resume preserves completed checkpoints. Distinguish injected provider responses, HTTP serialization, process and SQLite tests in the receipt coverage. [Test inventory](../TESTING.md) |
| Bilingual browser workspace | VERIFIED | Phase 8 passed all five browser flows on disposable data, including Hebrew RTL, narrow English layout, conversation continuation, integration approval, memory and scheduled activity. The browser and Relay API are real. The model, integration responses and lab projection use fixtures. [Browser runner](../tests/browser/run.py) |
| Automated CI on a branch push | VERIFIED | A two-commit push exercised intermediate-revision unit and integration checks and the full branch-tip matrix. [Hosted receipts](validation/per-commit-2026-12-02.json) |
| Pull request CI for the per-commit workflow | IMPLEMENTED_NOT_VERIFIED | Record the jobs and merge-ref receipts on the next pull request using this revision. |
| Compose model limits, app replacement and restore | VERIFIED | The container tier checked default and overridden Compose model limits, preserved the task digest through replacement and recovery onto fresh storage, and verified the restored synthetic file over HTTP. Generation used Mock. Resource-limit assertions here inspect rendered configuration. |
| Immutable execution image, documents and lab candidate isolation | BLOCKED | The execution image built. Cloud's rootless Docker reported cgroup v2 with driver `none` and no memory, swap, CPU-quota or PID controller support. On a Cloud engine with enforced cgroup limits, run all three opt-in image cases with zero skips (PDF, DOCX, isolated retrieval). Run the pressure harness to observe timeout, output bound, cancellation, quota exhaustion and a succeeding clean job. |
| Managed repository defect rehearsal | BLOCKED | With that broker, rerun scenario B at the pinned pre-fix revision. The independent assertion must fail on the original, pass in the disposable worktree and leave the original intact. The harness imports a reviewer-authored fix. Autonomous defect diagnosis or patch authorship requires a separate run in which Relay generates the candidate. |
| Local model, end-to-end task answers | BLOCKED | Requires an installed, identified loopback model. Run the real-model gate on four public exact-answer cases. Require 4/4 completed and correct, positive model calls, zero uncertain calls and zero provider cost. Record the installed digest. This is a small task-engine regression cohort. |
| Autonomous static site and engineering continuation | BLOCKED | Requires a ready local model and the immutable broker image. Run static engineering, then scenario D. Check the downloaded artifact at both widths, retained decision and design checkpoint, unchanged run ID on resume, and workflow and solution records. Independent assertions grade the model's generated source. |
| Autonomous SQLite application with durable UI state | FAILED | Last scored run, Phase 7. Candidates exhausted the repair budget before passing the independent persistence check. On a qualified Cloud model and broker, rerun the unchanged SQLite sample. The delivered app must retain a created note after reload and pass both viewport checks. Keep the failed attempt in the record. |
| Cited research using a real model and approved public sources | BLOCKED | Requires a qualified local model and authorized public requests. Run scenario C with `--require-model`. Check citations for both source IDs, excerpt digests, exactly two independent hosts and persistence only in the requesting project. Search/GitHub are separate opt-ins. |
| Reviewed HTTP and MCP with a live account | BLOCKED | Requires a reviewed nonproduction service, scoped test credentials and approval of the exact action. Run one approved read, one scope denial and one replay denial. Confirm the authorized result externally and compare the redacted receipt. Any write needs separate operator authorization. [MCP runbook](MCP.md) |
| Historical embedding/lexical comparison on the existing four queries | FAILED | Phase 8's lexical and reranked runs each scored 0/4 cross-language recall@3 and 12/12 same-language top-1. Earlier Phase 4 Qwen 7B and 14B embedding runs reported the same scores. Compare a dedicated installed embedder with lexical on the same fixture, requiring actual hybrid retrieval, a gain in cross-language recall and zero losses on those 12 matches. Predeclare an independent representative cohort before changing defaults. [Recorded benchmark](../STATUS.md) |
| Reviewed lab improvement and stage/rollback | BLOCKED | Requires the immutable execution image and a pinned Git baseline. For the existing recipe, require a higher held-out count, zero case regressions, a reviewed patch, successful disposable stage/rollback and unchanged source. Before adoption, also rehearse reindex of pre-existing Hebrew notes on a copy and verify rollback. [Lab procedure](LAB.md) |
| Mac throughput, Metal, storage, private access and recovery | OPEN | Requires an authorized target and an agreed workload. Record CPU/GPU placement, failures, p95, throughput, peak resource use and owner-set thresholds. Verify allowed and denied device access, reboot and independent-media restore with historical digests. Record observed recovery time and backup age. [Mac acceptance](MAC_ACCEPTANCE.md) |

General-purpose dynamic application hosting, arbitrary self-improvement, unattended promotion and cross-project time-series alerting are outside the implemented acceptance surface. Assign a design, an operator-approved scope and a testable outcome before adding a gate. The single reviewed lab recipe and static preview each have their own narrower gates above.

## Reproduce an open gate

Use the reviewed checkout, its locked Python environment, disposable state and a new owner-only output directory in Codex Cloud. `PY` denotes the checkout's Python. Set `image` to an installed immutable execution image ID, `model` and `embedding_model` to their respective installed names, and `local_v1` and `local_embed` to approved loopback endpoints. The fixed four-case real-model gate uses the installed `qwen2.5:7b` on port 11434. Run each command only when its prerequisites are present. The three acceptance scripts that require historical commits also require those Git objects. Low-level harness output may include private text and generated artifacts. Retain the allowlisted receipt or a reviewed aggregate summary.

```sh
umask 077
PY=.venv/bin/python
results=$(mktemp -d)
"$PY" -m scripts.accept_automations --output "$results/scheduling"
"$PY" -m scripts.accept_restore --output "$results/restore" \
  --from-revision b2edecf079ebaea69496ccbb5760e1b3ec5a63d6
"$PY" -m scripts.validation_evidence container --output "$results/compose.json"
"$PY" -m scripts.validation_evidence oci --image "$image" --output "$results/oci.json"
"$PY" -m scripts.accept_pressure --image "$image" --output "$results/pressure.json"
"$PY" -m scripts.accept_repository --image "$image" --output "$results/repo" \
  --base 6c9e873195c3b39426d99aaabf43c346de698454
"$PY" -m scripts.accept_lab --image "$image" --output "$results/lab" \
  --base a5ff3a6baa11295cae1bdbc3987f6412380697bf
```

For the following model gates, first confirm the approved model already exists locally. Record its digest, quantization, context settings and provider version. The fixture below uses the existing public cases. Private held-out labels belong with the evaluator, outside Git, CI artifacts, candidate source and model inputs.

```sh
"$PY" -m scripts.validation_evidence real-model --run-local-model --output "$results/tasks.json"
"$PY" -m scripts.accept_engineering --sample static --image "$image" \
  --model "$model" --model-url "$local_v1" --output "$results/engineering-static"
"$PY" -m scripts.accept_engineering --sample sqlite --image "$image" \
  --model "$model" --model-url "$local_v1" --output "$results/engineering-sqlite"
"$PY" -m scripts.accept_memory --image "$image" --model "$model" \
  --model-url "$local_v1" --embed-url "$local_embed" --output "$results/continuation"
"$PY" -m scripts.benchmark_memory --model "$embedding_model" --url "$local_embed" \
  --require-hybrid --output "$results/retrieval.json"
# Requires explicit authorization for the two fixed public requests.
"$PY" -m scripts.accept_research --require-model --model "$model" \
  --model-url "$local_v1" --image "$image" --output "$results/research"
```

## Scalability work ordered by dependency

| Boundary in the implementation | Next measurement before changing it |
|---|---|
| Process-owned admission, cancellation and SQLite writes | On the target, measure queue wait, admitted/rejected counts, p95 and database contention at 1, 2 and 4 concurrent submissions. Kill and resume one disposable instance and check for duplicate side effects. Additional workers need a durable ownership and recovery design first. [Capacity](../orchestration/capacity.py) · [SQLite store](../memory/store.py) |
| Bounded memory index | The project store caps records at 400 and content at 8 MiB. Search considers up to 384 chunks and at most 64 cold vectors per query. Measure recall@3 and p95 near those bounds with cold and warm caches, including old, relevant documents. [Knowledge store](../memory/knowledge.py) · [Hybrid retrieval](../memory/hybrid.py) |
| Broker capacity, copying and expiring verification tickets | Time queue wait, snapshot transfer, sandbox start and cleanup independently near the 256-file / 4 MiB snapshot limits. Confirm a cancelled caller frees its slot only after cleanup and a lost ticket requires fresh verification. [Sandbox limits](../execution/sandbox.py) · [Broker](../execution/broker.py) |
| Scheduler history, replay and telemetry | Exercise 32 definitions per project and the 200-terminal-run retention boundary. Record lag, missing or duplicate receipts, deduplication under restart and free disk. Current usage views report bounded recent history. Define the retention window and storage budget before building longitudinal analytics. [Automation state](../automation/state.py) · [Workspace architecture](../ARCHITECTURE.md) |
| Cost of delegation and evidence portability | Repeat direct and delegated runs on an identical reviewed cohort with model digest, tokens, exact/anchor scores, failures and latency. Historical Phase 7 totals were 13/16 vs. 12/16 anchors in 18.936 s vs. 126.117 s. Check a separate representative workload before changing routing or expanding the recipe catalog. [Phase 7 comparison](PLATFORM_ACCEPTANCE.md) |

Revisit these measurements at each handoff that changes the corresponding boundary. A new phase may use a verified infrastructure capability while its independent model-quality or target-host gate stays open.
