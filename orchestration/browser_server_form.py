"""Derive browser checks for explicit append forms backed by a local server."""

import re


_FORM = re.compile(
    r'\s*(?:build|create|make)\s+a\s+(?P<app>[a-z][a-z -]{1,31}?)\s+'
    r'(?:web app\s+)?(?:using|with)\s+a\s+(?P<runtime>python|node(?:\.js)?)\s+'
    r'(?:(?:http|web)\s+)?server[.!]\s+'
    r'(?:(?:visitors|users)\s+(?:can\s+)?)?(?:type|enter)\s+'
    r'(?P<name>(?:(?:their|a)\s+name\s+and\s+))?(?:a|their)\s+(?P<field>message|note),\s+'
    r'click\s+(?P<button>[a-z]{2,20}),\s+(?:and\s+)?(?:see|display|show)\s+'
    r'(?:the\s+)?(?:new\s+|saved\s+)?(?:entry|message|note)[.!]\s+'
    r'(?:the server must retain entries after the page reloads|'
    r'keep (?:it|the (?:entry|note|message)) visible after reload)[.!]?\s*',
    re.I,
)


def server_append_form_plan(goal):
    match = _FORM.fullmatch(goal)
    if not match or re.search(r"\b(?:and|with|plus|then)\b", match["app"], re.I):
        return None
    runtime = match["runtime"].casefold().split(".")[0]
    entry = "server.py" if runtime == "python" else "server.js"
    field = match["field"].casefold()
    button = match["button"]
    actions = [["expect_text_exact", "#entries", ""]]
    results = []
    for index, (name, message) in enumerate((("Zohar", "Morning delivery"), ("Alon", "Evening collection")), 1):
        if match["name"]:
            actions.append(["fill", "#name", name])
        actions.append(["fill", f"#{field}", message])
        actions.append(["expect_text_exact", "#submit", button])
        selector = f"#entries li:nth-child({index})"
        text = f"{name}: {message}" if match["name"] else message
        actions.append(["click_expect_change", "#submit", selector, text])
        results.append(["expect_text_exact", selector, text])
    fields = f'<input id="name" name="name"> and ' if match["name"] else ""
    fields += f'<input id="{field}" name="{field}">'
    server = (
        "Define entries = [] at module scope. Use BaseHTTPRequestHandler, ThreadingHTTPServer and parse_qs. "
        "Write the rendered HTML bytes with self.wfile.write."
        if runtime == "python" else
        "Declare const entries = [] outside the node:http request callback. Use URLSearchParams on the POST body. "
        "Both handlers must use that same module-scope array. Do not use browser storage APIs."
    )
    item_text = "Render each item as name, colon, space, then message." if match["name"] else (
        f"Render each item as the submitted {field}."
    )
    return {
        "design": (
            f'Render <form method="post" action="/"> with {fields} and '
            f'<button id="submit" type="submit">{button}</button>. '
            f"{server} Append form values to a server-side list without sorting and reply 303 Location: /. "
            'GET / renders the form and <ul id="entries">, initially empty, with one escaped li per entry. '
            f"{item_text} Use one file with inline HTML and standard library only. Do not seed any example data."
        ),
        "source_files": [entry],
        "single_file": True,
        "browser": {"server": runtime, "entry": entry, "actions": [*actions, ["navigate", "/"], *results]},
    }
