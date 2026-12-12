"""Compile a two-field list that retains entries across a browser reload."""

from dataclasses import dataclass
from html import escape
import re

from .browser_static import ENTRY_FORM_STYLE, static_page


_BRIEF = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) for (?:a )?"
    r"(?P<title>[a-z][a-z -]{2,40})[.!]\s+"
    r"(?:let me|let users|allow users to) (?:save|add) an? (?P<item>[a-z]{2,20}) name and its "
    r"(?P<detail>[a-z]{2,22}),? and show both together in the (?P<listed>[a-z]{2,20}) list[.!]\s+"
    r"(?:keep|retain) the saved (?P<plural>[a-z]{3,22}) after (?:refreshing|reloading) the page[.!]?\s*",
    re.I,
)


@dataclass(frozen=True)
class SavedEntries:
    title: str
    item: str
    detail: str

    def browser_plan(self):
        first, second = f"First {self.item}", f"Second {self.item}"
        detail_one, detail_two = f"Fresh {self.detail}", f"Prepared {self.detail}"

        def row(index, field):
            return f"#entries > li:nth-child({index}) .{field}"

        return {"design": "Save two independent entries, then verify both fields on reload.", "browser": {"actions": [
            ["expect_text_exact", "#entries", ""],
            ["fill", "#name", first], ["fill", "#detail", detail_one],
            ["click_expect_change", "#save", row(1, "entry-name"), first],
            ["expect_text_exact", row(1, "entry-detail"), detail_one],
            ["fill", "#name", second], ["fill", "#detail", detail_two],
            ["click_expect_change", "#save", row(2, "entry-name"), second],
            ["expect_text_exact", row(2, "entry-detail"), detail_two],
            ["navigate", "/"],
            ["expect_text_exact", row(1, "entry-name"), first],
            ["expect_text_exact", row(1, "entry-detail"), detail_one],
            ["expect_text_exact", row(2, "entry-name"), second],
            ["expect_text_exact", row(2, "entry-detail"), detail_two],
        ]}}

    def source(self):
        title, item, detail = map(escape, (self.title, self.item, self.detail))
        body = f"""  <main>
    <h1>{title}</h1>
    <form>
      <label>{item.capitalize()} name <input id="name" required maxlength="120" dir="auto"></label>
      <label>{detail.capitalize()} <textarea id="detail" required maxlength="1000" dir="auto"></textarea></label>
      <button id="save" type="button">Save {item}</button>
    </form>
    <p role="status"></p>
    <ul id="entries" aria-label="Saved entries"></ul>
  </main>"""
        return static_page(self.title, body, styles=ENTRY_FORM_STYLE, script=_SCRIPT)


def parse_saved_entries(goal):
    match = _BRIEF.fullmatch(goal)
    if not match:
        return None
    title, item, detail, listed, plural = (match[key] for key in ("title", "item", "detail", "listed", "plural"))
    item, detail = item.lower(), detail.lower()
    expected = item[:-1] + "ies" if item.endswith("y") and item[-2] not in "aeiou" else item + "s"
    if listed.lower() != item or plural.lower() != expected or re.search(r"\b(?:and|with|using)\b", title, re.I):
        return None
    return SavedEntries(title.capitalize(), item, detail)


_SCRIPT = """const form = document.querySelector("form");
const name = document.querySelector("#name");
const detail = document.querySelector("#detail");
const list = document.querySelector("#entries");
const notice = document.querySelector("[role=status]");
const save = document.querySelector("#save");
const key = "relay-saved-entries-v1";

function append(entry) {
  const row = document.createElement("li");
  for (const part of ["name", "detail"]) {
    const text = document.createElement(part === "name" ? "strong" : "p");
    text.className = "entry-" + part;
    text.dir = "auto";
    text.textContent = entry[part];
    row.append(text);
  }
  list.append(row);
}

let entries = [];
try {
  const stored = JSON.parse(localStorage.getItem(key) || "[]");
  if (!Array.isArray(stored) || !stored.every(entry =>
    entry && typeof entry.name === "string" && typeof entry.detail === "string")) {
    throw new TypeError("Invalid stored entries");
  }
  entries = stored;
  entries.forEach(append);
} catch {
  notice.textContent = "Saved entries could not be loaded.";
  save.disabled = true;
}

function saveEntry() {
  if (save.disabled) return;
  const entry = {name: name.value.trim(), detail: detail.value.trim()};
  if (!entry.name || !entry.detail) {
    notice.textContent = "Enter a name and the details.";
    (entry.name ? detail : name).focus();
    return;
  }
  const updated = [...entries, entry];
  try {
    localStorage.setItem(key, JSON.stringify(updated));
  } catch {
    notice.textContent = "This entry could not be saved in the browser.";
    return;
  }
  entries = updated;
  append(entry);
  notice.textContent = "";
  form.reset();
  name.focus();
}

save.addEventListener("click", saveEntry);
name.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing) {
    event.preventDefault();
    saveEntry();
  }
});
form.addEventListener("submit", event => event.preventDefault());
"""
