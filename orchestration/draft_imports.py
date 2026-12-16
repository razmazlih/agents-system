"""Optional, in-memory hints about incomplete front-end drafts."""

import re

from execution.protocol import ExecutionError, source_path


# Only leading static imports. Stop at other syntax, including template strings,
# rather than searching comments, string literals or dynamic expressions.
_HEADER = re.compile(
    r"""\s*(?://[^\n]*|/\*.*?\*/|import\s+(?:[\w$*,{}\s]{1,200}\bfrom\s*)?"""
    r"""(?P<quote>['"])(?P<name>[^'"\s]{1,120})(?P=quote)[ \t]*;?)""", re.S,
)
_LOCAL = re.compile(r"\./(?:[A-Za-z0-9_-]+/){0,5}[A-Za-z0-9_-]+(?:\.css|\.tsx?)?")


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
