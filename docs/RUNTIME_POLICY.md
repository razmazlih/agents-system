# Scoped runtime policy

A project starts with its configured strategy. A local research result can enter protected evaluation. An administrator stages an eligible proposal, inspects its exact scope and evidence, then approves its review digest to enable selection on matching work.

The executor supports Dynamic strategy settings for agent count, parallelism, independent review and replanning. The single-agent variant uses the same bounded Dynamic implementation used in the experiment. Raw model calls, fixed routing variants and artifact repair have research-only status for this policy path. Policies cannot change models, providers, software, tools, permissions or task limits.

## Evidence and eligibility

The policy service requires a reviewable or promoted study with repeatable gains on full development and fresh cohorts, observed Dynamic execution in both arms, complete answers, passing regression controls, and zero regressions and security losses. Adaptive studies additionally require the intact preregistration, the corrected decision rule, complete diagnostic and reference screens, and matching family and language observations in both confirmatory cohorts. Their hardware, model, revision and task limits must match the registered study.

The independent evaluator preregisters and scores a paired comparison on protected, representative real tasks for the exact execution scope. The evaluator keeps cases, answers, scoring rules and execution artifacts privately. The administrator authenticates the evaluator’s receipt separately and attests to its hashes, scope and counts. The policy service verifies the receipt’s shape, binding and thresholds. Administrator authentication is the trust boundary for the authenticity of the private evidence.

The protected comparison requires at least 30 complete pairs, at least 11 gains, and zero regressions, security losses or unanswered runs. The corrected two-sided exact McNemar probability must be less than 0.001. With zero discordant losses this requires `2 × comparisons / 2^gains < 0.001`. The evaluator declares the number of preregistered comparisons, including other candidates or scopes examined in the same family. One comparison needs 11 gains. Two need 12. A candidate execution receipt can be used once per project.

## Stage, approve or withdraw

Use the project administrator API at `/api/projects/{project}/learning/runtime-policies`. Workbench SQLite stores the proposal, state and review history.

| Request | Result |
| --- | --- |
| `POST` with `experiment_id`, `scope`, `evidence` | Stage a pending proposal bound to the measured baseline, candidate and current predecessor. |
| `GET` | Read the scope, evidence, policy ID, review digest, predecessor and state. |
| `POST /{id}/approve` | Approve the reviewed pending proposal after rechecking the study, evidence binding and predecessor. |
| `POST /{id}/revoke` | Withdraw an active, pending or superseded policy. Revoking the active policy returns new matching work to its configured default. |
| `POST /{id}/rollback` | Withdraw the active policy and restore its superseded predecessor, if one is eligible. A revoked predecessor stays withdrawn. |

A new route compares against the project’s configured default strategy. Its successor must compare against that route’s actual incumbent. A baseline from another route returns a conflict.

Each transition on a policy ID takes `{"review_digest":"<64 lowercase hex characters>"}`. Multiple scopes can be active within a project. Each scope has at most one active policy. Each project retains up to 48 proposals including withdrawn history.

| Staging field | Required value |
| --- | --- |
| `scope` | `path="conversation"` for Dynamic/Medium or `path="auto_deep_graph"` for an Auto/Deep workflow graph. Include reasoning `family` 1–10, `language` (`he` or `en`), `context_tokens`, `max_tokens`, `timeout_seconds`, and `hardware`. |
| `scope.hardware` | Exact `os`, `arch`, `cpu_cores`, `ram_mib`, `vram_mib` and `device_digest`. The digest identifies the observed hardware class, including CPU, thread and core counts, installed memory, unified memory and GPU inventory. It excludes available memory and device serial numbers. |
| `evidence` | `source="protected_real_tasks"`, five distinct SHA-256 commitments (`dataset_digest`, `evaluator_digest`, `preregistration_digest`, `baseline_digest`, `candidate_digest`), `binding_digest`, and integer counts `comparisons`, `pairs`, `gains`, `regressions`, `security_losses`, `unanswered`. |

