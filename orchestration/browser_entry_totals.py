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
_CATEGORIZED = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) for (?:a |an )?"
    r"(?P<title>[a-z][a-z -]{2,45})[.!]\s+"
    r"enter an? (?P<item>[a-z]{2,18}) (?:name|title) and a (?P<unit>price|cost),\s*"
    r"choose (?P<first>[a-z][a-z -]{1,24}?) or (?P<second>[a-z][a-z -]{1,24}?),\s*"
    r"and click (?P<button>[a-z]{2,16})[.!]\s+"
    r"(?:show|display) each (?P<listed>[a-z]{2,18}) with its (?P<shown>price|cost) "
    r"and (?:show|display) (?:a )?separate total for each category[.!]?\s*",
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
    categories: tuple[str, ...] = ()

    def browser_plan(self):
        if self.categories:
            return self.categorized_plan()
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

    def categorized_plan(self):
        actions = []
        totals = [0, 0]
        for index, (name, cents, category) in enumerate((
            ("First entry", 125, 1), ("Second entry", 320, 2), ("Third entry", 275, 1),
        ), 1):
            totals[category - 1] += cents
            row = f"#entries > li:nth-child({index})"
            actions.extend([
                ["fill", "#name", name],
                ["fill", "#amount", f"{cents // 100}.{cents % 100:02d}"],
                ["fill", "#category", str(category)],
                *([["expect_text_exact", "#save", self.button]] if index == 1 else []),
                ["click_expect_change", "#save", f"#total-{category}",
                 f"{totals[category - 1] // 100}.{totals[category - 1] % 100:02d}"],
                *([["expect_text_exact", row + " .entry-name", name]] if index > 1 else []),
                ["expect_text_exact", row + " .entry-amount", f"{cents // 100}.{cents % 100:02d}"],
            ])
        actions.extend([
            ["expect_text_exact", "#total-2", "3.20"],
            ["expect_text_exact", "#entries > li:nth-child(1) .entry-name", "First entry"],
        ])
        return {"design": "Append entries while accumulating exact prices independently for each selected category.",
                "browser": {"actions": actions}}

    def source(self):
        title, unit, button, total = map(escape, (self.title, self.unit, self.button, self.total))
        item_name = f"שם {self.item}" if self.hebrew else f"{self.item.capitalize()} name"
        language = 'lang="he" dir="rtl"' if self.hebrew else 'lang="en"'
        notice = ("יש להזין שם וכמות שלמה חיובית." if self.hebrew else "Enter a name and a positive whole amount.")
        category_field = ""
        counters = f'<p>{total} <output id="total" data-total="" aria-label="{total}">0</output></p>'
        if self.categories:
            options = "".join(f'<option value="{index}">{escape(label)}</option>'
                              for index, label in enumerate(self.categories, 1))
            category_field = ('<label>Category <select id="category" required>'
                              f'<option value="" disabled selected>Choose a category</option>{options}</select></label>')
            counters = "".join(
                f'<p>{escape(label)} total <output id="total-{index}" data-total="{index}" '
                f'aria-label="{escape(label)} total">0.00</output></p>'
                for index, label in enumerate(self.categories, 1)
            )
            notice = "Enter a name and a positive price with up to two decimal places, then choose a category."
        step = "0.01" if self.categories else "1"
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
      <label>{unit.capitalize()} <input id="amount" type="number" min="{step}" max="1000000" step="{step}" required></label>
      {category_field}
      <button id="save" type="button">{button}</button>
    </form>
    <p role="status"></p>
    {counters}
    <ul id="entries"></ul>
  </main>
</body>
</html>
""",
            "app.js": _SCRIPT,
            "app.css": ENTRY_FORM_STYLE + "li { display: flex; justify-content: space-between; gap: 1rem; }\nselect { font: inherit; padding: .5rem; }\n",
        }


def parse_entry_totals(goal):
    hebrew = _HEBREW.fullmatch(goal)
    match = hebrew or _ENGLISH.fullmatch(goal)
    if not match:
        categorized = _CATEGORIZED.fullmatch(goal)
        if not categorized:
            return None
        title, item, unit, button, first, second = (
            categorized[key] for key in ("title", "item", "unit", "button", "first", "second")
        )
        if (item.casefold() != categorized["listed"].casefold() or unit.casefold() != categorized["shown"].casefold()
                or first.casefold() == second.casefold()
                or re.search(r"\b(?:or|and|with|using)\b", first + " " + second + " " + title, re.I)):
            return None
        return EntryTotals(title.capitalize(), item.casefold(), unit.casefold(), button, "", False, (first, second))
    title, item, unit, button, total = (match[key] for key in ("title", "item", "unit", "button", "total"))
    unit = unit.casefold()
    if (item.casefold() != match["listed"].casefold() or unit != match["unit_list"].casefold()
            or not _UNITS.get(unit, set()).intersection(total.casefold().split())
            or re.search(r"\b(?:and|with|using|וייצוא|וגם)\b", title, re.I)):
        return None
    total = ("סך " if hebrew else "Total ") + total
    return EntryTotals(title.capitalize(), item.casefold(), unit, button, total, bool(hebrew))


_SCRIPT = r"""const form = document.querySelector("form");
const name = document.querySelector("#name");
const amount = document.querySelector("#amount");
const category = document.querySelector("#category");
const totals = new Map([...document.querySelectorAll("[data-total]")].map(output => [output.dataset.total, {output, sum: 0}]));
const entries = document.querySelector("#entries");
const notice = document.querySelector("[role=status]");
const save = document.querySelector("#save");

function readQuantity() {
  if (!category) return amount.valueAsNumber;
  const parts = /^(\d{1,7})(?:\.(\d{1,2}))?$/.exec(amount.value);
  if (!parts) return NaN;
  return Number(parts[1]) * 100 + Number((parts[2] || "").padEnd(2, "0"));
}

function formatQuantity(value) {
  if (!category) return String(value);
  return Math.floor(value / 100) + "." + String(value % 100).padStart(2, "0");
}

function addEntry() {
  const title = name.value.trim();
  const quantity = readQuantity();
  const target = totals.get(category?.value || "");
  const maximum = category ? 100000000 : 1000000;
  if (!title || !Number.isSafeInteger(quantity) || quantity < 1 || quantity > maximum || !target) {
    notice.textContent = document.querySelector("main").dataset.invalid;
    (!title ? name : !target ? category : amount).focus();
    return;
  }
  const next = target.sum + quantity;
  if (!Number.isSafeInteger(next)) return;
  const row = document.createElement("li");
  const label = document.createElement("span");
  label.className = "entry-name";
  label.dir = "auto";
  label.textContent = title;
  const value = document.createElement("span");
  value.className = "entry-amount";
  value.textContent = formatQuantity(quantity);
  row.append(label, value);
  if (category) {
    const group = document.createElement("span");
    group.textContent = category.selectedOptions[0].textContent;
    row.append(group);
  }
  entries.append(row);
  target.sum = next;
  target.output.textContent = formatQuantity(next);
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
