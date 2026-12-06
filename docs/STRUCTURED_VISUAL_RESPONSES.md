# Visual replies in chat

Ask Relay to compare data, draw a process, organize a work plan, or show a built-in scenario. For example, ask for a bar chart of completed tasks when the counts appear in the conversation. The reply should explain the result, its units and any limits in ordinary text first. A visualization may follow that text. To open a scenario, ask for the learning break-even, hardware payback, or Relay fallback simulator.

The numbers, labels and steps in a visual reply come from the reply itself. Check the explanation for their source and measurement conditions. The simulator shows an editable scenario with example assumptions. The chat layout keeps the explanation available if the visualization cannot be shown.

## Version 1 format

A finished assistant reply can have one final top-level `relay-visual` block with ordinary Markdown prose before it. The block uses a three-backtick opening and closing fence and contains one JSON object of at most 4,096 characters. The required common properties are `version` equal to `1`, `type`, and `title`.

| Type | Additional properties | Limits |
| --- | --- | --- |
| `bars` | `items` with `label` and numeric `value` | 1–8 items with nonnegative values |
| `kpi` | `items` with `label`, `value`, optional `detail` | 1–4 items |
| `table` | `columns` with labels and `rows` with cells in column order | 1–6 columns, 1–12 rows |
| `flow` | `steps` with `label` and optional `detail` | 1–8 steps |
| `calculator` | `calculator` identifier | `learning`, `hardware`, or `fallback` |

For a KPI or table cell, text, finite numbers, and `null` for missing data are allowed. Numeric values have a magnitude limit of 10¹². Labels and titles have a limit of 96 characters and details and text cells have a limit of 160 characters. Control and bidirectional override characters are rejected.

An example with illustrative values follows.

~~~markdown
In this example, A completed 3 tasks and B completed 0.

```relay-visual
{"version":1,"type":"bars","title":"Tasks completed","items":[{"label":"A","value":3},{"label":"B","value":0}]}
```
~~~

## Implementation and extension

- [Visual output instructions](../orchestration/visual_responses.py) apply to relevant final conversation replies within the existing inference call and budget.
- [Schema adapter](../frontend/visual-response-data.js) checks the terminal fence and the bounded allowlist before [dispatch](../frontend/visual-response.js) to the [shared visual components](../frontend/visualization.js). A new visualization type needs an explicit schema and renderer mapping plus fallback and denial coverage.
- The assistant reply stays plain text in storage. Invalid, incomplete and unsupported blocks use ordinary safe Markdown rendering. Streaming previews retain that rendering until the saved reply arrives. Receipt-backed web research uses its existing citation renderer.
- Labels and text values enter DOM text nodes. Relay controls tags, attributes, styles and callbacks. Routes and links stay outside of the visual schema. Calculator behavior and defaults come from [Relay's simulator module](../frontend/decision-simulators.js).

The browser flow uses synthetic saved replies and exercises the actual conversation renderer. Run `.venv/bin/python tests/browser/run.py --flow chat-markdown`. Use `--chat-visual-screenshot` to capture its Hebrew phone-width chart.
