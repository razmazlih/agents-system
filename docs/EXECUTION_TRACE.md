# Execution trace

Open **Task desk**, choose a task and expand **Recorded activity** under an agent. In a conversation, expand **Execution plan** on the relevant turn, then expand a step's recorded activity. The task desk keeps its chronological execution log and role-gated history export.

These captures use a disposable local instance with Mock inference and a recorded project-memory search. [Desktop, Hebrew light](screenshots/task-trace-he.png) · [Mobile, Hebrew dark](screenshots/task-trace-mobile-he.png)

The task desk tree comes from persisted node events. The chat plan comes from the saved plan, with status from recorded node events and durable checkpoints. **Planned** and **Skipped** steps describe scheduling. Planned capability names describe what the step could use. A **Tool receipt** shows an invocation's tool name and recorded outcome. Tool inputs, outputs and retrieved note text stay out of the trace.

| Display | Source and interpretation |
| --- | --- |
| Selected route | The task engine records a route event for manager-only or delegated work. In chat, the saved plan records the chosen mode. Older task records can lack a route event. |
| Elapsed time | The recorded end minus the latest recorded start of the step. Both timestamps are required. For a parent phase this includes time spent waiting for delegates. |
| Steps that overlapped | The intervals overlap when the later start precedes the earlier end. Task desk compares siblings. Simultaneous model inference requires provider evidence. |
| Model call | The recorded model identifier and provider, attempt where present, usage and call latency. Estimated tokens carry `≈`. Zero remains visible. Mock calls carry a simulated label. |
| Report format check | The task engine records whether the report parsed against its expected shape. Answer-level verification for conversations remains in the saved verification section. |
| Retry requested | A recorded retry decision. Later step or model events show the subsequent attempt when available. |
| No end recorded | The loaded trace has a start event and no terminal event for the step while the parent task has ended. |

Task detail and events are bound to `/api/projects/{project}/history/{task_id}` and its `/events` path. The event route returns up to 200 ordered events per request and supports an `after` cursor. The task desk loads the first page and signals when it reaches the cap. An expanded step displays up to the last 24 events for that step within the loaded set. The legacy API and stored records continue to work.

To extend the display, add a public event summary to [execution-trace.js](../frontend/execution-trace.js) with the recorded node ID. Use allowlisted event fields and a bounded, keyboard-operable disclosure. The reusable [visual flow](../frontend/visualization.js) renders labels and values through text nodes.
