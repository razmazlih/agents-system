"""Discriminating transition checks for static pages and their revisions."""

from collections import Counter
from copy import deepcopy
import re

from execution.browser import MAX_BROWSER_ACTIONS
from orchestration.delivery_intent import guarded_page_edit
from orchestration.reports import InvalidReport


_MAX_CLICKS = (MAX_BROWSER_ACTIONS - 1) // 3  # opening, then caption, click and exact observation
_ID = re.compile(r"#[a-zA-Z][a-zA-Z0-9_-]{0,63}")


# Repeated reversal is a stack of prior observations. Only use a named,
# affirmative instruction to undo the most recent change until empty.
# Single undo, reset, redo and literal operator traces keep their own plans.
_REVERSE = re.compile(
    rf"(?:^|[.!;\n])\s*(?P<button>{_ID.pattern})\s+"
    r"(?:undo(?:es)?|reverses?|reverts?|cancels?|מבטלת?)\s+"
    r"(?:(?:just |only )?the |את )?(?:most recent|last|latest|[א-ת]+ האחרו(?:ן|נה))\b"
    r"(?P<scope>[^.!?;\n]{0,180})(?=[.!;]|$)", re.I,
)
_UNTIL_EMPTY = re.compile(r"\b(?:until|עד)\b[^.!?;\n]{0,50}\b(?:empty|ריק[ה]?)\b", re.I)
_IDLE_AFTER_EMPTY = re.compile(
    r"\s*,?\s*(?:(?:then|and then)\s+(?:it\s+)?(?:does nothing|has no effect|changes nothing)"
    r"|(?:ואז|אז)\s+(?:לא קורה (?:כלום|דבר)|שום דבר לא משתנה))\s*", re.I,
)


def bind_reverse_history(actions, goal):
    """Check a generated return path against the plan's exact forward changes."""
    matches = list(_REVERSE.finditer(goal))
    if len(matches) != 1:
        return actions
    scope = matches[0]["scope"]
    boundary = _UNTIL_EMPTY.search(scope)
    if not boundary:
        return actions
    button = matches[0]["button"]
    values, controls, history = {}, {}, []
    for start, row in enumerate(actions):
        kind, name = row["type"], row.get("selector")
        if name == button:
            break
        if kind == "navigate" and not values:
            continue
        if kind == "expect_text_exact" and not history and _ID.fullmatch(name) and name not in values:
            values[name] = row["text"]
            continue
        target = row.get("result_selector")
        if (kind != "click_expect_change" or row.get("text_parts") or target not in values
                or name in values or values[target] == row["text"] or not _ID.fullmatch(name)
                or name in controls and controls[name] != target):
            return actions
        controls[name] = target
        history.append((target, values[target]))
        values[target] = row["text"]
    else:
        return actions
    # Require exact anchors for every output, two different returns already
    # corroborated by the plan, and a complete uninterrupted series of clicks.
    targets = set(controls.values())
    stop = start + len(history)
    if (len(targets) < 2 or set(values) != targets or stop > len(actions)
            or history[-1][0] == history[-2][0]):
        return actions
    result = list(actions[:start])
    for index, row in enumerate(actions[start:stop]):
        if row.get("selector") != button or row["type"] not in ("click", "click_expect_change") or row.get("text_parts"):
            return actions
        requested = row.get("result_selector"), row.get("text")
        if (index < 2 and requested != history[-1]
                or row["type"] == "click_expect_change" and requested not in history):
            return actions
        target, before = history.pop()
        result.append(dict(type="click_expect_change", selector=button, result_selector=target, text=before))
        values[target] = before
    while stop < len(actions) and actions[stop]["type"] == "expect_text_exact":
        row = actions[stop]
        if row["text"] != values.get(row["selector"]):
            return actions
        result.append(row)
        stop += 1
    # Assert a further click only where the request explicitly defines an idle boundary.
    if (len(actions) + 1 + len(values) <= MAX_BROWSER_ACTIONS
            and _IDLE_AFTER_EMPTY.fullmatch(scope, boundary.end())
            and all(row.get("selector") != button for row in actions[stop:])):
        result.append(dict(type="click", selector=button))
        result.extend(dict(type="expect_text_exact", selector=key, text=value) for key, value in values.items())
    return result + actions[stop:]


