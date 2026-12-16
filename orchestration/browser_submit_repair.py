"""Localize static page failures against the current source draft."""

import json
import re

from execution.source_index import search


_ID = re.compile(r"#[A-Za-z][A-Za-z0-9_-]{0,63}")
_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_CLICK = re.compile(r"\b(?:click|press|tap)\b|לחץ|לחצו", re.I)
_LIVE = re.compile(
    r"\b(?:live|instant(?:ly)?|real[- ]time|automatically|while\s+typing|as\s+(?:you|users?)\s+(?:type|enter|change))\b"
    r"|בזמן אמת|אוטומטי|תוך כדי הקלדה",
    re.I,
)


def script_fault(failure, drafts):
    """Only localize a consistent diagnostic in a previously proposed file."""
    try:
        evidence = json.loads(failure)
    except (TypeError, ValueError):
        return None
    browser = evidence.get("browser") or {}
    if browser.get("error") != "browser_assertion_failed" or any(
            item["exit_code"] for item in evidence.get("commands", ())):
        return None
    faults = [row["script_error"] for row in browser.get("viewports", ())
              if row.get("failed_checks") and row.get("script_error")]
    if not faults or any(fault != faults[0] for fault in faults[1:]):
        return None
    fault = faults[0]
    path, line = fault.get("path"), fault.get("line")
    if not isinstance(path, str) or path not in drafts or type(line) is not int:
        return None
    lines = drafts[path].split("\n")
    if not 1 <= line <= len(lines):
        return None
    diagnostic = {"path": path, "kind": fault["kind"], "line": line, "statement": lines[line - 1][:400]}
    # This is a lexical index, not a scope resolver. Repeated names are
    # a lead for the writer, never permission to rename or skip checks.
    declarations = {}
    for hit in search({path: drafts[path].encode()}, "*", "symbol")["matches"]:
        if len(hit["symbol"]) <= 64:
            declarations.setdefault(hit["symbol"], []).append(hit["line"])
    duplicates = {name: rows for name, rows in declarations.items() if len(rows) > 1}
    if duplicates:
        diagnostic["possible_redeclarations"] = duplicates
    return diagnostic


def script_fault_excerpt(source, fault):
    """Relate a failing line to references in the same file under context pressure."""
    lines = source.split("\n")
    index = fault["line"] - 1
    names = set(re.findall(_IDENTIFIER, fault["statement"])) | set(fault.get("possible_redeclarations", ()))
    nearby = "\n".join(lines[max(0, index - 4):index + 5])
    related = []
    remaining = 2800 - len(nearby.encode())
    for i, line in enumerate(lines):
        if abs(i - index) <= 4 or not names.intersection(re.findall(_IDENTIFIER, line)):
            continue
        if len(line.encode()) <= remaining:
            related.append(line)
            remaining -= len(line.encode()) + 1
    return {"near_failed_line": nearby, "related_lines": related}


def defer_generated_input_updates(script, transition, goal):
    """Keep the observed click handler and remove its direct input registrations."""
    action = transition["action"]
    fills = transition["preceding_fills"]
    control = action["selector"]
    expected = action["text"]
    selectors = {control, *(fill["selector"] for fill in fills)}
    if (transition.get("failure_reason") != "text_unchanged" or transition.get("observed_text") != expected
            or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", expected)
            or not _CLICK.search(goal) or _LIVE.search(goal)
            or len(selectors) < 2 or not all(_ID.fullmatch(selector) for selector in selectors)):
        return None

    bindings = {}
    for selector in selectors:
        name = re.escape(selector[1:])
        matches = re.findall(
            rf"""\b(?:const|let|var)\s+({_IDENTIFIER})\s*=\s*document\.
            (?:getElementById\(\s*['"]{name}['"]\s*\)|querySelector\(\s*['"]\#{name}['"]\s*\))""",
            script, re.X,
        )
        if len(matches) != 1:
            return None
        bindings[selector] = matches[0]
    if len(set(bindings.values())) != len(bindings):
        return None

    click = re.escape(bindings.pop(control))
    handles = re.findall(
        rf"""^[ \t]*{click}\.addEventListener\(\s*['"]click['"]\s*,\s*({_IDENTIFIER})\s*\)[ \t]*;?[ \t]*$""",
        script, re.M,
    )
    if len(handles) != 1:
        return None

    handler = re.escape(handles[0])
    fields = "|".join(re.escape(variable) for variable in bindings.values())
    pattern = (
        rf"""^[ \t]*(?:{fields})\.addEventListener\(\s*['"](?:input|change)['"]\s*,\s*"""
        rf"""{handler}\s*\)[ \t]*;?[ \t]*(?:\r?\n|$)"""
    )
    updated, removed = re.subn(pattern, "", script, flags=re.M)
    return updated if removed else None
