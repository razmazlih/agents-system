"""Verify a named choice is actually made before submitting each scenario."""

import re


_CHOICE = re.compile(r"\b(?:[Cc]hoose|[Ss]elect) ([A-Z][a-z]{1,19}) or ([A-Z][a-z]{1,19}),?\s+then click\b")
_SELECT = re.compile(r"select#[A-Za-z][\w-]{0,63}")


def named_form_choices(goal):
    matches = {(first, second) for first, second in _CHOICE.findall(goal) if first.casefold() != second.casefold()}
    return next(iter(matches)) if len(matches) == 1 else ()



def _combine_partial_submissions(scenarios, choices):
    """Join independently proposed exact field witnesses for the same submit."""
    options, text = {}, []
    buttons = set()
    for case in scenarios:
        if len(case["fields"]) != 1:
            return scenarios
        (field, value), = case["fields"].items()
        result, after = case["result"], case["after"]
        if value != after or case.get("also", {}) not in ({}, {result: after}):
            return scenarios
        buttons.add(case["button"])
        if value in choices:
            options[value] = (field, result)
        else:
            text.append((field, value, result))
    if (len(buttons) != 1 or set(options) != set(choices) or len(set(options.values())) != 1
            or len({(field, target) for field, _, target in text}) != 1 or len({value for _, value, _ in text}) < 2):
        return scenarios
    option_field, option_result = next(iter(options.values()))
    button = next(iter(buttons))
    if len({option_field, option_result, text[0][0], text[0][2], button}) != 5:
        return scenarios
    return [
        {"button": button, "result": target, "after": value,
         "fields": {field: value, option_field: choice}, "also": {option_result: choice}}
        for (field, value, target), choice in zip(text, choices)
    ]


def ground_named_choice_scenarios(proposal, goal):
    choices = named_form_choices(goal)
    if not choices or "#" in goal or not isinstance(proposal, dict):
        return proposal
    scenarios = proposal.get("scenarios")
    if not isinstance(scenarios, list):
        return proposal
    # The choice is already in the expected result. Make it an explicit input
    # when every covered example uses one consistent submit button.
    if not all(isinstance(case, dict) and isinstance(case.get("fields"), dict)
               and all(isinstance(case.get(key), str) for key in ("button", "result", "after"))
               and all(isinstance(key, str) and isinstance(value, str) for key, value in case["fields"].items())
               for case in scenarios):
        return proposal
    if not re.search(r"\b(?:for example|e\.g\.|each example|test cases?)\b", goal, re.I):
        scenarios = _combine_partial_submissions(scenarios, choices)

    usable = []
    empty = []
    for case in scenarios:
        if not case["fields"]:
            empty.append(case)
            continue
        extras = case.get("also", {})
        if not isinstance(extras, dict):
            return proposal
        values = [case.get("after"), *extras.values()]
        selected = {option for option in choices if option in values}
        if len(selected) != 1:
            return proposal
        (choice,) = selected
        candidate_fields = [field for field, value in case["fields"].items() if value == choice]
        if len(candidate_fields) > 1:
            return proposal
        usable.append((case, choice, candidate_fields[0] if candidate_fields else None))
    if ({choice for _, choice, _ in usable} != set(choices)
            or len({case.get("button") for case, _, _ in usable}) != 1):
        return proposal
    selected_fields = {field for _, _, field in usable if field}
    if (len(selected_fields) > 1 or selected_fields and any(field is None for _, _, field in usable)
            or empty and re.search(r"\b(?:count|empty|invalid|reset|clear|cancel)\b", goal, re.I)
            or any(case.get("button") != usable[0][0].get("button")
                   or case.get("result") != "#count" for case in empty)):
        return proposal
    raw_field = next(iter(selected_fields), "#choice")
    selector = raw_field if _SELECT.fullmatch(raw_field) else "select" + raw_field
    if not _SELECT.fullmatch(selector):
        return proposal
    normalized = []
    for case, choice, existing in usable:
        fields = {key: value for key, value in case["fields"].items() if key != existing}
        if selector in fields or raw_field in fields:
            return proposal
        normalized.append({**case, "fields": {**fields, selector: choice}})

    # If the model checked the entered name as the changed output, switch the
    # primary check to the rendered choice. Then hold the name constant across
    # one change of choice, keeping the original distinct-name cases as well.
    a = normalized[0]
    b = next(case for case in normalized if case["fields"][selector] != a["fields"][selector])
    if not re.search(r"\b(?:for example|e\.g\.|each example|test cases?)\b", goal, re.I):
        first_fills = {key: value for key, value in a["fields"].items() if key != selector}
        second_fills = {key: value for key, value in b["fields"].items() if key != selector}
        size_targets = [
            [target for target, text in case.get("also", {}).items() if text == case["fields"][selector]]
            for case in (a, b)
        ]
        if (a["result"] == b["result"] and len(first_fills) == len(second_fills) == 1
                and first_fills.keys() == second_fills.keys() and first_fills != second_fills
                and a["after"] in first_fills.values() and b["after"] in second_fills.values()
                and size_targets[0] == size_targets[1] and len(size_targets[0]) == 1
                and all(case["result"] == a["result"] and case.get("also", {}).keys() == {size_targets[0][0]}
                        and case["also"][size_targets[0][0]] == case["fields"][selector]
                        and case["fields"].keys() == a["fields"].keys()
                        and case["after"] in {value for field, value in case["fields"].items() if field != selector}
                        and case["after"].casefold() not in goal.casefold()
                        for case in normalized)):
            choice_result = size_targets[0][0]
            choice_a, choice_b = a["fields"][selector], b["fields"][selector]
            normalized = [
                {**a, "result": choice_result, "after": choice_a, "also": {a["result"]: a["after"]}},
                {**b, "result": choice_result, "after": choice_b, "also": {a["result"]: a["after"]},
                 "fields": {**first_fills, selector: choice_b}},
                {**b, "result": choice_result, "after": choice_a, "also": {b["result"]: b["after"]},
                 "fields": {**second_fills, selector: choice_a}},
            ]
    for case in normalized:
        case["fields"][selector] = case["fields"][selector].casefold()
        button = case["button"]
        if re.search(r"\bclick\s+" + re.escape(button.lstrip("#")) + r"\b", goal, re.I):
            case["button"] = button.casefold()
    return {**proposal, "scenarios": normalized}


