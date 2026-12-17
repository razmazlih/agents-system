"""Compile checks for a simple form that appends items and displays their count."""

import re


_CUSTOM_LIST_STATE = re.compile(
    r"""[#"'`“”]|\b(?:remove|delete|edit|sort|clear|reset|empty|filter|save|persist|undo|initial|preload|seed|prepopulate|demo|sample)\w*\b""",
    re.I,
)

_SIMPLE_APPEND_REQUEST = re.compile(
    r"\s*(?:build|make|create)\s+(?:a|an)\s+(?:simple\s+)?(?:interactive\s+)?"
    r"(?:[a-z]+[ -])?list[.!:]?\s*(?:where\s+(?:users?|visitors?)\s+can\s+)?"
    r"(?:enter|type)\s+(?:new\s+)?items?[,;]?\s+(?:and\s+)?"
    r"add\s+(?:each(?:\s+item)?|them)\s+to\s+(?:the\s+)?(?:visible\s+)?list[,;]?\s+"
    r"(?:and\s+)?(?:show|display)\s+(?:the\s+)?(?:item count|number of items)[.!]?\s*",
    re.I,
)


_CUMULATIVE = re.compile(
    r"\b(?:append(?:s|ing)?|add each|keep adding|accumulate|"
    r"(?:keep|preserve|retain) (?:all )?(?:earlier|prior|previous|existing)|"
    r"(?:שמור|שמרו|לשמור) (?:גם )?(?:את |על )?(?:[א-ת]+ )?הקודמ(?:ים|ות)|"
    r"(?:הוסף|להוסיף|הוסיפו) כל)\b", re.I)
_RESTRICT_REPEAT = re.compile(
    r"\b(?:once|maximum|limit|unique format|replace|overwrite|clear (?:the )?list|remove|delete|reset|"
    r"no (?:more|additional|extra)|only (?:these|this|the following)|do not repeat|exact sequence|"
    r"(?:not|never|only|single|one|exact(?:ly)?) (?:\w+ ){0,2}(?:append|add|tap|press|click|submit|submission|entry|item|time|test)\w*|"
    r"רק|אל|לא|בדיוק|החלף|מחק|נקה)\b", re.I)
_EMPTY_COUNTER = re.compile(
    r"(?:\b(?:count|counter|number of [a-z]+|מונה|מספר ה[א-ת]+)\s+(?:in |ב[-־]?)?)"
    r"(#[\w-]+)\s+(?:that |which )?(?:start(?:s|ing)? (?:at|from)|initially|ש?מתחיל ב[-־]?)\s*(?:zero|0|אפס)\b",
    re.I)
_LIST_TARGET = re.compile(
    r"\b(?:list|table|collection|ordered list|unordered list|רשימה|רשימת [א-ת]+|טבלה)"
    r"\s+(?:(?:in|at|with id|ב)\s*)?\x60?(#[a-zA-Z][\w-]{0,63})(?![\w-])", re.I)


def retained_submission(goal, actions, *, limit):
    """A single free-text echo cannot establish requested accumulation.

    Preserve the original sequence. Repeat only an unambiguous, unconstrained
    append in a disposable static browser, with distinct equal-length text.
    """
    if not _CUMULATIVE.search(goal) or _RESTRICT_REPEAT.search(goal):
        return actions
    mutations = [a for a in actions if a["type"] not in {"expect_text", "expect_text_exact"}]
    if [a["type"] for a in mutations] != ["fill", "click_expect_change"]:
        return actions
    field, click = mutations
    first = field["text"]
    target = click["result_selector"]
    if (target not in _LIST_TARGET.findall(goal) or first != click.get("text") or not first or first != first.strip()
            or not all(c.isalpha() or c == " " for c in first)
            or len({field["selector"], click["selector"], target}) != 3):
        return actions
    second = " ".join(reversed(first.split(" "))) if " " in first else first[::-1]
    if first.casefold() == second.casefold():
        return actions
    extra = [dict(field, text=second), {"type": "click", "selector": click["selector"]},
             {"type": "expect_text", "selector": target, "text": first},
             {"type": "expect_text", "selector": target, "text": second}]
    counters = set(_EMPTY_COUNTER.findall(goal)) - {target, field["selector"], click["selector"]}
    if len(counters) == 1:
        count = counters.pop()
        extra.insert(0, {"type": "expect_text_exact", "selector": count, "text": "1"})
        extra.append({"type": "expect_text_exact", "selector": count, "text": "2"})
    return actions + extra if len(actions) + len(extra) <= limit else actions