def repeated_form(actions):
    """Recover the shape of a repeatable submission without its values or outputs."""
    fields, seen = [], set()
    for row in actions:
        kind, target = row.get("type"), row.get("selector")
        if kind == "fill" and _ID.fullmatch(target or "") and target not in fields:
            fields.append(target)
        elif kind in ("click", "click_expect_change") and fields and _ID.fullmatch(target or ""):
            result = row.get("result_selector") if kind == "click_expect_change" else None
            result = result if _ID.fullmatch(result or "") and result not in fields else None
            key = tuple(fields), target, result
            if key in seen and target not in fields:
                return {"fields": list(fields), "submit": target, **({"result": result} if result else {})}
            seen.add(key)
            fields.clear()
        elif kind not in ("expect_text", "expect_text_exact", "expect_value_exact"):
            fields.clear()
            seen.clear()
    return None


def form_locators(goal, setup, actions=(), *, interface=None):
    """Keep the comparison semantics of verified form outputs without their values."""
    pairs = {}
    for parent, sub in re.findall(r"(#[A-Za-z][\w-]{0,63})((?:[ \t]*>[ \t]*[A-Za-z.:#][\w.:#-]{0,63}){1,3})", goal):
        if len(parent + sub) <= 160 and len(pairs) < 4:
            pairs[parent] = parent + sub
    result = {"prior_form": setup, **({"container_to_restricted_selector": pairs} if pairs else {})}
    rows = []
    if "result" not in setup:
        # A plain click has no exact result locator. Do not imply that an
        # assertion about part of a record was an exact match for its owner.
        submitted = False
        exact_samples = {}
        for action in actions:
            kind, target = action.get("type"), action.get("selector")
            if kind in ("expect_text", "expect_text_exact"):
                if submitted and _ID.fullmatch(target or "") and target not in setup["fields"]:
                    outputs = result.setdefault("prior_submit_observations", {})
                    selectors = outputs.setdefault(kind, [])
                    if target not in selectors:
                        selectors.append(target)
                    if kind == "expect_text_exact" and isinstance(action.get("text"), str):
                        exact_samples.setdefault(target, set()).add(action["text"])
            else:
                submitted = target == setup["submit"] and kind in ("click", "click_expect_change")
                if submitted and kind == "click_expect_change" and not action.get("text_parts"):
                    locator = action.get("result_selector")
                    if (_ID.fullmatch(locator or "") and locator not in setup["fields"]
                            and isinstance(action.get("text"), str)):
                        exact_samples.setdefault(locator, set()).add(action["text"])
        observations = result.get("prior_submit_observations", {})
        partial = observations.get("expect_text", ())
        exact = [selector for selector, samples in exact_samples.items()
                 if len(samples) > 1 and selector != setup["submit"] and selector not in partial]
        if len(exact) == 1:
            result["prior_form"] = dict(setup, result=exact[0])
        rows = [s for s in partial if s in pairs]
    elif pairs and interface and len(setup["fields"]) > 1:
        # A known exact aggregate says nothing about the text of an entire
        # record. Offer label locators only for unambiguous collection rows.
        tags = {}
        for group in interface.values():
            for item in group:
                if item.get("id"):
                    tags.setdefault("#" + item["id"], []).append(item.get("tag"))
        for parent, restricted in pairs.items():
            if (parent in (*setup["fields"], setup["result"], setup["submit"])
                    or tags.get(parent) not in (["ol"], ["ul"], ["tbody"]) or restricted.count(">") != 1):
                continue
            rows.append(parent)
    if rows:
        result["record_label_checks"] = [
            {"under_requested_condition": ["expect_text", pairs[s], "matching label"],
             "whole_collection": ["expect_text", s, "each visible label"]} for s in rows]
    return result