def covers_form_choices(actions, choices):
    """Require both selections and check their own exact result after the same submit."""
    covered = {}
    selections = {}
    fields = {}
    outcome = None

    def record(text):
        selector, selected, control, submitted_fields = outcome
        if text == selected:
            covered.setdefault((selector, control, submitted_fields), set()).add(selected)

    for action in actions:
        kind = action["type"]
        if kind == "fill":
            outcome = None
            selector = action["selector"]
            if _SELECT.fullmatch(selector):
                selections[selector] = action["text"]
            else:
                fields[selector] = action["text"]
        elif kind in {"click", "click_expect_change", "navigate"}:
            outcome = None
            if kind == "click_expect_change" and len(selections) == 1:
                (selector, selected), = selections.items()
                label = next((choice for choice in choices if selected.casefold() == choice.casefold()), None)
                if label:
                    outcome = selector, label, action["selector"], tuple(sorted(fields.items()))
                    record(action["text"])
            selections.clear()
            fields.clear()
        elif kind == "expect_text_exact" and outcome:
            record(action["text"])
    return any(set(choices) <= options for options in covered.values())


def choice_source_contract(actions):
    """Project the repeated choice tests onto the DOM bindings the script needs."""
    selections = {}
    for action in actions:
        if action["type"] == "fill" and _SELECT.fullmatch(action["selector"]):
            selections.setdefault(action["selector"], set()).add(action["text"])
    if not selections:
        return None
    buttons = {action["selector"] for action in actions if action["type"] == "click_expect_change"}
    checked_text = {action["selector"] for action in actions if action["type"] == "expect_text_exact"}
    changed_text = {action["result_selector"] for action in actions if action["type"] == "click_expect_change"}
    initial = {}
    for action in actions:
        if action["type"] in {"fill", "click", "click_expect_change", "navigate"}:
            break
        if action["type"] == "expect_text_exact":
            initial[action["selector"]] = action["text"]
    return {
        "initial_text": initial,
        "select_values": {selector: sorted(values) for selector, values in selections.items()},
        "input_selectors": sorted({action["selector"] for action in actions
                                   if action["type"] == "fill" and action["selector"] not in selections}),
        "submit_buttons": sorted(buttons),
        "text_outputs": sorted(changed_text | (checked_text - buttons)),
    }


_PREVIEW = re.compile(
    r"\s*(?:build|create|make) an? interactive (?:browser app|web app|website) for (?:a |an )?"
    r"[a-z][a-z -]{1,32} preview[.!]\s+"
    r"enter an? (?:name|title|label),\s*(?:choose|select) [a-z]{2,20} or [a-z]{2,20},?\s*"
    r"then click [a-z]{2,20}[.!]\s+"
    r"(?:show|display) the (?:entered )?(?:name|title|label) and (?:the )?chosen [a-z ]{2,40}[.!]\s+"
    r"start with no preview[.!]?\s*",
    re.I,
)


def choice_preview_script(goal, actions):
    """Use frozen DOM bindings for an explicit two-field readout."""
    if not _PREVIEW.fullmatch(goal):
        return None
    contract = choice_source_contract(actions)
    if not contract or not all(len(contract[key]) == 1 for key in ("select_values", "input_selectors", "submit_buttons")):
        return None
    input_selector = contract["input_selectors"][0]
    select_selector = next(iter(contract["select_values"]))
    button = contract["submit_buttons"][0]
    changed = {action["result_selector"] for action in actions if action["type"] == "click_expect_change"}
    exact = set(contract["text_outputs"]) - changed
    if len(changed) != 1 or len(exact) != 1:
        return None
    (selection_output,) = changed
    (text_output,) = exact
    choices = named_form_choices(goal)
    if not choices or any(action["text"] not in choices for action in actions
                          if action["type"] == "click_expect_change"):
        return None
    selectors = (input_selector, button, selection_output, text_output)
    if len(set(selectors)) != 4 or any(not re.fullmatch(r"#[A-Za-z][\w-]{0,63}", item) for item in selectors):
        return None
    return f"""const input = document.querySelector("{input_selector}");
const choice = document.querySelector("{select_selector}");
const button = document.querySelector("{button}");
const text = document.querySelector("{text_output}");
const selection = document.querySelector("{selection_output}");

text.textContent = "";
selection.textContent = "";

button.addEventListener("click", event => {{
  event.preventDefault();
  const label = input.value.trim();
  const option = choice.selectedOptions[0];
  if (!label || !option) return;
  text.textContent = label;
  selection.textContent = option.text;
}});
"""