def corroborate_append(goal, contract, *, limit):
    """Extend the disposable probe only after validating the original operator sequence."""
    page = contract.get("browser")
    if not page or page.get("server") != "static":
        return contract
    actions = retained_submission(goal, page["actions"], limit=limit)
    if actions is page["actions"]:
        return contract
    return dict(contract, browser=dict(page, actions=actions))


def simple_append_plan(goal):
    """Construct the contract only when the entire brief is append and count."""
    if not _SIMPLE_APPEND_REQUEST.fullmatch(goal) or _CUSTOM_LIST_STATE.search(goal):
        return None
    actions = []
    entries = ("Notebook", "Water bottle", "Paper clips")
    for number, value in enumerate(entries, 1):
        actions.extend([
            ["fill", "#value", value],
            ["click_expect_change", "#add", "#count", str(number)],
            ["expect_text_exact", f"#list li:nth-of-type({number})", value],
        ])
    actions.extend(["expect_text_exact", f"#list li:nth-of-type({number})", value]
                   for number, value in enumerate(entries[:-1], 1))
    return {
        "design": "Append each submission as an li inside the visible list. Start empty and update the item count.",
        "browser": {"actions": actions},
    }


def ground_append_scenarios(proposal, goal):
    if (not re.search(r"\badd\w*\b[^.!?;\n]{0,60}\blist\b", goal, re.I)
            or not re.search(r"\b(?:item count|number of items)\b", goal, re.I)
            or _CUSTOM_LIST_STATE.search(goal)
            or re.search(r"\b(?:count\s+(?:button|control)|click\s+(?:the\s+)?count)\b", goal, re.I)):
        return proposal
    if not isinstance(proposal, dict) or set(proposal) != {"design", "scenarios"}:
        return proposal
    cases = proposal["scenarios"]
    if (not isinstance(cases, list) or len(cases) < 2 or not all(isinstance(case, dict) for case in cases)
            or not all(isinstance(case.get("fields"), dict) for case in cases)):
        return proposal

    entries = [case for case in cases if case["fields"]]
    if not 2 <= len(entries) <= 5:
        return proposal
    first = entries[0]
    button, container = first.get("button"), first.get("result")
    if (not all(isinstance(selector, str) and re.fullmatch(r"#[A-Za-z][\w-]*", selector)
                for selector in (button, container)) or button == container):
        return proposal
    counts = set()
    for case in cases:
        details = case.get("also", {})
        if not isinstance(details, dict):
            return proposal
        if not case["fields"] and isinstance(case.get("result"), str) and isinstance(case.get("after"), str):
            details = {case["result"]: case["after"], **details}
        counts.update(selector for selector, text in details.items()
                      if re.search(r"count|^#total$", selector, re.I)
                      and isinstance(text, str) and re.fullmatch(r"\d{1,3}", text))
    if len(counts) != 1:
        return proposal
    count = next(iter(counts))
    field = next(iter(first["fields"]))
    selectors = (field, count)
    if (not all(re.fullmatch(r"#[A-Za-z][\w-]*", selector) for selector in selectors)
            or len({button, container, count, field}) != 4
            or not re.search(r"count|^#total$", count, re.I)):
        return proposal

    normalized = []
    for index, case in enumerate(cases):
        if not case["fields"]:
            if (index == len(cases) - 1 and case.get("button") in ("#clear", "#clear-all", "#reset")
                    and case.get("result") == container and case.get("after") == ""
                    and case.get("also", {}) in ({}, {count: "0"})):
                continue
            if (case.get("button") not in (count, button) or case.get("result") != count
                    or any(selector != count for selector in case.get("also", {}))
                    or not normalized or not isinstance(case.get("after"), str)
                    or not re.fullmatch(r"\d{1,3}", case["after"])):
                return proposal
            continue
        number = len(normalized) + 1
        if (case.get("button") != button or case.get("result") != container
                or set(case["fields"]) != {field}
                or not isinstance(case["fields"][field], str) or not case["fields"][field].strip()):
            return proposal
        details = case.get("also")
        value = case["fields"][field]
        if (not isinstance(details, dict) or not details or not all(
                (selector == count and isinstance(text, str) and re.fullmatch(r"\d{1,3}", text))
                or (text == value and re.fullmatch(
                    rf"#[A-Za-z][\w-]* (?:> (?:li)?:nth-child|li:nth-of-type)\({number}\)", selector
                ))
                for selector, text in details.items())):
            return proposal
        normalized.append({"button": button, "result": count, "after": str(number), "fields": case["fields"],
                           "also": {f"{container} li:nth-of-type({number})": value}})
    for case in normalized[:-1]:
        normalized[-1]["also"].update(case["also"])
    return {
        "design": "Append each submitted value as an li in the visible list and show the running count.",
        "scenarios": normalized,
    }


