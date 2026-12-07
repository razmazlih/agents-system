# Unified workbench — navigation and evidence checkpoint

## Navigation map

| Area | Destinations and actions |
| --- | --- |
| Chat | Conversations, history and drafts, sources and research, execution plan, verification and visual replies. Completed code runs expose valid ZIP and preview links without expanding the plan; they are local broker links, not a new hosting mechanism. The separate research view remains reachable. |
| Work | Workspace and project, task desk (including task detail/approvals), project tools (code, files, applications and previews), knowledge, scheduled workflows, templates and skills. |
| Learning & decisions | The existing Intelligence overview, imported comparisons and three simulators, plus the laboratory when the user has access. |
| Management | Agents, integrations and operations on the execution host. |

The searchable Work tools directory remains a keyboard-accessible shortcut and uses the same destinations. On compact chat screens the area controls are in the drawer to keep the composer available.

## Scope and lifecycle

- The URL describes a known view, a valid project identifier, and an Intelligence tab or supported record identifier. Role restrictions still derive from the current session; the server still authorizes all reads and mutations. A disallowed view falls back with a notice. An unavailable conversation falls back to a new empty chat without dispatching anything. The login key, imported contents, and assumptions are not encoded in the URL.
- The canonical Mac pairing URL stays query-free. Existing non-exportable quick-login credentials remain usable for recognized routes on the exact trusted loopback origin.
- Overview writes no data. A same-period refresh can retain a labeled previous reading with its same scope. An access denial purges the cached receipt and local comparison state. A new scope or period does not display the prior reading. Aborted reads are discarded. Identical readings keep the same evidence DOM.
- Imported comparisons, assumptions, source and period filters live in a bounded in-memory map scoped to the signed-in project; reload drops the in-memory payloads. Signing out clears the map. The comparison can also be explicitly cleared. Neither import nor simulator changes call the server.
- The #18 schema checks, visual Markdown fallback, comparison eligibility, simulator formulas, and execution traces remain in their existing modules. Tests continue to distinguish reported execution from verified quality.

Run the chat, appearance, Intelligence and plan browser flows with the repository’s locked Chromium harness. [Browser commands](../TESTING.md#chat-interface)
