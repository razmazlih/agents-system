"""Compile labeled numeric entries and verify their running total."""

from dataclasses import dataclass
from html import escape
import re

from .browser_saved_entries import ENTRY_FORM_STYLE


_HEBREW = re.compile(
    r"\s*(?:בנה|צור|תבנה) (?:אתר|אפליקציית ווב) אינטראקטיבי(?:ת)? למעקב (?:אחר|אחרי) "
    r"(?P<title>[א-ת ]{3,30})[.!]\s+"
    r"(?:הזן|הקלד) שם (?P<item>[א-ת]{2,15}) ומספר (?P<unit>[א-ת]{2,15}),? ולחץ על "
    r"(?P<button>[א-ת]{2,10})[.!]\s+"
    r"הצג ברשימה כל (?P<listed>[א-ת]{2,15}) וה(?P<unit_list>[א-ת]{2,15}) שהוזנו,? "
    r"והצג את סך (?P<total>[א-ת ]{3,30})[.!]?\s*"
)
_ENGLISH = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) (?:for tracking|to track) "
    r"(?P<title>[a-z][a-z -]{2,36})[.!]\s+"
    r"enter an? (?P<item>[a-z]{2,18}) (?:name|title) and (?:a |the )?(?:number of )?(?P<unit>[a-z]{2,18}),? "
    r"and click (?P<button>[a-z]{2,16})[.!]\s+"
    r"(?:show|display) each (?P<listed>[a-z]{2,18}) and (?:its|the entered) (?P<unit_list>[a-z]{2,18}) in (?:a|the) list,? "
    r"and (?:show|display) (?:the )?total (?P<total>[a-z ]{2,36})[.!]?\s*",
    re.I,
)
_UNITS = {
    "minutes": {"minutes"}, "hours": {"hours"}, "pages": {"pages"}, "points": {"points"},
    "דקות": {"דקות"}, "שעות": {"שעות"}, "עמודים": {"עמודי", "עמודים"}, "נקודות": {"נקודות"},
}


@dataclass(frozen=True)
class EntryTotals:
    title: str
    item: str
    unit: str
    button: str
    total: str
    hebrew: bool

    def browser_plan(self):
        names = ("רשומה ראשונה", "רשומה שנייה") if self.hebrew else ("First entry", "Second entry")
        quantities = (17, 24)
        actions = [["expect_text_exact", "#entries", ""], ["expect_text_exact", "#total", "0"]]
        running = 0

        def check_row(position, name, quantity):
            row = f"#entries > li:nth-child({position})"
            return [
                ["expect_text_exact", row + " .entry-name", name],
                ["expect_text_exact", row + " .entry-amount", str(quantity)],
            ]

        for position, (name, quantity) in enumerate(zip(names, quantities, strict=True), 1):
            running += quantity
            actions.extend([
                ["fill", "#name", name],
                ["fill", "#amount", str(quantity)],
                ["expect_text_exact", "#save", self.button],
                ["click_expect_change", "#save", "#total", str(running)],
                *check_row(position, name, quantity),
            ])
        actions.extend(check_row(1, names[0], quantities[0]))
        return {"design": "Append two labeled amounts and independently verify each row and their running sum.",
                "browser": {"actions": actions}}

    def source(self):
        title, unit, button, total = map(escape, (self.title, self.unit, self.button, self.total))
        item_name = f"שם {self.item}" if self.hebrew else f"{self.item.capitalize()} name"
        language = 'lang="he" dir="rtl"' if self.hebrew else 'lang="en"'
        notice = ("יש להזין שם וכמות שלמה חיובית." if self.hebrew else "Enter a name and a positive whole amount.")
        return {
            "index.html": f"""<!doctype html>
<html {language}>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <link rel="stylesheet" href="app.css">
  <script src="app.js" defer></script>
</head>
<body>
  <main data-invalid="{escape(notice)}">
    <h1>{title}</h1>
    <form>
      <label>{escape(item_name)} <input id="name" required maxlength="120" dir="auto"></label>
      <label>{unit.capitalize()} <input id="amount" type="number" min="1" max="1000000" step="1" required></label>
      <button id="save" type="button">{button}</button>
    </form>
    <p role="status"></p>
    <p id="total-label">{total} <output id="total" aria-label="{total}">0</output></p>
    <ul id="entries"></ul>
  </main>
</body>
</html>
""",
            "app.js": _SCRIPT,
            "app.css": ENTRY_FORM_STYLE + "li { display: flex; justify-content: space-between; gap: 1rem; }\n",
        }


def parse_entry_totals(goal):
    hebrew = _HEBREW.fullmatch(goal)
    match = hebrew or _ENGLISH.fullmatch(goal)
    if not match:
        return None
    title, item, unit, button, total = (match[key] for key in ("title", "item", "unit", "button", "total"))
    unit = unit.casefold()
    if (item.casefold() != match["listed"].casefold() or unit != match["unit_list"].casefold()
            or not _UNITS.get(unit, set()).intersection(total.casefold().split())
            or re.search(r"\b(?:and|with|using|וייצוא|וגם)\b", title, re.I)):
        return None
    total = ("סך " if hebrew else "Total ") + total
    return EntryTotals(title.capitalize(), item.casefold(), unit, button, total, bool(hebrew))


_SCRIPT = """const form = document.querySelector("form");
const name = document.querySelector("#name");
const amount = document.querySelector("#amount");
const total = document.querySelector("#total");
const entries = document.querySelector("#entries");
const notice = document.querySelector("[role=status]");
const save = document.querySelector("#save");
let sum = 0;

function addEntry() {
  const title = name.value.trim();
  const quantity = amount.valueAsNumber;
  if (!title || !Number.isSafeInteger(quantity) || quantity < 1 || quantity > 1000000) {
    notice.textContent = document.querySelector("main").dataset.invalid;
    (title ? amount : name).focus();
    return;
  }
  const next = sum + quantity;
  if (!Number.isSafeInteger(next)) return;
  const row = document.createElement("li");
  const label = document.createElement("span");
  label.className = "entry-name";
  label.dir = "auto";
  label.textContent = title;
  const value = document.createElement("span");
  value.className = "entry-amount";
  value.textContent = String(quantity);
  row.append(label, value);
  entries.append(row);
  sum = next;
  total.textContent = String(sum);
  notice.textContent = "";
  form.reset();
  name.focus();
}

save.addEventListener("click", addEntry);
form.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing && event.target.matches("input")) {
    event.preventDefault();
    addEntry();
  }
});
form.addEventListener("submit", event => event.preventDefault());
"""
