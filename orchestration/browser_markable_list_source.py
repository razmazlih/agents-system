"""Render a standalone list with one-way, per-item status changes."""

from html import escape


_SCRIPT = """const app = document.querySelector(".markable-list");
const input = document.querySelector("#item");
const add = document.querySelector("#add");
const items = document.querySelector("#items");
const count = document.querySelector("#packed-count");
const filterButtons = [...document.querySelectorAll("[data-filter]")];
const rows = [];
let marked = 0;
let onlyUnmarked = false;

function renderRows() {
  const visible = onlyUnmarked ? rows.filter(entry => !entry.marked) : rows;
  items.replaceChildren(...visible.map(entry => entry.row));
}

function renderCount() {
  count.textContent = String(filterButtons.length ? rows.length - marked : marked);
}

for (const button of filterButtons) {
  button.addEventListener("click", () => {
    onlyUnmarked = button.dataset.filter === "unmarked";
    for (const option of filterButtons) option.setAttribute("aria-pressed", String(option === button));
    renderRows();
  });
}

function appendItem() {
  const value = input.value.trim();
  if (!value || value.length > input.maxLength) {
    input.focus();
    return;
  }

  const row = document.createElement("li");
  const details = document.createElement("div");
  const name = document.createElement("span");
  const status = document.createElement("span");
  const mark = document.createElement("button");

  row.className = "item-row";
  details.className = "item-details";
  name.className = "item-name";
  name.id = "item-name-" + (rows.length + 1);
  name.dir = "auto";
  name.textContent = value;
  status.className = "item-status";
  status.dir = "auto";
  status.textContent = app.dataset.inactiveText;
  mark.className = "mark";
  mark.type = "button";
  mark.dir = "auto";
  mark.textContent = app.dataset.markLabel;
  mark.setAttribute("aria-describedby", name.id);
  mark.setAttribute("aria-pressed", "false");
  const entry = { row, marked: false };
  mark.addEventListener("click", () => {
    if (entry.marked) return;
    entry.marked = true;
    mark.setAttribute("aria-pressed", "true");
    status.textContent = app.dataset.activeText;
    marked += 1;
    renderCount();
    if (onlyUnmarked) {
      renderRows();
      filterButtons[1].focus();
    }
  });

  details.append(name, status);
  row.append(details, mark);
  rows.push(entry);
  items.append(row);
  renderCount();
  input.value = "";
  input.focus();
}

add.addEventListener("click", appendItem);
input.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing) {
    event.preventDefault();
    appendItem();
  }
});
"""

_STYLES = """:root {
  color-scheme: light dark;
  background: #f6f9ff;
  color: #071a3a;
  font: 1rem/1.5 system-ui, sans-serif;
}

body { margin: 0; }

.markable-list {
  --surface: #ffffff;
  --muted: #52627a;
  --border: #7b8ba5;
  --separator: #d9e3f2;
  --accent: #155eef;
  --accent-hover: #124ac2;
  --focus: #124ac2;
  --marked: #eaf2ff;
  box-sizing: border-box;
  inline-size: min(100%, 45rem);
  margin-inline: auto;
  padding: clamp(1rem, 5vw, 2.5rem);
  overflow-wrap: anywhere;
}

@media (prefers-color-scheme: dark) {
  :root {
    background: #071a3a;
    color: #f6f9ff;
  }

  .markable-list {
    --surface: #12213d;
    --muted: #b0c4e3;
    --border: #7b8ba5;
    --separator: #405475;
    --focus: #9dbbff;
    --marked: #193b73;
  }
}

.markable-list h1 {
  margin: 0 0 1.4rem;
  font-size: clamp(1.65rem, 4vw, 2.5rem);
  line-height: 1.15;
}

.markable-list label {
  display: block;
  margin-block-end: 0.4rem;
  font-weight: 650;
}

.markable-list .item-entry {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.6rem;
}

.markable-list input,
.markable-list button {
  box-sizing: border-box;
  min-block-size: 2.75rem;
  padding: 0.55rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--surface);
  color: inherit;
  font: inherit;
}

.markable-list input { min-inline-size: 0; }
.markable-list button {
  max-inline-size: 11rem;
  overflow-wrap: anywhere;
  font-weight: 650;
  cursor: pointer;
}

.markable-list #add {
  border-color: var(--accent);
  background: var(--accent);
  color: #ffffff;
}

.markable-list #add:hover { background: var(--accent-hover); }
.markable-list button:focus-visible,
.markable-list input:focus-visible {
  outline: 3px solid var(--focus);
  outline-offset: 2px;
}

.markable-list .item-count {
  display: flex;
  gap: 0.6rem;
  margin-block: 1.5rem 0;
  font-weight: 650;
}

.markable-list #packed-count { font-variant-numeric: tabular-nums; }

.markable-list #items {
  display: grid;
  gap: 0.65rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.markable-list #items:not(:empty) { margin-block-start: 0.75rem; }
.markable-list .item-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 0.75rem;
  padding: 0.8rem;
  border: 1px solid var(--separator);
  border-radius: 0.65rem;
  background: var(--surface);
}

.markable-list .item-name,
.markable-list .item-status { display: block; }
.markable-list .item-name { font-weight: 650; }
.markable-list .item-status { color: var(--muted); }
.markable-list .mark[aria-pressed="true"],
.markable-list .list-filters [aria-pressed="true"] { background: var(--marked); }
.markable-list .list-filters { display: flex; flex-wrap: wrap; gap: .5rem; }

@media (max-width: 25rem) {
  .markable-list .item-entry { grid-template-columns: 1fr; }
}
"""


def render_markable_list_source(title: str, item_label: str, add_label: str, mark_label: str,
                                inactive_text: str, active_text: str, counter_label: str, *,
                                filters: tuple[str, str] | None = None) -> dict[str, str]:
    """Keep display labels in markup and apply user input only as DOM text."""
    title = escape(title)
    controls = ""
    if filters:
        all_label, unmarked_label = map(escape, filters)
        controls = f"""
    <div class="list-filters" role="group" aria-label="Filter entries">
      <button id="show-all" type="button" data-filter="all" aria-pressed="true">{all_label}</button>
      <button id="show-unmarked" type="button" data-filter="unmarked" aria-pressed="false">{unmarked_label}</button>
    </div>"""
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <link rel="stylesheet" href="app.css">
  <script src="app.js" defer></script>
</head>
<body>
  <main class="markable-list" data-mark-label="{escape(mark_label)}"
        data-inactive-text="{escape(inactive_text)}" data-active-text="{escape(active_text)}">
    <h1 dir="auto">{title}</h1>
    <label for="item" dir="auto">{escape(item_label)}</label>
    <div class="item-entry">
      <input id="item" type="text" maxlength="120" autocomplete="off" dir="auto">
      <button id="add" type="button" dir="auto">{escape(add_label)}</button>
    </div>
    <p class="item-count">
      <span id="packed-count-label" dir="auto">{escape(counter_label)}</span>
      <output id="packed-count" aria-labelledby="packed-count-label">0</output>
    </p>{controls}
    <ul id="items" role="list" aria-live="polite" aria-relevant="additions"></ul>
  </main>
</body>
</html>
"""
    return {"index.html": page, "app.js": _SCRIPT, "app.css": _STYLES}
