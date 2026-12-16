# Relay workbench

## Navigation map

Chat opens first for sessions with conversation access. The rail combines everyday project destinations, recent conversations and settings. Other screens expand the current group and keep a direct way back to the last chat. The compact drawer supports the same destinations. The directory and rail use the same route groups, labels and session capability checks.

| Area | Destinations and actions |
| --- | --- |
| Chat | Drafts, project selection, depth and execution mode, history, in-chat search, sources, progress, review, run details and available files |
| Project | Workspace, task desk, project tools, research and knowledge |
| Workflows | Work templates, scheduled workflows and skills |
| Learning & decisions | Intelligence overview, decision center, simulators and the laboratory |
| Management | Agents, integrations and host operations |
| Settings | Access level, appearance, language, local model status when available, resource settings and session controls |

### Everyday workflows

- Use **Alt + /** to open tool search. Arrow down moves to the first match. Enter opens a unique match. Escape returns to the launcher. In chat, **Ctrl + K** or **⌘ + K** focuses the loaded history when available.
- **In this chat** jumps to a prompt, source list, review request or delivery. Its search covers loaded messages. It does not expand history, open external links or renew a delivery. Load earlier messages to include them.
- Open the project picker in the composer to switch scope or go to code. Workspace puts the goal, recent activity and approval inbox first. Its shortcuts open the appropriate project tool. Switching between Files & Git, Terminal, Artifacts, Environment and Application keeps local output mounted until you leave that page.
- The task desk filters the current history page when it has at least five tasks. Polling keeps unchanged rows mounted. Agent search, the task draft, the chosen knowledge view, the workflow run filter and the selected project tool live in memory per project. Signing out clears them.
- Built-in public search in Auto shows the current host and cited results directly. The chat mounts a review panel only for a real pending action, such as reading an ungranted pasted link. A mixed search asks for a separate public question locally.
- Pending integration requests expose exact arguments before a decision. A completed research report keeps that information under **Original request and permissions**. Opening a report never grants permission.
- Overview separates recorded outcomes, coverage and estimates. Charts expose the underlying data. Tables announce sort order. Simulators show one editable scenario at a time, with assumptions and formulas available beside the result.

### Run evidence and delivery

For a supported [React/Vite workspace](DEVELOPMENT_ENVIRONMENTS.md#react-with-vite-and-typescript), open **Project tools → Development environment → Inspect environment**. **Type check** runs the registered compiler without building an archive. **Build** produces a ZIP. Conversation delivery exposes the compiled preview and project ZIP. When a retained delivery gets links after waiting for capacity, the chat reloads the run receipt to refresh the verification label and checks.

Live status comes from run events and receipts. Open **Model activity** for reported routes and **Thinking process** for the plan, execution details, usage and checks. A run ending, passing checks, having a review candidate and delivering a verified project are distinct outcomes. The delivery label uses explicit completion evidence. A retained link alone leaves verification unspecified. A simulated check remains labeled as such. ZIP, preview and file retrieval continue through the existing local broker and authorization paths.

## Scope and lifecycle

- The URL describes a known view, a valid project identifier, and an Intelligence tab or supported record identifier. Role restrictions still derive from the current session; the server still authorizes all reads and mutations. A disallowed view falls back with a notice. An unavailable conversation falls back to a new empty chat without dispatching anything. The login key, imported contents, and assumptions are not encoded in the URL.
- The canonical Mac pairing URL stays query-free. Existing non-exportable quick-login credentials remain usable for recognized routes on the exact trusted loopback origin.
- Overview writes no data. A same-period refresh can retain a labeled previous reading with its same scope. An access denial purges the cached receipt and local comparison state. A new scope or period does not display the prior reading. Aborted reads are discarded. Identical readings keep the same evidence DOM.
- Imported comparisons, assumptions, source and period filters live in a bounded in-memory map scoped to the signed-in project; reload drops the in-memory payloads. Signing out clears the map. The comparison can also be explicitly cleared. Neither import nor simulator changes call the server.
- The #18 schema checks, visual Markdown fallback, comparison eligibility, simulator formulas, and execution traces remain in their existing modules. Tests continue to distinguish reported execution from verified quality.

## UI implementation and verification

The [RABEN palette and controls](RABEN_BRAND.md) live in the frontend. Use `routes.js` for destinations, `icons.js` for line icons, `dom.js` for common elements and status feedback, and `tool-panels.js` for grouped navigation and disclosures. Keep project and session guards at entry points. A new execution engine can supply existing delivery fields without adding a browser-side verification rule.

Run `node --test tests/*.test.mjs` and the [locked browser harness](../TESTING.md#chat-interface) with `--flow all`. For targeted checks, use `--flow appearance`, `--flow chat`, `--flow chat-streaming`, `--flow platform` or `--flow intelligence`. The optional `--login-screenshot` captures the empty login form before fixture credentials are entered. With `--flow chat-research`, use `--approval-screenshot` for a one-time link review after revoking permission and `--approval-mobile-screenshot` for a search with multiple providers. Pending research shows the links or outbound search terms, destinations, read limits, expiry and decision effects. Expand the disclosure for the exact grant and request. The optional `review_scope` projection is for display only. Execution checks the original receipt.

The following screens use disposable projects and synthetic data in Chromium. They demonstrate interface behavior. Live inference, real-provider quality and autonomous application development require separate validation.

[Sign-in](screenshots/relay-login-he.png) · [New chat](screenshots/relay-workbench-he.png) · [Mobile composer](screenshots/relay-workbench-mobile-he.png) · [Tool directory](screenshots/work-tools-mobile-he.png) · [Workspace](workspace-he.png) · [Code](chat-code-he.png) · [Web approval](screenshots/relay-approval-he.png) · [Search review on mobile](screenshots/relay-approval-mobile-he.png) · [Research](research-he.png) · [Intelligence](screenshots/intelligence-en.png) · [Simulator](screenshots/decision-simulator-mobile-he.png)