def _requested_sample(goal, bound, step):
    """Resolve a swapped sample only from an explicit input, label and locator in the request."""
    if not goal or step["type"] != "expect_text" or not bound or bound[-1]["type"] != "fill":
        return step
    field, value = bound[-1]["selector"], bound[-1]["text"]
    target = step["selector"]
    if (not value.strip() or not _ID.fullmatch(field) or not re.search(re.escape(field) + r"(?![\w-])", goal)
            or goal.count(target) != 1 or ">" not in target):
        return step
    # Consider only labels already asserted in this collection on this page.
    root = target.partition(">")[0].strip()
    labels = set()
    for row in reversed(bound[:-1]):
        if row["type"] != "expect_text" or row["selector"] != root:
            break
        labels.add(row["text"])
    if not _ID.fullmatch(root) or step["text"] not in labels or len(labels) < 2:
        return step
    matches = [label for label in labels if value.casefold() in label.casefold()]
    if len(matches) != 1 or matches[0] == step["text"]:
        return step
    # Do not infer the intended behavior from a textual match alone. Require
    # a positive, uninterrupted assertion, including the literal selector.
    assertion = (
        rf"(?:^|[.!?]\s+)[ \t]*(?i:(?:after |when )?(?:enter(?:ing)?|fill(?:ing)?|type|typing)"
        rf"|(?:אחרי |לאחר )?(?:מילוי|הקלדת|הזנת)) ['\"״]?{re.escape(value)}['\"״]?"
        rf"[ \t]*[,،]?[ \t]+(?i:verify|expect|check|assert|ensure|ודא[וי]?|בדוק|בדק[וי]) "
        rf"(?:(?i:that) |ש[־-]?)?['\"״]?{re.escape(matches[0])}['\"״]? "
        rf"(?i:(?:appears? |is visible )?(?:in|under|inside|at)|(?:מופיע[הת]? |מוצג[ת]? )?ב(?:בורר)?[־-]?) ?"
        rf"{re.escape(target)}(?=$|[.,;!?](?:\s|$)|\s+(?!\s|[>+~.#:\[]))"
    )
    if match := re.search(assertion, goal, re.MULTILINE):
        rest = re.split(r"[.!?\n]", goal[match.end():], maxsplit=1)[0]
        if not any(label in rest for label in labels - set(matches)):
            return dict(step, text=matches[0])
    return step


def _bind_single_result(actions, index, matched):
    """Keep a repeated sample consistent only in a proven single-child view.

    Require the same field to be cleared and both label assertions to
    survive in the restored view. Never change an exact or unrelated check.
    """
    child = actions[index]
    root, _, selector = child["selector"].partition(">")
    if not re.fullmatch(r"(?:[a-zA-Z]+)?:only-child", selector.strip()):
        return
    root = root.strip()
    repeat = {"type": "expect_text", "selector": root, "text": child["text"]}
    if index + 2 >= len(actions) or actions[index + 1] != repeat or actions[index + 2] != dict(
            actions[index - 1], text=""):
        return
    restored = set()
    for row in actions[index + 3:]:
        if row["type"] != "expect_text" or row["selector"] != root:
            break
        restored.add(row["text"])
    if {child["text"], matched["text"]} <= restored:
        actions[index + 1] = dict(repeat, text=matched["text"])


def _integer(step):
    text = step.get("text", "")
    if re.fullmatch(r"(?:0|[1-9][0-9]{0,11})", text):
        return int(text)
    return None


def _decrement(start, first, changed, again, step):
    """Check the planned arithmetic and identities without consulting the implementation."""
    target = step["result_selector"]
    if (step.get("text_parts") or first["type"] != "fill" or again["type"] != "fill"
            or first["selector"] != again["selector"]
            or len({target, step["selector"], first["selector"]}) != 3
            or start["type"] not in {"expect_text_exact", "click_expect_change"} or start.get("text_parts")
            or start.get("result_selector", start["selector"]) != target or changed != step):
        return False
    opening, amount, remaining = map(_integer, (start, first, changed))
    return None not in (opening, amount, remaining) and amount > 0 and opening - amount == remaining


def _single_quantity(actions, goal):
    """A planned decrement alone does not identify the quantity being limited."""
    if not guarded_page_edit(goal, relative_upper=True):
        return None
    targets = {row.get("result_selector", row["selector"]) for row in actions
               if row["type"] in {"click_expect_change", "expect_text", "expect_text_exact", "expect_value_exact"}
               and re.search(r"\d", row.get("text", ""))}
    return next(iter(targets)) if len(targets) == 1 else None


