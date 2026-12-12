"""Freeze independent removal and reload checks for explicitly scoped list briefs."""

from dataclasses import dataclass
from html import escape
import json
import re

from .browser_saved_entries import ENTRY_FORM_STYLE


_BRIEF = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) for (?:a |an )?"
    r"(?P<title>[a-z][a-z -]{1,39})[.!]\s+"
    r"start with no (?P<plural>[a-z]{3,20})[.!]\s+"
    r"(?:enter|type) an? (?P<item>[a-z]{2,19}) (?P<field>name|title) and click (?P<add>add|save)[.!]\s+"
    r"(?:show|display) the (?P=field) in the list and a (?P<remove>remove|delete) button "
    r"(?:beside|next to) each (?P=item)[.!]\s+"
    r"each (?P=remove) button (?:deletes|removes) only its own (?P=item)[.!]\s+"
    r"(?:keep|retain) the remaining (?P=plural) after (?:refreshing|reloading) the page[.!]?\s*",
    re.I,
)


@dataclass(frozen=True)
class RemovableEntries:
    title: str
    item: str
    field: str
    add: str
    remove: str

    def browser_plan(self):
        def row(position, suffix=""):
            return f"#entries > li:nth-child({position}){suffix}"

        first, middle, last = (f"{order} {self.item}" for order in ("Amber", "Maple", "Cobalt"))
        actions = [["expect_text_exact", "#entries", ""]]
        for index, value in enumerate((first, middle, last), 1):
            actions.extend([
                ["fill", "#name", value],
                *([["expect_text_exact", "#add", self.add]] if index == 1 else []),
                ["click_expect_change", "#add", row(index) + " .entry-name", value],
            ])
        remove = row(2) + " button.remove"
        survivor_first = row(1) + " .entry-name"
        survivor_last = row(2, ":last-child") + " .entry-name"
        actions.extend([
            ["expect_text_exact", remove, self.remove],
            ["click_expect_change", remove, survivor_last, last],
            ["expect_text_exact", survivor_first, first],
            ["navigate", "/"],
            ["expect_text_exact", survivor_first, first],
            ["expect_text_exact", survivor_last, last],
        ])
        return {
            "design": ("Use a text field #name and submit button #add. Render each entry as an li directly in "
                       "#entries with the name in .entry-name and a button.remove operating only on that row. "
                       "Persist the list after every add or removal, and load it before rendering on refresh."),
            "browser": {"actions": actions},
        }

    def source(self):
        title, item, field, caption = map(escape, (self.title, self.item, self.field, self.add))
        return {
            "index.html": f"""<!doctype html>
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
<h1>{title}</h1>
<label>{item.capitalize()} {field} <input id="name" required maxlength="120" dir="auto"></label>
<p><button id="add" type="button">{caption}</button></p>
<p id="notice" role="status"></p>
<ul id="entries"></ul>
</main>
</body>
</html>
""",
            "app.js": "const removeLabel = " + json.dumps(self.remove) + ";\n" + _SCRIPT,
            "app.css": ENTRY_FORM_STYLE,
        }


def parse_row_removal(goal):
    match = _BRIEF.fullmatch(goal)
    if not match or re.search(r"\b(?:with|using|and)\b", match["title"], re.I):
        return None
    item = match["item"].lower()
    plural = item[:-1] + "ies" if item.endswith("y") and item[-2] not in "aeiou" else item + "s"
    if match["plural"].lower() != plural:
        return None
    title = match["title"]
    return RemovableEntries(title[0].upper() + title[1:], item, match["field"].lower(), match["add"], match["remove"])


_SCRIPT = """const input = document.getElementById("name");
const add = document.getElementById("add");
const list = document.getElementById("entries");
const notice = document.getElementById("notice");
const key = "relay-removable-entries-v1";
let entries = [];

function render() {
  const rows = document.createDocumentFragment();
  for (const [index, title] of entries.entries()) {
    const row = document.createElement("li");
    const name = document.createElement("span");
    name.className = "entry-name";
    name.dir = "auto";
    name.textContent = title;
    const remove = document.createElement("button");
    remove.className = "remove";
    remove.type = "button";
    remove.textContent = removeLabel;
    remove.setAttribute("aria-label", removeLabel + " " + title);
    remove.addEventListener("click", () =>
      save(entries.filter((_, position) => position !== index))
    );
    row.append(name, " ", remove);
    rows.append(row);
  }
  list.replaceChildren(rows);
}

function save(updated) {
  try {
    localStorage.setItem(key, JSON.stringify(updated));
  } catch {
    notice.textContent = "Changes could not be saved in this browser.";
    return false;
  }
  entries = updated;
  notice.textContent = "";
  render();
  return true;
}

function append() {
  const title = input.value.trim();
  if (title && save([...entries, title])) {
    input.value = "";
    input.focus();
  }
}

try {
  const stored = JSON.parse(localStorage.getItem(key) ?? "[]");
  if (!Array.isArray(stored) || !stored.every(entry => typeof entry === "string")) {
    throw new TypeError("Invalid saved list");
  }
  entries = stored;
  add.addEventListener("click", append);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      append();
    }
  });
} catch {
  notice.textContent = "The saved list could not be loaded.";
  add.disabled = true;
}
render();
"""
