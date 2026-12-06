# Unified workbench — navigation and evidence checkpoint

This first review pass starts at main `54e8990b69883b56d6a1435830fee39674212f3d`. The workbench organization builds on the previously tested local prototype. Existing Docker enrollment logic, role policies, CSP and stored data are unchanged.

## Navigation map

| Area | Destinations and actions |
| --- | --- |
| Chat | Conversations, history and drafts, sources and research, execution plan, verification and visual replies. Completed code runs expose valid ZIP and preview links without expanding the plan; they are local broker links, not a new hosting mechanism. The separate research view remains reachable. |
| Work | Workspace and project, task desk (including task detail/approvals), project tools (code, files, applications and previews), knowledge, scheduled workflows, templates and skills. |
| Learning & decisions | The existing Intelligence overview, imported comparisons and three simulators, plus the laboratory when the user has access. Links lead to shared learning and policies without a second data source. |
| Management | Existing agents, integrations (including authorization workflows), operations, compute cluster (including learning and users) and shared Relay. |

The searchable Work tools directory remains a keyboard-accessible shortcut and uses the same destinations. The hosted server shows only its existing authorized views; it does not expose a local chat or ledger. On compact chat screens the area controls are in the drawer to keep the composer available.

## Scope and lifecycle

- The URL describes a known view, a valid project identifier, and an Intelligence tab or supported record identifier. Role restrictions still derive from the current session; the server still authorizes all reads and mutations. A disallowed view falls back with a notice. An unavailable conversation falls back to a new empty chat without dispatching anything. The login key, pairing secret, imported contents, and assumptions are not encoded in the URL.
- The canonical Mac pairing URL stays query-free. Existing non-exportable quick-login credentials remain usable for recognized routes on the exact trusted loopback origin.
- Overview writes no data. A same-period refresh can retain a labeled previous reading with its same scope. An access denial purges the cached receipt and local comparison state. A new scope or period does not display the prior reading. Aborted reads are discarded. Identical readings keep the same evidence DOM.
- Imported comparisons, assumptions, source and period filters live in a bounded in-memory map scoped to the signed-in project; reload drops the in-memory payloads. Signing out clears the map. The comparison can also be explicitly cleared. Neither import nor simulator changes call the server.
- Unknown or missing learning status does not imply readiness; the control needs a recognized status, reported enabled state, and policy generation. Missing model identity is shown as unreported. The existing paired denominator guard is unchanged.
- The #18 schema checks, visual Markdown fallback, comparison eligibility, simulator formulas, and execution traces remain in their existing modules. Tests continue to distinguish reported execution from verified quality.

## Follow-on work

The shell and stage stay mounted on full destination changes; route-specific chrome and view controllers are replaced and their lifetimes cleaned up. Intelligence tabs keep their parent view mounted. The existing per-view layouts and the server's polling/admission logic remain. Finish progressive consolidation of full-route shell lifecycle and domain layouts separately; confirm hosted worker controls with disposable PostgreSQL and target-device Safari before declaring the full brief complete. No new performance claim is made about inference or production traffic.

## Review and verification

Run the existing `chat`, `appearance`, `intelligence`, `cluster` and `control-plane` browser flows where their prerequisites are present, plus `node --test tests/routes.test.mjs tests/learning-control-state.test.mjs`. The `plan` browser flow checks that a completed fixture has a keyboard-accessible download link with the plan closed. A synthetic receipt validates presentation, not real model execution or ZIP generation. Check the separate Codex annotation change together before rollout without altering its CSP.