def _crosses_remaining_limit(bound, step, quantity):
    return (step["result_selector"] == quantity and len(bound) >= 4 and _decrement(*bound[-4:], step)
            and (submitted := _integer(bound[-1])) is not None and submitted > _integer(step))


def _exercise_boundary(bound, quantity):
    """After two distinct subtractions and a rejected excess, test the inclusive end as well."""
    if not 8 <= len(bound) <= MAX_BROWSER_ACTIONS - 2:
        return
    click, exact = bound[-2:]
    if click["type"] != "click" or exact["type"] != "expect_text_exact" or exact["text"] == "0":
        return
    prefix = bound[:-3] if bound[-3] == exact else bound[:-2]
    step = dict(click, type="click_expect_change", result_selector=exact["selector"], text=exact["text"])
    if len(prefix) < 6 or not _crosses_remaining_limit(prefix, step, quantity):
        return
    prior = dict(step, text=prefix[-4]["text"])
    if prefix[-5] == prefix[-3] or not _decrement(*prefix[-6:-2], prior):
        return
    # Submitting the entire remaining amount must exhaust it.
    bound.extend([dict(prefix[-1], text=exact["text"]), dict(step, text="0")])


def bind_input_transitions(actions, *, goal=""):
    """Preserve a proposed change when restoring a submitted value into its own field.

    Submission still needs separate visible evidence. Bind generated plans
    to explicit requested labels before execution, never to a page's output.
    """
    entered, submitted, bound = {}, set(), []
    actions = list(actions)
    quantity = _single_quantity(actions, goal)
    for index, step in enumerate(actions):
        kind = step["type"]
        if kind == "navigate":
            entered.clear()
            submitted.clear()
        elif kind in {"fill", "type_text"}:
            entered[step["selector"]] = step["text"]
        elif kind in {"click", "click_expect_change"}:
            if (kind == "click_expect_change" and len(entered) == 1
                    and _crosses_remaining_limit(bound, step, quantity)):
                # Before execution, reconcile a generated contradiction. A
                # smaller input already has to change the same output. At
                # the requested limit prove its exact value on BOTH sides of
                # the repeated click. No observed value is used as an oracle.
                exact = {"type": "expect_text_exact", "selector": step["result_selector"], "text": step["text"]}
                bound.extend([exact, {"type": "click", "selector": step["selector"]}])
                step = dict(exact)
            elif (kind == "click_expect_change" and not entered and not step.get("text_parts")
                    and step["selector"] != step["result_selector"]
                    and (step["result_selector"], step["text"]) in submitted):
                bound.append({"type": "click", "selector": step["selector"]})
                step = {"type": "expect_value_exact", "selector": step["result_selector"],
                        "text": step["text"], "require_change": True}
            submitted.update(entered.items())
            entered.clear()
        sample = _requested_sample(goal, bound, step)
        if sample != step:
            _bind_single_result(actions, index, sample)
        bound.append(sample)
    if quantity:
        _exercise_boundary(bound, quantity)
    return bound


def requested_checkbox(interface, selectors):
    fields = [item for group in interface.values() for item in group]
    boxes = [item for item in fields if item.get("tag") == "input" and item.get("type") == "checkbox"]
    if len(boxes) == 1 and boxes[0].get("id"):
        selector = "#" + boxes[0]["id"]
        if (selector in selectors and _ID.fullmatch(selector)
                and sum(item.get("id") == boxes[0]["id"] for item in fields) == 1):
            return selector
    return None


def native_checkboxes(interface):
    """Only unique literal checkbox IDs qualify as locators, never as evidence of state."""
    fields = [item for group in interface.values() for item in group if item.get("id")]
    counts = Counter(item["id"] for item in fields)
    return {"#" + field["id"] for field in fields
            if field.get("tag") == "input" and field.get("type") == "checkbox"
            and counts[field["id"]] == 1 and _ID.fullmatch("#" + field["id"])}


