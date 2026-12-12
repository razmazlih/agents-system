"""Derive independent checks for a prefilled browser checklist."""

import re


_SEEDED_CHECKLIST = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) (?:for|with) (?:a |an )?"
    r"(?:[a-z][a-z -]{0,39} )?(?:list|checklist)[.!]\s+"
    r"start with (?P<count>two|three|four|2|3|4|these) items:\s*(?P<items>[^.!?\n]{3,160})[.!]\s+"
    r"each item has a checkbox[.!]\s+"
    r"(?:show|display) the (?:exact )?number of items still (?:unpacked|unchecked|incomplete|remaining)[.!]"
    r"(?:\s+checking or unchecking any item (?:must |should )?update(?:s)? the (?:number|count) immediately[.!]?)?\s*",
    re.I,
)


def seeded_checklist_items(goal):
    match = _SEEDED_CHECKLIST.fullmatch(goal)
    if not match:
        return None
    items = re.split(r",\s*(?:and\s+)?|\s+and\s+", match["items"].strip(), flags=re.I)
    count = {"two": 2, "three": 3, "four": 4, "2": 2, "3": 3, "4": 4}.get(match["count"].lower(), len(items))
    if (not 2 <= count <= 4 or len(items) != count or len({item.casefold() for item in items}) != count
            or any(not re.fullmatch(r"[\w][\w' -]{0,39}", item) for item in items)):
        return None

    return items


def seeded_checklist_plan(goal):
    items = seeded_checklist_items(goal)
    if not items:
        return None
    count = len(items)
    result = "#remaining"
    actions = [["expect_text_exact", result, str(count)]]
    for index, item in enumerate(items, 1):
        control = f"#item-{index}"
        actions.extend([
            ["expect_text_exact", f"label[for='item-{index}']", item],
            ["expect_text_exact", f"input{control}[type='checkbox']:not(:checked)", ""],
            ["click_expect_change", control, result, str(count - index)],
            ["expect_text_exact", f"input{control}[type='checkbox']:checked", ""],
        ])
    actions.extend([
        ["click_expect_change", "#item-1", result, "1"],
        ["expect_text_exact", "input#item-1[type='checkbox']:not(:checked)", ""],
    ])
    return {
        "design": ("Use one independent, initially unchecked native checkbox per named item. "
                   "Use a label associated with its input. Display only the number in #remaining. "
                   "Derive that number from all unchecked inputs on each change."),
        "browser": {"actions": actions},
    }


def seeded_checklist_script(count):
    """Initialize and count the native controls from the page."""
    return f"""function initializeChecklist() {{
  const items = Array.from({{length: {count}}}, (_, index) =>
    document.getElementById(`item-${{index + 1}}`)
  );
  const remaining = document.getElementById("remaining");

  function updateRemaining() {{
    remaining.textContent = items.filter(item => !item.checked).length;
  }}

  for (const item of items) {{
    item.checked = false;
    item.addEventListener("change", updateRemaining);
  }}
  updateRemaining();
}}

if (document.readyState === "loading") {{
  document.addEventListener("DOMContentLoaded", initializeChecklist, {{once: true}});
}} else {{
  initializeChecklist();
}}
"""
