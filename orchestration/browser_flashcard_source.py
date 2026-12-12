"""Render a standalone flashcard deck from trusted, validated card data."""

from html import escape
import json


_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{title}</title>
  <link rel="stylesheet" href="app.css">
  <script defer src="app.js"></script>
</head>
<body>
  <main class="deck">
    <header class="deck-heading">
      <h1 dir="auto">{title}</h1>
      <p id="card-position" class="position">1 of {count}</p>
    </header>
    <section class="card" aria-labelledby="card-side">
      <h2 id="card-side">Question</h2>
      <p id="card-text" dir="auto" aria-live="polite" aria-atomic="true">{first_question}</p>
    </section>
    <div class="controls" role="group" aria-label="Flashcard controls">
      <button id="previous" type="button" aria-label="Previous">Previous</button>
      <button id="flip" type="button" aria-label="Flip" aria-pressed="false">Flip</button>
      <button id="next" type="button" aria-label="Next">Next</button>
    </div>
  </main>
</body>
</html>
"""

_SCRIPT = """
const cardText = document.querySelector("#card-text");
const cardSide = document.querySelector("#card-side");
const cardPosition = document.querySelector("#card-position");
const flipButton = document.querySelector("#flip");
let index = 0;
let showingAnswer = false;

function showCard() {
  const [question, answer] = cards[index];
  cardText.textContent = showingAnswer ? answer : question;
  cardSide.textContent = showingAnswer ? "Answer" : "Question";
  cardPosition.textContent = `${index + 1} of ${cards.length}`;
  flipButton.setAttribute("aria-pressed", String(showingAnswer));
}

function moveCard(offset) {
  index = Math.max(0, Math.min(cards.length - 1, index + offset));
  showingAnswer = false;
  showCard();
}

flipButton.addEventListener("click", () => {
  showingAnswer = !showingAnswer;
  showCard();
});
document.querySelector("#previous").addEventListener("click", () => moveCard(-1));
document.querySelector("#next").addEventListener("click", () => moveCard(1));
"""

_STYLES = """
:root {
  color-scheme: light dark;
  --background: #f6f9ff;
  --surface: #fff;
  --text: #12213d;
  --heading: #071a3a;
  --secondary: #52627a;
  --border: #d9e3f2;
  --control-border: #7b8ba5;
  --control-hover: #eaf2ff;
  --primary: #155eef;
  --primary-hover: #124ac2;
  --focus: #124ac2;
}

@media (prefers-color-scheme: dark) {
  :root {
    --background: #071a3a;
    --surface: #12213d;
    --text: #f6f9ff;
    --heading: #fff;
    --secondary: #b5c4da;
    --border: #425574;
    --control-border: #7b8ba5;
    --control-hover: #253759;
    --focus: #13c8f3;
  }
}

* { box-sizing: border-box; }

body {
  margin: 0;
  min-height: 100vh;
  padding: clamp(1rem, 5vw, 4rem);
  display: grid;
  align-items: safe center;
  justify-items: center;
  background: var(--background);
  color: var(--text);
  font-family: system-ui, sans-serif;
}

.deck { width: min(100%, 40rem); }

.deck-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: .4rem 1rem;
  margin-block-end: 1rem;
}

h1 {
  margin: 0;
  color: var(--heading);
  font-size: clamp(1.5rem, 5vw, 2.25rem);
  overflow-wrap: anywhere;
}

.position {
  margin: 0;
  color: var(--secondary);
  font-size: .9rem;
  font-variant-numeric: tabular-nums;
}

.card {
  min-height: clamp(14rem, 45vh, 21rem);
  display: grid;
  align-content: center;
  gap: .75rem;
  padding: clamp(1.25rem, 5vw, 3rem);
  border: 1px solid var(--border);
  border-radius: 1rem;
  background: var(--surface);
  text-align: center;
}

.card h2 {
  margin: 0;
  color: var(--secondary);
  font-size: .9rem;
  font-weight: 600;
}

#card-text {
  margin: 0;
  font-size: clamp(1.2rem, 4vw, 1.75rem);
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.controls {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: .6rem;
  margin-block-start: .85rem;
}

button {
  min-height: 2.75rem;
  padding: .55rem .35rem;
  border: 1px solid var(--control-border);
  border-radius: .6rem;
  background: var(--surface);
  color: var(--text);
  cursor: pointer;
  font: 600 .9rem system-ui, sans-serif;
}

button:hover { background: var(--control-hover); }
button:focus-visible { outline: 3px solid var(--focus); outline-offset: 3px; }

#flip {
  border-color: var(--primary);
  background: var(--primary);
  color: #fff;
}

#flip:hover { background: var(--primary-hover); }
"""


def render_flashcard_source(title: str, cards: tuple[tuple[str, str], ...]) -> dict[str, str]:
    if not cards:
        raise ValueError("A flashcard deck needs at least one card")
    return {
        "index.html": _PAGE.format(title=escape(title), count=len(cards), first_question=escape(cards[0][0])),
        "app.js": "const cards = " + json.dumps(cards, ensure_ascii=False) + ";\n" + _SCRIPT,
        "app.css": _STYLES,
    }