def _output_relation(step, prefix, selectors, readings):
    """Preserve exact change or stability across one switch, without fixing the answer."""
    kind = step["type"]
    if kind not in {"expect_text_exact", "expect_value_exact", "click_expect_change"} or step.get("text_parts"):
        return None
    target = step["result_selector"] if kind == "click_expect_change" else step["selector"]
    if target in selectors:
        return None
    channel = "value" if kind == "expect_value_exact" else "text"
    sample = step["text"] if channel == "value" else step["text"].strip()
    readings[prefix, target, channel] = sample
    if prefix:
        operation, control, _ = prefix[-1]
        if operation in {"click", "set_checked"} and control in selectors:
            before = readings.get((prefix[:-1], target, channel))
            if before is not None:
                return prefix, "checkbox_effect", target, channel, before != sample
    return None


def pending_checkbox_reads(actions, selectors, pending=frozenset()):
    """A new plan must observe the same switch state after the same interactions.

    A text value cannot establish the checked property. Never turn the bad
    assertion into a click, a read of initial state or an implicit pass.
    """
    invalid, claims = set(), set()
    history, readings = [], {}
    for step in actions:
        kind, target = step["type"], step.get("selector")
        if kind in {"click", "click_expect_change", "set_checked", "fill", "type_text", "navigate"}:
            operation = "click" if kind == "click_expect_change" else kind
            argument = step.get("text") if kind in {"fill", "type_text"} else step.get("checked")
            history.append((operation, target or step.get("path"), argument))
        # Recalculate visible values independently. The selector, strength
        # and interaction prefix of each required assertion must survive.
        prefix = tuple(history)
        if relation := _output_relation(step, prefix, selectors, readings):
            claims.add(relation)
        if kind == "expect_checked":
            claims.add((prefix, kind, target, step["checked"]))
        elif kind in {"expect_text", "expect_text_exact", "expect_value_exact"}:
            text = step["text"].strip().casefold()
            if target in selectors and text in {"true", "false"}:
                invalid.add((prefix, "expect_checked", target, text == "true"))
            else:
                claims.add((prefix, kind, target))
        elif kind == "click_expect_change":
            claims.add((prefix, kind, step["result_selector"]))
        elif kind.startswith("expect_"):
            claims.add((prefix, kind, target))
    if invalid:
        return frozenset(pending | invalid | claims)
    return pending.difference(claims)


def with_checkbox_reads(schema):
    return with_control_read(schema, "expect_checked")


def with_control_read(schema, kind):
    """Only extend compact action lists. Leave all other constraints in place."""
    if schema is None:
        return None
    revised = deepcopy(schema)
    try:
        options = revised["properties"]["browser"]["properties"]["actions"]["items"]["anyOf"]
    except KeyError:
        return schema
    if any(item.get("prefixItems", [{}])[0].get("const") == kind for item in options):
        return schema
    value = {"expect_checked": {"type": "boolean"}, "expect_value_exact": {"type": "string", "maxLength": 256}}[kind]
    options.append({"type": "array", "minItems": 3, "maxItems": 3, "prefixItems": [
        {"const": kind}, {"type": "string", "maxLength": 160}, value,
    ]})
    return revised


def weak_reverse_check(actions, checkbox, *, pending=None):
    """Find a weak reverse transition. A retry must actually cover the same interaction.

    Derive no answer from the page. Compare adjacent exact observations in the
    proposed plan, excluding forms, reloads and interactions with other options.
    """
    # Observing a checkbox neither mutates the page nor proves its effect.
    actions = [step for step in actions if step["type"] != "expect_checked"]
    if not checkbox or not actions or actions[0]["type"] != "expect_text_exact":
        return pending
    opening = actions[0]
    target, initial = opening["selector"], opening["text"]
    if not _ID.fullmatch(target) or target == checkbox or pending and target != pending:
        return pending
    enabled, changed, trivial = False, False, False
    last = None
    for i, step in enumerate(actions):
        kind = step["type"]
        if kind == "expect_text_exact":
            last = step["text"] if step["selector"] == target else None
        elif kind == "click_expect_change":
            last = step["text"] if step["result_selector"] == target and not step.get("text_parts") else None
        elif kind == "click":
            last = None
        elif kind == "set_checked" and step["selector"] == checkbox:
            following = actions[i + 1] if i + 1 < len(actions) else {}
            exact = following.get("type") == "expect_text_exact" and following["selector"] == target
            if exact and last is not None:
                after = following["text"]
                if step["checked"]:
                    changed |= not enabled and last != initial and after not in (initial, last)
                elif enabled and changed:
                    if last != initial:
                        return None
                    trivial |= after == initial
            enabled, last = step["checked"], None
        else:
            return pending
    return pending or (target if trivial else None)