For `binding_digest`, hash the UTF-8 representation of canonical JSON with sorted object keys, literal Unicode and no whitespace. The object has `version: 1`, the project ID in `project`, experiment ID in `experiment`, both versioned variants in `baseline` and `candidate`, and the requested `scope` extended with the study’s `revision`, `model` and `model_digest`. The reference function is `evidence_binding`. The binding prevents an attested result for one configuration from being presented as evidence for a different configuration. [Evidence binding and eligibility](../lab/learning/policies.py) · [Policy API](../backend/runtime_policy.py)

## Run and inspect

In the conversation composer, open Chat options. Choose Dynamic with Medium depth or Auto with Deep depth, without quoted replies. The selector below the depth slider offers active families and languages for that path. It starts on default planning. Changing path or adding a quote clears the choice. Sending an Auto request clears its tag for the next task. The server checks the full scope again at execution. The selector uses the read-only projection at `GET /api/projects/{project}/learning/strategies` with optional `?path=auto_deep_graph`.

Alternatively, submit a message through the ordinary conversation API for the matching project with `mode="dynamic"`, `strength="medium"`, `runtime_family` and `runtime_language`. Relay matches the model, hardware, checkout, context and per-task resource bounds. Inspect the run's saved policy decision and plan. An untagged request uses the configured strategy. On a marked workbench restore, previously active policies are held for administrator review. After rollback repeat the same request and inspect the selected predecessor or default. The API requires independent evidence and separate administrator approval before adopting a candidate.

[Mobile view of the Auto selector](screenshots/auto-strategy-mobile-en.png) · [Hebrew learning settings](screenshots/local-learning-mobile-he.png). The browser test supplies a synthetic family list to exercise the selector. This screenshot carries no approval.

### Auto workflow graphs

The ordinary message API also accepts explicit `runtime_family` and `runtime_language` with `mode="auto"`, `strength="deep"` and no quoted replies. The operator supplies both labels. Relay never infers them from the prompt, history, memory or a model.

An Auto proposal requires its own protected comparison on `auto_deep_graph` and administrator review. Run the complete Auto path under identical conditions in both arms, keeping its normal planner and comparing the incumbent graph settings with the proposed settings. Include routing failures and graph fallbacks in the preregistered sample. The local Dynamic study remains a prerequisite. Its scores alone cannot qualify Auto. The path enters the evidence binding, predecessor lookup and review digest. An existing Dynamic approval cannot activate an Auto route.

Auto must already request a workflow graph. The verified model must match an existing pin or be the sole confirmed installed chat model. Otherwise normal routing continues. Exact calculations, direct answers and special execution paths receive no graph policy.

The `runtime.policy` event identifies the selection and scope. Its `applied` flag records whether the plan uses the settings. A fixed Dynamic fallback keeps the approved worker cap. A fixed Auto fallback releases the policy pin, uses the configured cap and reports `applied=false`. It can resume under the default after withdrawal. A saved plan that used the settings must still match its active assignment at resume. Before any plan is saved, cancellation retains the explicit labels and the cumulative deadline. No strategy can reset elapsed time.

Relay rechecks the approval, clean revision, hardware scope and model digest before saving a governed plan, each node attempt, each successful checkpoint, replanning and final publication. The gateway rechecks approval after waiting for resources and before charging each new dispatch. Native dispatch also checks the pinned manifest. Withdrawal stops a pending dispatch even during a retry. It does not interrupt a model call already in flight. A governed answer appears in the final transcript after validation. Ordinary ungoverned replies continue to stream. Work that needs the withdrawn strategy cannot resume with a different assignment.

[Scripted conversation tests](../tests/test_runtime_policy.py) exercise selection, worker limits, fallback, cancellation and rollback. Measuring whether the strategy benefits ordinary tasks requires representative independent evaluation. [Verification](../TESTING.md) · [Study controls](CONTINUOUS_LEARNING.md)
