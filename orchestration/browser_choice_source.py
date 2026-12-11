"""Render standalone choice pages with a fixed set of options."""

from html import escape
import re


_SCRIPT = """const choices = document.querySelectorAll(".option button");
const summary = document.querySelector("#summary");
let selected = null;

for (const choice of choices) {
  choice.addEventListener("click", () => {
    selected?.setAttribute("aria-pressed", "false");
    choice.setAttribute("aria-pressed", "true");
    selected = choice;
    showChoice(choice);
  });
}
"""

_PRICE_SCRIPT = _SCRIPT + """
function showChoice(choice) {
  summary.textContent = `${choice.textContent} — ${choice.dataset.amount} per month`;
}
"""

_SWATCH_SCRIPT = _SCRIPT + """
const swatch = document.querySelector("#selected-swatch");

function showChoice(choice) {
  summary.textContent = choice.dataset.selection;
  swatch.style.backgroundColor = choice.dataset.color;
  swatch.hidden = false;
}
"""

_STYLES = """:root {
  color-scheme: light dark;
  --background: #f6f9ff;
  --surface: #ffffff;
  --text: #071a3a;
  --muted: #52627a;
  --border: #d9e3f2;
  --summary: #eaf2ff;
  --accent: #155eef;
  --focus: #124ac2;
  --on-accent: #ffffff;
}

@media (prefers-color-scheme: dark) {
  :root {
    --background: #071a3a;
    --surface: #12213d;
    --text: #f6f9ff;
    --muted: #b0c4e3;
    --border: #405475;
    --summary: #12213d;
    --focus: #9dbbff;
  }
}

* { box-sizing: border-box; }

body {
  margin: 0;
  background: var(--background);
  color: var(--text);
  font: 1rem/1.5 system-ui, sans-serif;
}

main {
  inline-size: min(100%, 48rem);
  margin-inline: auto;
  padding: clamp(1rem, 5vw, 2.5rem);
  overflow-wrap: anywhere;
}

h1 {
  margin: 0 0 1.5rem;
  font-size: clamp(1.65rem, 4vw, 2.5rem);
  line-height: 1.15;
}

.options {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 13rem), 1fr));
  gap: 0.75rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.option {
  min-inline-size: 0;
  padding: 0.9rem;
  border: 1px solid var(--border);
  border-radius: 0.8rem;
  background: var(--surface);
}

.option button {
  inline-size: 100%;
  min-block-size: 2.75rem;
  padding: 0.65rem 0.8rem;
  overflow-wrap: anywhere;
  border: 1px solid var(--border);
  border-radius: 0.45rem;
  background: var(--background);
  color: var(--text);
  font: inherit;
  font-weight: 650;
  text-align: start;
  cursor: pointer;
}

.option button:hover { border-color: var(--accent); }
.option button[aria-pressed="true"] {
  border-color: var(--accent);
  background: var(--accent);
  color: var(--on-accent);
}
.option button:focus-visible {
  outline: 3px solid var(--focus);
  outline-offset: 2px;
}

.option span {
  display: block;
  margin-block-start: 0.65rem;
  padding-inline: 0.8rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

#summary {
  display: block;
  margin-block-start: 1.25rem;
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 0.75rem;
  background: var(--summary);
  font-weight: 600;
}
"""

_SWATCH_STYLES = _STYLES + """
.selection {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin-block-start: 1.25rem;
  padding: 1rem;
  border: 1px solid var(--border);
  border-radius: 0.75rem;
  background: var(--summary);
}

.selection #summary {
  min-inline-size: 0;
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
}

#selected-swatch {
  flex: none;
  inline-size: 2rem;
  block-size: 2rem;
  border: 1px solid var(--muted);
  border-radius: 0.4rem;
  background-color: transparent;
}
"""


def _summary(empty):
    return f'<output id="summary" aria-live="polite" aria-atomic="true" dir="auto">{escape(empty)}</output>'


def _files(title, choices, result, script, styles):
    title = escape(title)
    items = "\n".join(choices)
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
  <main>
    <h1 dir="auto">{title}</h1>
    <ul class="options">
{items}
    </ul>
{result}
  </main>
</body>
</html>
"""
    return {"index.html": page, "app.js": script, "app.css": styles}


def render_choice_source(title: str, options: tuple[tuple[str, str], ...], empty: str) -> dict[str, str]:
    """Render monthly prices and report the selected option and amount."""
    choices = []
    for index, (label, amount) in enumerate(options, 1):
        label, amount = escape(label), escape(amount)
        choices.append(f"""      <li class="option">
        <button id="option-{index}" type="button" aria-pressed="false"
                aria-describedby="price-{index}" data-amount="{amount}" dir="auto">{label}</button>
        <span id="price-{index}" dir="auto">{amount} per month</span>
      </li>""")
    return _files(title, choices, "    " + _summary(empty), _PRICE_SCRIPT, _STYLES)


def render_swatch_source(title: str, options: tuple[tuple[str, str, str], ...], empty: str) -> dict[str, str]:
    """Render buttons that select a color and its accompanying text."""
    choices = []
    for index, (label, color, selection) in enumerate(options, 1):
        if not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise ValueError("A swatch color must be lowercase #rrggbb")
        choices.append(f"""      <li class="option">
        <button id="option-{index}" type="button" aria-pressed="false" dir="auto"
                data-color="{color}" data-selection="{escape(selection)}">{escape(label)}</button>
      </li>""")
    result = f"""    <div class="selection">
      <span id="selected-swatch" aria-hidden="true" hidden></span>
      {_summary(empty)}
    </div>"""
    return _files(title, choices, result, _SWATCH_SCRIPT, _SWATCH_STYLES)