def unseed_append_script(goal, actions, failure, source):
    """Remove a contiguous block of exact browser fixtures seeded before submission."""
    if _CUSTOM_LIST_STATE.search(goal):
        return source
    samples = []
    for number in range(1, len(actions) // 3 + 1):
        field, submit, item = actions[(number - 1) * 3:number * 3]
        if (field["type"] != "fill" or submit["type"] != "click_expect_change"
                or submit["text"] != str(number) or item["type"] != "expect_text_exact"
                or not item["selector"].endswith(f" li:nth-of-type({number})")
                or item["text"] != field["text"] or submit["selector"] != actions[1]["selector"]
                or submit["result_selector"] != actions[1]["result_selector"]):
            break
        samples.append(field["text"])
    if not 2 <= len(samples) <= 5 or not failure:
        return source
    if not any(row.get("failure_reason") == "text_mismatch" and row["action"] == actions[1]
               and row.get("observed_text") == str(len(samples) + 1) for row in failure):
        return source
    if not all(re.fullmatch(r"[\w -]{1,60}", sample) and not re.search(
            r"(?<!\w)" + re.escape(sample) + r"(?!\w)", goal, re.I) for sample in samples):
        return source
    # Only edit a unique, identically indented group of literal calls to the
    # same function. The handler and actual source logic remain available.
    pattern = rf"""(?m)^([ \t]*)([A-Za-z_$][\w$]*)\(\s*(['"]){re.escape(samples[0])}\3\s*\);[ \t]*\n"""
    pattern += "".join(
        rf"""\1\2\(\s*(?:'{re.escape(sample)}'|"{re.escape(sample)}")\s*\);[ \t]*\n"""
        for sample in samples[1:]
    )
    matches = list(re.finditer(pattern, source))
    if len(matches) != 1:
        return source
    start, end = matches[0].span()
    return source[:start] + source[end:]


def bind_append_submission(goal, failure, source):
    """Rebind a generated append callback that runs during typing instead of on submit."""
    if simple_append_plan(goal) is None or not failure:
        return source
    if not any(row.get("failure_reason") == "text_unchanged"
               and row["action"].get("selector") == "#add"
               and row["action"].get("result_selector") == "#count"
               and row.get("observed_text") == row["action"].get("text") == "1"
               and any(fill["selector"] == "#value" for fill in row.get("preceding_fills", ()))
               for row in failure):
        return source
    fields = re.findall(r"""\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*document\.getElementById\(\s*['"]value['"]\s*\)""",
                        source)
    if len(fields) != 1 or re.search(r"""\bonclick\b|\.addEventListener\s*\(\s*['"]click['"]""", source):
        return source
    listener = (
        rf"""\b{re.escape(fields[0])}\.addEventListener\(\s*['"]input['"]\s*,\s*"""
        r"(?=function\s*\(|[A-Za-z_$][\w$]*\s*\))"
    )
    matches = list(re.finditer(listener, source))
    if len(matches) != 1:
        return source
    match = matches[0]
    return source[:match.start()] + "document.getElementById('add').addEventListener('click', " + source[match.end():]
