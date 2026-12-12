"""Assemble standalone pages from trusted recipe markup, CSS and JavaScript."""

from html import escape
from pathlib import PurePosixPath


def supported_manifest(manifest, *, require_index=True):
    """Check sibling assets. Some parsers accept partial lists before the entry is bound."""
    if not manifest:
        return False
    paths = tuple(map(PurePosixPath, manifest))
    return ((not require_index or any(path.name == "index.html" for path in paths))
            and len({path.parent for path in paths}) == 1
            and len({path.suffix for path in paths}) == len(paths)
            and all(path.name == "index.html" or path.suffix in {".css", ".js"} for path in paths))


def static_page(title, body, *, styles, script=None, manifest=None, hebrew=False,
                explicit_ltr=False, color_scheme=False, script_at_end=False):
    """Escape the title and filenames. Recipes escape data inside their own body markup."""
    if manifest is None:
        paths = {".html": "index.html", ".css": "app.css"}
        if script is not None:
            paths[".js"] = "app.js"
        order = (".html", ".js", ".css")
    else:
        if not supported_manifest(manifest):
            raise ValueError("Expected index.html and optional sibling CSS and JS files")
        paths = {PurePosixPath(path).suffix: path for path in manifest}
        # The repair prompt sees edits in insertion order. Preserve the declared
        # queue/division and converter layouts regardless of the request's order.
        order = (".html", ".css", ".js") if script_at_end else (".css", ".js", ".html")
    head = ['<meta charset="utf-8">', '<meta name="viewport" content="width=device-width, initial-scale=1">']
    if color_scheme:
        head.append('<meta name="color-scheme" content="light dark">')
    head.append(f"<title>{escape(title)}</title>")
    if ".css" in paths:
        name = escape(PurePosixPath(paths[".css"]).name)
        head.append(f'<link rel="stylesheet" href="{name}">')
    else:
        head.append(f"<style>\n{styles}</style>")
    if ".js" in paths:
        name = escape(PurePosixPath(paths[".js"]).name)
        if script_at_end:
            body += f'\n  <script defer src="{name}"></script>'
        else:
            head.append(f'<script src="{name}" defer></script>')
    elif script is not None:
        body += f"\n  <script>\n{script}</script>"

    language = 'lang="he" dir="rtl"' if hebrew else 'lang="en"'
    if explicit_ltr and not hebrew:
        language += ' dir="ltr"'
    metadata = "\n  ".join(head)
    page = f"""<!doctype html>
<html {language}>
<head>
  {metadata}
</head>
<body>
{body}
</body>
</html>
"""
    contents = {".html": page, ".css": styles, ".js": script}
    return {paths[suffix]: contents[suffix] for suffix in order if suffix in paths}


ENTRY_FORM_STYLE = """:root { color-scheme: light dark; background: #f6f9ff; color: #071a3a; font: 1rem/1.5 system-ui; }
body { margin: 0; padding: 1.25rem; }
main { max-inline-size: 36rem; margin-inline: auto; }
form, label { display: grid; gap: .5rem; }
input, textarea, button { font: inherit; padding: .5rem; }
textarea { min-block-size: 6rem; resize: vertical; }
button { background: #155eef; color: #fff; border: 0; border-radius: .5rem; cursor: pointer; }
li { margin-block: 1rem; overflow-wrap: anywhere; }
.entry-detail { white-space: pre-wrap; margin-block-start: .25rem; }
@media (prefers-color-scheme: dark) { :root { background: #071a3a; color: #f6f9ff; } }
"""