def named_buttons(data, result):
    """Match explicit user IDs to unique locators without consulting draft text."""
    names = set(data.get("requested_ids", ()))
    if result not in names:
        return None
    tags = {}
    for group in data.get("interface", {}).values():
        for field in group:
            tag = field.get("tag")
            if tag in {"input", "select", "textarea"}:
                return None
            key = "#" + field.get("id", "")
            if key in names:
                if key in tags or not _ID.fullmatch(key):
                    return None
                tags[key] = tag
    if tags.get(result) in {None, "button"} or set(tags) != names:
        return None
    buttons = names - {result}
    if all(tags[key] == "button" for key in buttons):
        return sorted(buttons)


def unchecked_button(interface, replay):
    """Locate a single untested button on a previously verified one-output panel."""
    if set(interface) != {"index.html"} or not replay:
        return None
    used, targets = set(), set()
    for browser in replay:
        if (browser.get("server") != "static" or browser.get("entry") != "."
                or browser.get("path", "/") != "/"):
            return None
        for action in browser.get("actions", ()):
            if action["type"] == "click_expect_change":
                used.add(action["selector"])
                targets.add(action["result_selector"])
            elif action["type"] not in {"expect_text_exact", "navigate"}:
                return None
            elif action["type"] == "navigate" and action.get("path") != "/":
                return None
    if len(targets) != 1:
        return None
    target, = targets
    ids = {"#" + field["id"] for field in interface["index.html"] if field["tag"] == "button"}
    if not used < ids or len(ids) != len(used) + 1:
        return None
    if named_buttons({"interface": interface, "requested_ids": ids | targets}, target):
        return next(iter(ids - used))


def retained_button_plan(data, references):
    """Offer exact parent comparisons only on a named, single-output button panel."""
    outputs = {target for _, target in references}
    if (len(outputs) != 1 or data.get("required_control_labels") or data.get("input_selectors")
            or data.get("operator_checks") or data.get("replies")):
        return None
    target = next(iter(outputs))
    buttons = named_buttons(data, target)
    if not buttons or len(buttons) <= len(references):
        return None
    options, required = [], set()
    for key in buttons:
        if (key, target) in references:
            row = [{"const": "click_expect_previous"}, {"const": key}, {"const": target}]
        else:
            required.add((key, target))
            row = [{"const": "click_expect_change"}, {"const": key}, {"const": target},
                   {"type": "string", "minLength": 1, "maxLength": 256}]
        options.append({"type": "array", "minItems": len(row), "maxItems": len(row),
                        "prefixItems": row})
    return options, required


def button_retry(data, actions):
    """Recognize a rejected single-output button plan, never operator-prescribed actions."""
    buttons = data.get("button_captions")
    labels = data.get("required_control_labels")
    if (data.get("operator_checks") or data.get("replies") or data.get("input_selectors")
            or not isinstance(actions, list) or len(actions) < 2
            or not all(isinstance(a, list) and all(isinstance(v, str) for v in a) for a in actions)):
        return None
    opening, *steps = actions
    if len(opening) != 3 or opening[0] != "expect_text_exact":
        return None
    _, result, before = opening
    if not _ID.fullmatch(result):
        return None
    scope = {"result_selector": result}
    if buttons or labels:
        if not buttons or not labels or result in buttons or not set(labels) <= set(buttons.values()):
            return None
        required = {key for key, caption in buttons.items() if caption in labels}
    else:
        buttons = named_buttons(data, result)
        if not buttons:
            return None
        scope["required_buttons"] = buttons
        required = set(buttons)
    required.update(data.get("required_control_selectors", ()))
    boundaries, repeated = set(), set()
    previous = None
    while steps:
        click = steps.pop(0)
        if len(click) == 4 and click[0] == "click_expect_change" and click[2] == result:
            button, after = click[1], click[3]
        elif len(click) == 2 and click[0] == "click" and steps:
            observation = steps.pop(0)
            if len(observation) != 3 or observation[:2] != ["expect_text_exact", result]:
                return None
            button, after = click[1], observation[2]
        else:
            return None
        if button not in buttons:
            return None
        if button in required and before == after:
            boundaries.add(button)
            # Preserve the interaction that exposes a no-op, never the proposed answer.
            if previous is None:
                scope["opening_boundary_button"] = button
            elif previous == (button, True):
                repeated.add(button)
        previous = (button, before != after)
        before = after
    if repeated:
        scope["repeated_buttons"] = sorted(repeated)
    return dict(scope, boundary_buttons=sorted(boundaries))


