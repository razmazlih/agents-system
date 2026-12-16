# Local background learning

Relay can spend a project's authorized idle budget comparing strategies on the execution host. The workbench keeps project settings, study registration, progress and review history in its existing SQLite database. The private Laboratory keeps its own evaluation ledger and protected inputs. PostgreSQL credentials are unnecessary for local experiments.

## הפעלה ומעקב

לגישה מההפעלה המקומית בוחרים **הגדרות ← כניסה עם מפתח** ונכנסים עם מפתח מנהל. במסך **מעבדה ← למידה ברקע** מנהל יכול לראות את המכסה, שלב הניסוי והסיבה להמתנה. מנהל יכול גם לקרוא את מצב הפרויקט באמצעות `GET /api/projects/{project}/learning` ולעדכן את `enabled` ואת `daily_tokens` באמצעות `PATCH` לאותה כתובת. פרויקט חדש מתחיל עם למידה כבויה. בחרו מכסה המתאימה לחומרה ולשעות העבודה. כיבוי מאפשר להשאיר את תוצאות הניסוי לעיון. מדדו את זמן ההמתנה לשיחה כאשר הלמידה פעילה לפני הגדלת המכסה.

## Study and decision

After 30 seconds of foreground inactivity, the local scheduler checks model inventory, available memory, host load and current inference admission. A run needs a clean, identified checkout and a pinned local model with resource-aware context. The scheduler reserves the full unit budget before dispatch. A foreground arrival prevents another background unit from starting. The active case finishes and releases the shared slots. A model unit has an upper wall-clock limit of 60 seconds, with up to 12 seconds for the optional repair grade and bounded cleanup. A restart resumes from the stored receipts, charging uncertain attempts against the daily budget.

The scoped study pins one installed chat model. A saved selection, local manager/default route or eligible installed profile can supply it. Ordinary work can still use several role-bound models. For a paired comparison of two different installed model digests use the separate [model study](GENERAL_IMPROVEMENT.md).

Each registered comparison pins the baseline and candidate, execution revision, model identity, context and resource budget. Diagnostic tasks locate weaknesses. A full study has six diagnostic and six fixed reference pairs, 30 development pairs, 30 fresh pairs and six regression controls. The two confirmatory cohorts use disjoint draws. Regression controls, unanswered cases and security losses enter the decision. The grader keeps its expected values separate from the candidate. Two runs on this host provide repeatability for this host, model and workload. Assess a replacement machine and different weights independently.

An optional [isolated repair diagnostic](LEARNING_REPAIR.md) uses a preinstalled image and host-owned verifier. A project administrator can inspect and submit exploratory case descriptors under `/api/projects/{project}/learning/cases`. Validation checks the known verifier against independent positive and negative controls. Only approved, supported descriptors may influence the diagnostic cohort.

Keep failed trials and baseline-correct cases when reviewing the proposal. A project can register up to 24 studies, with the comparison threshold corrected for the catalogue. Daily token reservations are charged before dispatch, including an uncertain attempt. Use privately held representative tasks for the separate decision to apply a strategy to normal work. A reviewer authenticates the protected evidence and an administrator authorizes the pinned scope. Read the [runtime policy guide](RUNTIME_POLICY.md) for staging, approval, application and rollback. New code, tools and permissions follow the existing [Laboratory release](LAB.md) and [broker review](ENGINEERING.md) paths.

## Recovery and independent verification

The [runtime policy](RUNTIME_POLICY.md) needs a separate protected evaluation for each entry path. Explicit family and language labels can select a compatible strategy in Dynamic/Medium or in an already requested Auto/Deep graph. The local scheduler cannot grant approval. Cancelling and resuming an eligible request preserves its cumulative time budget.

The separate `lab model-study` command reproduces visible failures twice before proposing prompt or model-route changes. A truncated response is an incomplete observation, even when it looks correct. Check the `reproduce` checkpoint for measured calls, provider usage and error counts. A model-routing gain requires a changed digest on a winning case. [Retest the saved policy](GENERAL_IMPROVEMENT.md#retest-a-saved-candidate-on-new-requests) on a different dataset using `lab model-retest`. For a measured local retest, `paired_outcomes` records binary correctness before and after, lost checklist items and the change in flagged claims. An incorrect answer on both sides can still lose a criterion and block the policy. The receipt excludes answer text. If the overall deadline interrupts the experiment, `metrics` is null because the complete usage is unknown. These experiments have no runtime promotion path. [Mac development evidence](validation/relay-adaptive-mac-2026-12-16.md)

If model identity changes or the final inventory read times out after both retest arms have run, Relay retains their measured token counts, calls, latency and errors. It withholds the scores and comparison. A deadline inside evaluation leaves usage unknown.

The laboratory pins the rendered instructions, route table and source-reference recognizer in the reproduction checkpoint before running either comparison. A retest checks these bindings against both the report and the current implementation before inference. Historical reports without them remain readable but cannot establish exact replication. The study rejects repeated prompts across visible and heldout splits, including changes to whitespace, Unicode presentation and source labels alone. Text matching cannot establish semantic independence. Independent evaluation remains necessary.

Preserve the workbench database and workspace using the normal [backup procedure](../BACKUP_AND_RECOVERY.md). Old PostgreSQL experiments remain historical. The local scheduler has no consumer for the historical remote queue. Restoring a workbench generation with its restore marker holds background work and scoped approvals for administrator review. Run the [offline integration lane](../TESTING.md#offline-regression) with synthetic project state before qualifying a real installed model and measuring foreground admission.

[Dynamic evaluation workloads](DYNAMIC_EVALUATION.md) · [Single-host acceptance evidence](validation/single-host.md) · [Earlier distributed research receipt](validation/continuous-learning-2026-12-03.md)
