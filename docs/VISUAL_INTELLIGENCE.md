# Relay Visual Intelligence

From **Work tools → Intelligence center**, select a project in the workbench header. **Overview** shows a bounded snapshot of the project’s run ledger. Choose a source and a 7-, 30- or 90-day window. **Decision center** links to authorized evidence and accepts a documented comparison file. **Simulators** contains three editable scenarios. The hosted Coordinator exposes the decision tools and links to shared views. This deployment mode has no local workbench ledger.

בעברית, פתחו **כלי עבודה ← מרכז בקרה**. בחרו פרויקט בסרגל העליון, ואז מקור הרצות ותקופה. לחצו על **כיצד חושב השיעור** או **כיסוי המדידות** כדי לבדוק את המכנה ואת הנתונים החסרים. **מרכז החלטות** מאפשר לייבא השוואה מתועדת. **סימולטורים** מחשבים תחזית לפי ההנחות שהוזנו. לבדיקת תוצאות הערכה, מחשבים ומחקר פתחו את **מעבדה** או **מחשוב ולמידה**, לפי ההרשאות.

## Screens from the Chromium test environment

The captured screens use synthetic run rows, simulated chat output, evaluator controls or disposable PostgreSQL fixtures. They document how evidence appears in the UI.

![Intelligence overview in English on desktop with a synthetic project ledger](screenshots/intelligence-en.png)

| Screen | Capture |
| --- | --- |
| Intelligence overview | [Desktop, English, light](screenshots/intelligence-en.png) |
| Learning economics simulator | [Mobile, Hebrew, dark](screenshots/decision-simulator-mobile-he.png) |
| Dynamic evaluation | [Mobile, Hebrew](screenshots/dynamic-evidence-mobile-he.png) |
| Compute comparison | [Mobile, Hebrew](screenshots/compute-comparison-mobile-he.png) |
| Learning lifecycle and paired results | [Desktop, English, dark](screenshots/learning-lifecycle-en-dark.png) |
| Visual response in chat | [Mobile, Hebrew](screenshots/chat-visual-mobile-he.png) |
| Execution trace | [Trace guide and screenshots](EXECUTION_TRACE.md) |

## Evidence and calculations

| Surface | Source and denominator | Interpretation |
| --- | --- | --- |
| Operational overview | Existing local SQLite task and conversation-run ledgers via `GET /api/projects/{project}/insights?days=7\|30\|90`. Up to 100 rows per source and the latest 24 conversation threads. Each run row is counted once. | Completion = completed ÷ (completed + failed). Interrupted, cancelled and active counts are separate. This status records delivery, while correctness requires independent grading. UTC chart dates describe creation date and current recorded status. Gaps describe unsampled days. |
| Resource use and retries | Median available terminal elapsed time. Totals sum records with a reported token, USD or model-call value. Coverage shows reporting rows ÷ sampled rows. A conversation resume is an additional persisted dispatch on the original run. | Zero is a reported value. A dash means unavailable. Token and cost accounting may be estimated. The historical ledger lacks reliable per-run model, version and Mock provenance for comparison. A completed resumption gives a recorded outcome, with no counterfactual about recovery. |
| Failure causes | Allowlisted failure codes on failed conversation runs. Count coded outcomes against all failed runs. | The most common code is a diagnostic lead. Standalone task failures lack comparable structured codes in the overview. Inspect individual traces for details. |
| Diagnostic evidence | Administrator-only lab handoff, up to eight recent terminal workbench, conversation and automation records from the project. It is independent of the period filter. | Shows simulated, deterministic, reported local or external, and unattributed provenance. Signal denominators use the full diagnostic sample. A run can produce several signals. |
| Controlled evaluation | Administrator-only sanitized dynamic lab exports. Passes ÷ scored outcomes. Paired view uses only cases with a scored result in both runs and an exporter-confirmed matching protocol. | Controls and local-model runs have distinct labels and filters. The matched chart requires equal recorded limits. The table shows run IDs, version, budget, elapsed time, tokens and cost. The two-sided exact McNemar p-value describes matched discordant outcomes and is unadjusted for multiple comparisons. Matching host metadata covers OS, architecture and Python. |
| Shared learning | Coordinator project study and runtime policy receipts. Paired experiment pass counts, gains, regressions and held-out results are shown where recorded. | Synthetic evaluation, research selection, proposal, operator approval and active scope have distinct statuses. Distributed task details show the persisted applied flag when the Worker returned a runtime policy receipt. Adoption and measured impact in ordinary work are separate evidence requirements. |
| Compute | Authorized coordinator snapshot with up to 64 workers and 60 recent cluster-wide task records. Project task counts are the matching slice of that sample. Published local-model receipts are attributed per computer and model. | Active leases represent all projects on that worker. CPU load comes from the heartbeat’s one-minute average normalized by core count. Memory reflects reported inventory. A missing VRAM inventory appears as unavailable. No temperature, power or GPU-utilization metric is inferred. |
| External comparison | Versioned JSON declared by the operator. One protocol, grader, set of tools and frozen set of task IDs. | A least-cost result requires recorded, matchable full scored outcomes, equal documented limits, no reported overrun, a shared documented cost basis and complete costs for all quality-qualified alternatives. Budget conditions and per-metric coverage are displayed. The file remains in memory in the current view. |
| Simulations | Manually editable illustrative assumptions in USD. Formula details are in the interface. | Learning shows experiment cost, savings and ceiling-to-whole-tasks break-even. Hardware payback divides purchase cost by positive monthly net savings. Fallback charges for detected failures and false alarms and credits only detected failures recovered by the fallback, assuming original successes are retained. |

