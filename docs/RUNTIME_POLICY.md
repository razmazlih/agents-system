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
| `scope` | `path="conversation"`, reasoning `family` 1–10, `language` (`he` or `en`), `context_tokens`, `max_tokens`, `timeout_seconds`, and `hardware`. |
| `scope.hardware` | Exact `os`, `arch`, `cpu_cores`, `ram_mib`, `vram_mib` and `device_digest`. The digest identifies the observed hardware class, including CPU, thread and core counts, installed memory, unified memory and GPU inventory. It excludes available memory and device serial numbers. |
| `evidence` | `source="protected_real_tasks"`, five distinct SHA-256 commitments (`dataset_digest`, `evaluator_digest`, `preregistration_digest`, `baseline_digest`, `candidate_digest`), `binding_digest`, and integer counts `comparisons`, `pairs`, `gains`, `regressions`, `security_losses`, `unanswered`. |

For `binding_digest`, hash the UTF-8 representation of canonical JSON with sorted object keys, literal Unicode and no whitespace. The object has `version: 1`, the project ID in `project`, experiment ID in `experiment`, both versioned variants in `baseline` and `candidate`, and the requested `scope` extended with the study’s `revision`, `model` and `model_digest`. The reference function is `evidence_binding`. The binding prevents an attested result for one configuration from being presented as evidence for a different configuration. [Evidence binding and eligibility](../lab/learning/policies.py) · [Policy API](../backend/runtime_policy.py)

## Run and inspect

In the conversation composer, choose Dynamic and Medium depth with no quoted replies. If the project has an active route, the approved-strategy selector offers its family and language. The server checks the full runtime scope when the new turn executes.

Alternatively, submit a message through the ordinary conversation API for the matching project with `mode="dynamic"`, `strength="medium"`, `runtime_family` and `runtime_language`. Relay matches the model, hardware, checkout, context and per-task resource bounds. Inspect the run's saved policy decision and plan. An untagged request uses the configured strategy. On a marked workbench restore, previously active policies are held for administrator review. After rollback repeat the same request and inspect the selected predecessor or default. The API requires independent evidence and separate administrator approval before adopting a candidate.

A fixture run can establish that selection reaches execution and rollback takes effect. Measuring whether the strategy benefits ordinary tasks requires representative independent evaluation. [Verification](../TESTING.md) · [Study controls](CONTINUOUS_LEARNING.md)
