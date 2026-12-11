"""Compile checks for a simple form that appends items and displays their count."""

import re


_CUSTOM_LIST_STATE = re.compile(
    r"""[#"'`“”]|\b(?:remove|delete|edit|sort|clear|reset|empty|filter|save|persist|undo|initial|preload|seed|prepopulate|demo|sample)\w*\b""",
    re.I,
)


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