A change in workloads can move operational metrics even if Relay’s quality has stayed the same. Evaluate strategy changes against a frozen cohort, then look for transfer to new tasks before attributing the improvement to the strategy. Ordinary task outcomes, assessed against a stable grader and tied to policy revision and model identity, are the next missing link. Human intervention, cross-source cost per successful real task, comparable real-task regressions and hardware cost remain unmeasured in the overview.

## Importing a comparison

For official Relay–Codex evaluation, use the [paired qualification protocol](CODEX_COMPARISON.md). Import only a sanitized per-case projection of the independently graded primary runs. Keep the private evaluator bundles and answer keys in evaluator custody.

Upload one JSON file of up to 128 KiB. Use 2–8 alternatives with unique names and at most 256 unique task IDs. Use one result per arm and task. Put the receipt identifier in `reference`, a stable experiment identifier in `protocol`, and the grading identity/version in `grader`. Use opaque task identifiers. Acceptable evidence values are `recorded`, `fixture`, `synthetic`, `mock` and `estimate`. The four result statuses are `pass`, `fail`, `interrupted` and `blocked`. A missing result is unscored. Unknown measures or limits can be omitted or set to `null`. Document per-task limits as `seconds`, `tokens` and `costUSD`. Model and system versions are required. Set the shared `costBasis` to `metered` or `verified_incremental` only when both arms use that basis. Leave it unset for descriptive display when the basis cannot be confirmed.

```json
{
  "version": 1,
  "evidence": "fixture",
  "reference": "documentation-example",
  "protocol": "frozen-example-v1",
  "grader": "example-grader-v1",
  "tools": ["read"],
  "taskIds": ["case-01"],
  "arms": [
    {
      "name": "Relay fixture",
      "systemVersion": "example-revision",
      "modelVersion": "example-model",
      "strategy": "direct",
      "budget": {"seconds": 30, "tokens": 2048, "costUSD": 0.1},
      "results": [{"taskId": "case-01", "status": "pass", "seconds": 2, "tokens": 50, "costUSD": 0.01}]
    },
    {
      "name": "External fixture",
      "systemVersion": "external-example-revision",
      "modelVersion": "external-example-model",
      "strategy": "direct",
      "budget": {"seconds": 30, "tokens": 2048, "costUSD": 0.1},
      "results": [{"taskId": "case-01", "status": "blocked", "seconds": null, "tokens": null, "costUSD": null}]
    }
  ]
}
```

## Code map

- [Intelligence navigation, filters and overview](../frontend/intelligence.js) use the existing [project evidence endpoint](../backend/project_insights.py).
- [Shared visualization components](../frontend/visualization.js) and [styles](../frontend/visualization.css) provide text-only KPI, bars, flow, table and trend renderers. Tables are keyboard operable and expose sort state. Trends provide a tabular equivalent.
- [Comparison validation and cost selection](../frontend/decision-comparison.js) and [simulator formulas and controls](../frontend/decision-simulators.js) run locally in the browser.
- [Lab view](../frontend/dynamic-evaluation.js), [lab export](../lab/dynamic/dashboard.py) and [worker/learning visuals](../frontend/cluster-visuals.js) use the existing evidence stores. For separate deployments, update the web reader before exporting new optional paired metadata. Old exports remain readable.
- [Execution trace](EXECUTION_TRACE.md) and [structured visual chat replies](STRUCTURED_VISUAL_RESPONSES.md) consume bounded persisted data and use the same visualization primitives.

When adding a visual, select the existing renderer that fits the measurement. Provide a stated source, unit and denominator. Keep domain definitions upstream of the renderer. For user or model data use text-only fields and explicit shape and size limits. Extend browser cases with disposable fixtures and keep telemetry projections scoped to existing authorization.


## Validation and review

Upstream baseline `c54c62b` passed the dynamic-evaluation, cluster, chat Markdown and execution-plan browser flows. The feature passed 1,126 offline Python checks with disposable PostgreSQL and seventeen Node checks. Chromium 156 and Playwright CLI 0.1.25 exercised the Intelligence screen, the dynamic lab export, task and chat paths, shared compute and learning, and the hosted Coordinator. [Reproduction commands](../TESTING.md#visual-intelligence)

Code and visual review caught text coercion in optional sections, cramped RTL table headers, and a scope change that could be lost while the Coordinator refreshed. The fixes were exercised in Chromium. Release gates still include a real-model visual reply, installed Workers with representative workloads, and an independently graded comparison of ordinary tasks. No production database or active policy is needed to reproduce these interface checks.