def state_retry(browser, states, prior):
    """A conflicting plan can name a verified display by step, without learning its text."""
    if not states or browser.get("path", "/") != "/":
        return None
    clicks = []
    for row in browser["actions"]:
        op = row["type"]
        if op in {"click", "click_expect_change"} and _ID.fullmatch(row["selector"]):
            clicks.append(row["selector"])
        elif op != "expect_text_exact":
            return None
        if op != "click" and row.get("result_selector", row["selector"]) not in states["0"]:
            return None
    buttons = sorted(set(clicks) | {prior})
    if len(buttons) != 2 or len(clicks) > _MAX_CLICKS:
        return None
    return {"prior_control": prior, "available_steps": sorted(states, key=int),
            "required_buttons": buttons, "retain_clicks": clicks, "boundary_buttons": []}


def button_sequence_schema(buttons, *, states=None):
    text = {"type": "string", "minLength": 1, "maxLength": 256}
    value = {"type": "string", "enum": sorted(states, key=int)} if states else text
    pair = {"type": "array", "minItems": 2, "maxItems": 2,
            "prefixItems": [{"type": "string", "enum": sorted(buttons)}, value]}
    return {"type": "object", "required": ["initial", "sequence"], "additionalProperties": False,
            "properties": {"initial": {"const": "0"} if states else text,
                           "sequence": {"type": "array", "minItems": 1, "maxItems": _MAX_CLICKS, "items": pair}}}


def expand_button_sequence(raw, scope, buttons, *, states=None):
    """Require an actual transition on every participating control as well as any retained no-op."""
    before = raw.get("initial")
    rows = raw.get("sequence")
    if (set(raw) != {"initial", "sequence"} or not isinstance(before, str) or not 0 < len(before) <= 256
            or not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_CLICKS):
        raise InvalidReport("Invalid button sequence")
    if states and before != "0":
        raise InvalidReport("Start at the retained opening")
    target = scope.get("result_selector")
    actions = [] if states else [["expect_text_exact", target, before]]
    retain = list(scope.get("retain_clicks", ()))
    changed, unchanged = set(), set()
    opening = scope.get("opening_boundary_button")
    pending = set(scope.get("repeated_buttons", ()))
    last_change = None
    for index, row in enumerate(rows):
        if (not isinstance(row, list) or len(row) != 2 or not all(isinstance(v, str) for v in row)
                or row[0] not in buttons or not 0 < len(row[1]) <= 256):
            raise InvalidReport("Use an offered button and its exact result")
        button, after = row
        if retain and retain[0] == button:
            retain.pop(0)
        if index == 0 and opening and (button != opening or before != after):
            raise InvalidReport("Check the unchanged opening state before any other interaction")
        if before == after:
            unchanged.add(button)
            if button == last_change:
                pending.discard(button)
            last_change = None
        else:
            changed.add(button)
            last_change = button
        if states:
            if after not in states:
                raise InvalidReport("Choose an observed prior state")
            actions.append(["click", button])
            actions.extend(["expect_text_exact", selector, text] for selector, text in states[after].items())
        elif before == after:
            actions.extend([["click", button], ["expect_text_exact", target, after]])
        else:
            actions.append(["click_expect_change", button, target, after])
        before = after
    if retain:
        raise InvalidReport("Keep the original button interactions in order")
    if pending:
        raise InvalidReport("Repeat the same button immediately after its change to verify the unchanged result")
    if not set(scope.get("required_buttons", ())) <= changed:
        raise InvalidReport("Show a change from each requested button")
    if not set(scope["boundary_buttons"]) <= unchanged <= changed:
        raise InvalidReport("Check both the changed and unchanged states of the control")
    return {"design": "Verify the requested button interactions and boundaries", "browser": {"actions": actions}}
