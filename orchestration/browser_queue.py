"""Build an explicitly declared in-memory first-in, first-out browser queue."""

from dataclasses import dataclass
from html import escape
import json
from pathlib import PurePosixPath
import re

from .browser_saved_entries import ENTRY_FORM_STYLE
from .source_actions import DECLARED_BROWSER_FILES


_ID = r"#[A-Za-z][\w-]*"
_QUEUE = re.compile(
    rf"\s*(?:we keep losing our place in the [a-z -]{{1,40}} queue[.]\s+"
    rf"i'd like something we can use today[.]\s+|"
    rf"(?:build|create|make) (?:an? )?(?:interactive )?(?:[a-z]+ )?queue(?: board)?[.]\s+)"
    rf"(?:enter|type) a (?P<item>[a-z]{{2,20}}) name in (?P<field>{_ID})[.]\s+"
    rf"clicking (?P<add>{_ID}) appends it as an li in (?P<entries>{_ID})[.]\s+"
    rf"clicking (?P<remove>{_ID}) removes the first (?P=item); "
    rf"(?P<count>{_ID}) shows the current queue length as an integer[.]\s+"
    rf"start with no (?P=item)s(?: and verify the add and finish interactions)?[.]\s+"
    rf"(?:use exactly|deliver a working private preview from) {DECLARED_BROWSER_FILES}"
    rf"(?:,? without packages or external assets)?[.]"
    rf"(?:\s*use desktop and mobile friendly layout[.])?"
    rf"(?:\s*all clicks must work without a form submission[.])?\s*", re.I,
)


@dataclass(frozen=True)
class QueueBrief:
    item: str
    field: str
    add: str
    remove: str
    entries: str
    count: str

    def browser_plan(self):
        samples = ("Install fixture", "Check measurements", "File notes")
        actions = [["expect_text_exact", self.entries, ""], ["expect_text_exact", self.count, "0"]]
        for number, sample in enumerate(samples, 1):
            actions.extend((
                ["fill", self.field, sample],
                ["click_expect_change", self.add, self.count, str(number)],
                ["expect_text_exact", (f"{self.entries} li:last-child" if number == 1 else
                                       f"{self.entries} > li:nth-child({number}):last-child"), sample],
            ))
        actions.extend((
            ["click_expect_change", self.remove, self.count, "2"],
            ["expect_text_exact", f"{self.entries} > li:first-child", samples[1]],
            ["expect_text_exact", f"{self.entries} > li:nth-child(2):last-child", samples[2]],
            ["click_expect_change", self.remove, self.count, "1"],
            ["expect_text_exact", f"{self.entries} > li:only-child", samples[2]],
            ["click_expect_change", self.remove, self.count, "0"],
            ["expect_text_exact", self.entries, ""],
            ["click", self.remove],
            ["expect_text_exact", self.count, "0"],
        ))
        return {"design": "Start empty, append new entries in order and finish the first entry. "
                          "Keep the displayed count equal to the queue length.",
                "browser": {"actions": actions}}

    def source(self, manifest):
        page_path = next(path for path in manifest if PurePosixPath(path).name == "index.html")
        style_path = next((path for path in manifest if path.endswith(".css")), None)
        script_path = next((path for path in manifest if path.endswith(".js")), None)
        style = (f'<link rel="stylesheet" href="{escape(PurePosixPath(style_path).name)}">' if style_path
                 else f"<style>\n{ENTRY_FORM_STYLE}</style>")
        selectors = json.dumps([self.field, self.add, self.remove, self.entries, self.count])
        script = "const selectors = " + selectors + ";\n" + _SCRIPT
        wiring = (f'<script defer src="{escape(PurePosixPath(script_path).name)}"></script>' if script_path
                  else f"<script>\n{script}</script>")
        html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{self.item.capitalize()} queue</title>
  {style}
</head>
<body>
  <main>
    <h1>{self.item.capitalize()} queue</h1>
    <label>{self.item.capitalize()} name <input id="{self.field[1:]}" maxlength="120" dir="auto"></label>
    <button type="button" id="{self.add[1:]}">Add {self.item}</button>
    <button type="button" id="{self.remove[1:]}">Finish first {self.item}</button>
    <p>Waiting <output id="{self.count[1:]}" aria-live="polite">0</output></p>
    <ol id="{self.entries[1:]}"></ol>
  </main>
  {wiring}
</body>
</html>
"""
        return {page_path: html, **({style_path: ENTRY_FORM_STYLE} if style_path else {}),
                **({script_path: script} if script_path else {})}


def parse_declared_queue(goal, controls=None, *, manifest=None):
    match = _QUEUE.fullmatch(goal)
    if not match or not manifest:
        return None
    paths = tuple(map(PurePosixPath, manifest))
    if (not any(path.name == "index.html" for path in paths)
            or len({path.parent for path in paths}) != 1 or len({path.suffix for path in paths}) != len(paths)
            or any(path.name != "index.html" and path.suffix not in {".js", ".css"} for path in paths)):
        return None
    ids = tuple(match[key] for key in ("field", "add", "remove", "entries", "count"))
    if len(set(ids)) != 5 or (controls and set(controls) != {match["add"], match["remove"]}):
        return None
    return QueueBrief(match["item"].lower(), *ids)


_SCRIPT = """
const [field, add, finish, list, count] = selectors.map(selector => document.querySelector(selector));

function updateCount() {
  count.textContent = String(list.childElementCount);
}

function enqueue() {
  const name = field.value.trim();
  if (!name) return;
  const entry = document.createElement("li");
  entry.textContent = name;
  list.append(entry);
  field.value = "";
  updateCount();
}

add.addEventListener("click", enqueue);
field.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.isComposing) enqueue();
});
finish.addEventListener("click", () => {
  list.firstElementChild?.remove();
  updateCount();
});
"""
