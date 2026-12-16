"""Conservative local import checks for front-end drafts."""

import re

from execution.delivery import checked_document, resolve_preview_asset
from execution.development_profiles import html_assets
from execution.protocol import ExecutionError, source_path


# Only leading static imports. Stop at other syntax, including template strings,
# rather than searching comments, string literals or dynamic expressions.
_HEADER_PATTERN = (
    r"""\s*(?://[^\n]*|/\*.*?\*/|import%s(?:[\w$*,{}\s]{1,200}\bfrom\s*)?"""
    r"""(?P<quote>['"])(?P<name>[^'"\s]{1,120})(?P=quote)[ \t]*;?)"""
)
_HEADER = re.compile(_HEADER_PATTERN % r"\s+", re.S)
_MODULE_HEADER = re.compile(_HEADER_PATTERN % r"\b\s*", re.S)
_LOCAL = re.compile(r"\./(?:[A-Za-z0-9_-]+/){0,5}[A-Za-z0-9_-]+(?:\.css|\.tsx?)?")
_EMPTY_STATEMENT = re.compile(r"""\s*(?:;|(?:['"][^'"\r\n]*['"]|export\s*\{\s*\})\s*(?:;|\Z))""")


def linked_components(files, browser):
    """Require two distinct script bodies linked by checked markup or leading module imports.

    This checks source structure. Static linkage alone cannot establish UI behavior.
    """
    root = browser.get("entry", ".")
    directory = "" if root == "." else root + "/"
    paths = [browser.get("path", "/")]
    paths.extend(a["path"] for a in browser.get("actions", ()) if a["type"] == "navigate")
    pending, seen, bodies = [], set(), {}

    def enqueue(parent, reference, module):
        target, _ = resolve_preview_asset(files, directory, parent, "script", reference)
        if target and (target, module) not in seen:
            pending.append((target, files[target], module))
            seen.add((target, module))
        return bool(target)

    for path in dict.fromkeys(paths):
        document = checked_document(files, directory + "index.html", path)
        if not document:
            continue
        try:
            assets = html_assets(files[document].encode())
        except ExecutionError:
            return False
        for _, kind, reference in assets.references:
            if kind == "script":
                enqueue(document, reference, reference in assets.module_sources)
        pending.extend((document, header, True) for header in assets.inline_modules)

    while pending:
        path, text, module = pending.pop()
        offset = 0
        while offset < 8192:
            if match := _MODULE_HEADER.match(text, offset, 8192):
                name = match["name"]
                if name and (not module or not name.startswith(("./", "../")) or not enqueue(path, name, True)):
                    return False
            elif not (match := _EMPTY_STATEMENT.match(text, offset, 8192)):
                break
            offset = match.end()
        body = text[offset:].strip(" \t\r\n;")
        if (path.lower().endswith((".js", ".mjs")) and body and offset < 8192
                and not body.startswith(("//", "/*"))):
            bodies[path] = body
    return len(set(bodies.values())) >= 2


def unresolved_imports(files, web):
    """Return up to four possible gaps. The isolated build decides resolution."""
    hints = {}
    remaining = 4
    for path, text in files.items():
        if not path.endswith((".tsx", ".ts")) or not web.editable(path):
            continue
        directory = path.rpartition("/")[0]
        offset = 0
        while match := _HEADER.match(text, offset, 8192):
            offset = match.end()
            name = match["name"]
            if not name or not _LOCAL.fullmatch(name) or name in hints.get(path, ()):
                continue
            root = f"{directory}/{name[2:]}"
            suffixes = ("",) if "." in name[2:] else (".tsx", ".ts", "/index.tsx", "/index.ts")
            try:
                candidates = [source_path(root + suffix) for suffix in suffixes]
            except ExecutionError:
                continue
            if any(p in files or not web.editable(p) for p in candidates):
                continue
            hints.setdefault(path, []).append(name)
            remaining -= 1
            if not remaining:
                return hints
    return hints
