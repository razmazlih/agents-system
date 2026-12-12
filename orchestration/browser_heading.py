"""Build a browser witness for a server page with a literal heading."""

import re


_HEADING_REQUEST = re.compile(
    r'\s*(?:build|make|create)\s+an?\s+(?P<runtime>python|node(?:\.js)?)\s+'
    r'(?:(?:http|web)\s+)?server\s+that\s+(?:displays?|renders?|serves?)\s+'
    r'a\s+(?:web\s+)?page\s+with\s+(?:the|a)\s+heading\s+'
    r'(?:"(?P<quoted>[^"\r\n]{1,100})"|(?P<plain>[\w -]{1,100}?))'
    r'[.!]?(?:\s+Use only the Python standard library[.!]?)?\s*',
    re.I,
)


def server_heading_plan(goal):
    match = _HEADING_REQUEST.fullmatch(goal)
    if match is None:
        return None
    heading = match["quoted"] or match["plain"].strip()
    if not heading or match["plain"] and re.search(r"\b(?:and|with|plus|then)\b", heading, re.I):
        return None
    runtime = match["runtime"].casefold().split(".")[0]
    entry = "server.py" if runtime == "python" else "server.js"
    return {
        "design": "Serve a read-only HTML page with the exact requested text as its main heading.",
        "source_files": [entry],
        "single_file": True,
        "browser": {"server": runtime, "entry": entry, "actions": [["expect_text_exact", "h1", heading]]},
    }
