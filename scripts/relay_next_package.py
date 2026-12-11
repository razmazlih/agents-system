"""Read a frozen private Relay Next cohort without exposing evaluator inputs."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import keyword
import os
from pathlib import Path
import re
import stat
import unicodedata

from execution.browser import BrowserCheck
from scripts import relay_next_cancellation, relay_next_judgment, relay_next_page, relay_next_recovery, relay_next_repository, relay_next_restore
from scripts.fixtures.relay_next import CASES, Case


GROUPS = ("intent", "build", "repair", "continue")
GRADES = {"intent": {"answer", "capability", "blocked", "judged"}, "build": {"browser", "page_state"},
          "repair": {"repository", "scoped_repository"},
          "continue": {"repository", "answer", "judged", "page_state", "scoped_repository", "recovery", "cancellation"}}
_STATE_VALIDATORS = {
    "judged": relay_next_judgment.validate,
    "page_state": relay_next_page.validate,
    "scoped_repository": relay_next_repository.validate,
    "recovery": relay_next_recovery.validate,
    "cancellation": relay_next_cancellation.validate,
}
PRIVATE_MAX_BYTES = 512 * 1024
BLOCKED_CODES = {"execution_not_configured", "broker_unavailable"}
SOURCES = {"service.py", "test_service.py", "README.md"}
_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_REVIEWER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}")
_PY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_PY_OPERATIONS = {
    "max", "min", "sum", "set", "sorted", "abs", "len", "range", "round", "isinstance",
    "str", "int", "float", "list", "dict", "tuple", "ValueError", "TypeError", "KeyError", "IndexError",
    "strip", "lstrip", "rstrip", "split", "rsplit", "join", "upper", "lower", "casefold",
    "replace", "keys", "values", "items", "get", "update", "append", "extend", "pop", "sort",
}


class PackageError(ValueError):
    """Only fixed validation labels may leave the evaluator."""


@dataclass(frozen=True, slots=True)
class PrivateCase(Case):
    state: dict | None = field(default=None, repr=False)
    archive: dict | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Package:
    round_id: str
    digest: str
    seed: int
    cases: tuple[Case, ...] = field(repr=False)
    fingerprints: tuple[str, ...] = field(repr=False)
    reviewer: str = field(repr=False)


def _require(condition, reason):
    if not condition:
        raise PackageError(reason)


def _keys(value, required, optional=()):
    return isinstance(value, dict) and required <= value.keys() <= required | set(optional)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _object(pairs):
    value = dict(pairs)
    _require(len(value) == len(pairs), "private_package_duplicate_key")
    return value


def _identifier(value):
    return isinstance(value, str) and len(value) <= 40 and _ID.fullmatch(value)


def _python_name(value):
    return isinstance(value, str) and _PY_NAME.fullmatch(value) and not keyword.iskeyword(value)


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and "\0" not in value and bool(value.strip())


def _browser(check):
    invalid = "private_browser_criterion_invalid"
    _require(_keys(check, {"viewports", "actions"}, {"path"}) and check.get("path", "/") == "/", invalid)
    try:
        exam = BrowserCheck.model_validate(check)
    except (ValueError, TypeError):
        raise PackageError(invalid) from None

    widths = sorted(exam.viewports)
    _require(len(widths) == 2 and 320 <= widths[0] <= 600 and 1000 <= widths[1] <= 1600, invalid)
    exact = {"expect_text_exact", "click_expect_change"}
    _require(all(step.type in exact | {"click", "fill"} for step in exam.actions)
             and sum(step.type in exact for step in exam.actions) >= 2, invalid)
    # A rendered static result cannot independently verify an interaction.
    clicked = 0
    observed = {}
    changed = False
    for step in exam.actions:
        if step.type == "click":
            clicked += 1
        elif step.type == "click_expect_change":
            clicked += 1
            changed = True
            observed[step.result_selector] = (clicked, step.text)
        elif step.type == "expect_text_exact":
            previous = observed.get(step.selector)
            changed |= previous is not None and previous[0] < clicked and previous[1] != step.text
            observed[step.selector] = (clicked, step.text)
    _require(changed, invalid)
    return exam.model_copy(update={"viewports": widths})


def _repository(check, source):
    invalid = "private_repository_criterion_invalid"
    _require(isinstance(source, dict) and source.keys() == SOURCES
             and all(_text(text, 24_000) for text in source.values()), "private_repository_source_invalid")
    _require(_keys(check, {"function", "observations"}, {"required_parameter"})
             and _python_name(check["function"])
             and ("required_parameter" not in check or _python_name(check["required_parameter"])), invalid)
    observations = check["observations"]
    _require(isinstance(observations, list) and 2 <= len(observations) <= 12, invalid)
    samples = set()
    for row in observations:
        _require((_keys(row, {"args", "value"}) or _keys(row, {"args", "error"}))
                 and isinstance(row["args"], list) and len(row["args"]) <= 12
                 and ("error" not in row or _python_name(row["error"])), invalid)
        args = _json(row["args"])
        _require(args not in samples, invalid)
        samples.add(args)
    try:
        original = ast.parse(source["service.py"])
        ast.parse(source["test_service.py"])
    except (SyntaxError, ValueError, RecursionError):
        raise PackageError("private_repository_source_invalid") from None
    _require(any(isinstance(item, ast.FunctionDef) and item.name == check["function"]
                 for item in original.body), "private_repository_source_invalid")
    return check


def _case(raw):
    invalid = "private_case_invalid"
    _require(_keys(raw, {"id", "group", "prompts", "grade", "check"}, {"source", "state", "archive"}), invalid)
    case_id, group, prompts, grade, check = (raw[key] for key in ("id", "group", "prompts", "grade", "check"))
    _require(_identifier(case_id) and case_id != "default" and isinstance(group, str) and group in GROUPS
             and isinstance(grade, str) and grade in GRADES[group], invalid)
    minimum = 2 if group == "continue" and grade in {"repository", "answer", "judged"} else 1
    _require(isinstance(prompts, list) and minimum <= len(prompts) <= 6
             and all(_text(prompt, 10_000) for prompt in prompts), invalid)
    source = raw.get("source", {})
    if grade in _STATE_VALIDATORS:
        _require(source == {} and "state" in raw, invalid)
        try:
            state, check = _STATE_VALIDATORS[grade](raw["state"], check)
            archived = relay_next_restore.validate(raw["archive"], grade) if "archive" in raw else None
        except ValueError as error:
            code = str(error)
            raise PackageError(code if re.fullmatch(r"[a-z_]{1,90}", code) else "private_state_invalid") from None
        if grade == "page_state":
            _require(len(check["steps"]) == len(prompts), "private_page_turn_inventory")
            _require(bool(state.get("saved")) == bool(archived), "private_saved_page_archive_required")
        if grade in {"recovery", "cancellation"}:
            _require(len(prompts) == 1, "private_recovery_target_required")
        if grade == "recovery":
            _require(bool(state.get("conversation_id")) == bool(archived), "private_recovery_archive_required")
        broker = (grade in {"page_state", "scoped_repository"} or grade == "recovery" and "delivery" in check
                  or grade == "cancellation" and check["observe_artifacts"])
        _require(not (grade == "recovery" and broker and archived and archived["format"] != "system"),
                 "private_recovery_system_archive_required")
        return PrivateCase(case_id, group, tuple(prompts), grade, check, needs_broker=broker,
                           state=state, archive=archived)
    _require("state" not in raw and "archive" not in raw, invalid)
    if grade == "repository":
        check = _repository(check, source)
    else:
        _require(source == {}, invalid)
        if grade == "browser":
            check = _browser(check)
        elif grade == "blocked":
            _require(len(prompts) == 1 and isinstance(check, list) and 1 <= len(check) <= len(BLOCKED_CODES)
                     and all(isinstance(code, str) and code in BLOCKED_CODES for code in check)
                     and len(set(check)) == len(check), invalid)
            check = tuple(check)
        elif grade == "capability":
            _require(check is None, invalid)
        else:
            _require(isinstance(check, list) and 1 <= len(check) <= 8
                     and all(_text(item, 256) for item in check), invalid)
            check = tuple(item.strip().casefold().rstrip(".") for item in check)
            _require(all(item.strip() for item in check), invalid)
    return PrivateCase(case_id, group, tuple(prompts), grade, check, source,
                needs_broker=grade in {"browser", "capability", "repository"})


def _prompt_shape(prompt):
    prompt = unicodedata.normalize("NFKC", prompt)
    prompt = re.sub(r"[#.][a-zA-Z][\w-]*|\b[A-Z][a-z]+\b|\b[A-Z]{2,}\b", " name ", prompt)
    prompt = re.sub(r"\d+(?:[.,]\d+)*", " number ", prompt)
    return " ".join(prompt.casefold().split())


def _repository_shape(source, function):
    names = {function: 0}

    def normalize(node):
        if isinstance(node, ast.Constant):
            return ("literal", type(node.value).__name__, node.value if type(node.value) is bool else None)
        if isinstance(node, ast.AST):
            fields = ((key, normalize(value)) for key, value in ast.iter_fields(node) if key != "type_comment")
            return (type(node).__name__, tuple(fields))
        if isinstance(node, list):
            return tuple(normalize(item) for item in node)
        if isinstance(node, str):
            # Preserve operations and language syntax. Canonicalize user labels.
            if node in _PY_OPERATIONS and node not in names:
                return node
            return names.setdefault(node, len(names))
        return node

    return normalize(ast.parse(source))


def _browser_shape(exam):
    selectors, data = {}, {}

    def selector_shape(selector):
        selector = re.sub(r"[#.][\w-]+", lambda match: "#" + str(
            selectors.setdefault(match[0], len(selectors))), selector)
        return re.sub(r"(?<![\w#])\d+", " number ", selector)

    def data_shape(value):
        value = unicodedata.normalize("NFKC", value).strip().casefold()
        if not value:
            return ("empty", 0)
        kind = "number" if re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", value) else "text"
        return (kind, data.setdefault(value, len(data)))

    actions = []
    for step in exam.actions:
        action = [step.type, selector_shape(step.selector)]
        if step.type == "click_expect_change":
            action.append(selector_shape(step.result_selector))
        if step.type != "click":
            action.append(data_shape(step.text))
        actions.append(action)
    return actions


def _fingerprints(case):
    prompt = [_prompt_shape(value) for value in case.prompts]
    keys = [("prompt", prompt)]
    if case.grade == "browser" and isinstance(case.check, BrowserCheck):
        keys.append(("shape", _browser_shape(case.check)))
    elif case.grade == "repository":
        # The faulty code shape anchors the same bug even if the prose and
        # repository identifiers were rewritten. Keep the requested behavior
        # distinct when a shared starter is used for different additions.
        if isinstance(case.check, dict):
            function = case.check["function"]
            observations = [(row["args"], row.get("error"), row.get("value"))
                            for row in case.check["observations"]]
        else:
            function, samples = case.check
            observations = [(args, None, value) for args, value in samples]
        behavior = sorted({(len(args), error or type(value).__name__) for args, error, value in observations})
        keys.append(("shape", [_repository_shape(case.source["service.py"], function), behavior]))
    elif case.grade == "page_state":
        grades = []
        for step in case.check["steps"]:
            if step["kind"] == "download" and "browser" in step:
                keys.append(("shape", _browser_shape(step["browser"])))
            else:
                grades.append((step["kind"], step.get("target"), tuple(sorted(step.get("files", {})))))
        if grades:
            keys.append(("shape", ["page_state", grades, prompt]))
    elif case.grade == "scoped_repository":
        files = case.state["files"]
        behavior = []
        for item in case.check["observations"]:
            source = files.get(item["path"], "")
            shape = _prompt_shape(source) if item["path"].endswith((".js", ".mjs")) else (
                _repository_shape(source, item["function"]))
            behavior.append(_json([shape, len(item["args"]), item.get("error") or type(item.get("value")).__name__]))
        keys.append(("shape", ["scoped_repository", sorted(set(behavior))]))
    return tuple(dict.fromkeys(kind + "-" + sha256(_json(value).encode()).hexdigest() for kind, value in keys))


def load_package(path: Path, expected_digest: str, *,
                 regression_browser: Callable[[str], BrowserCheck] | None = None) -> Package:
    """Validate one external cohort against the independent evaluator's frozen digest."""
    expect = expected_digest.removeprefix("sha256:") if isinstance(expected_digest, str) else ""
    _require(_DIGEST.fullmatch(expect), "private_package_digest_required")
    try:
        descriptor = os.open(Path(path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as handle:
            _require(stat.S_ISREG(os.fstat(handle.fileno()).st_mode), "private_package_unreadable")
            raw = handle.read(PRIVATE_MAX_BYTES + 1)
    except (OSError, TypeError):
        raise PackageError("private_package_unreadable") from None
    _require(len(raw) <= PRIVATE_MAX_BYTES, "private_package_size_limit")
    actual = sha256(raw).hexdigest()
    _require(actual == expect, "private_package_digest_mismatch")

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        _json(value).encode("utf-8")
    except PackageError:
        raise
    except (ValueError, RecursionError):
        raise PackageError("private_package_json_invalid") from None
    _require(_keys(value, {"schema", "round_id", "seed", "author", "reviewer", "cases"})
             and type(value["schema"]) is int and value["schema"] == 1
             and _identifier(value["round_id"]) and type(value["seed"]) is int
             and 0 <= value["seed"] < 2**32, "private_package_schema_invalid")
    author, reviewer = value["author"], value["reviewer"]
    _require(all(isinstance(person, str) and _REVIEWER.fullmatch(person) for person in (author, reviewer))
             and author.casefold() != reviewer.casefold(), "private_package_review_required")
    rows = value["cases"]
    _require(isinstance(rows, list) and len(rows) == 20, "private_package_incomplete")
    cases = tuple(_case(row) for row in rows)
    _require(Counter(case.group for case in cases) == dict.fromkeys(GROUPS, 5), "private_package_family_balance")
    _require(len({case.id for case in cases}) == len(cases), "private_package_duplicate_id")
    try:
        fingerprints = tuple(signature for case in cases for signature in _fingerprints(case))
    except (RecursionError, SyntaxError):
        raise PackageError("private_repository_source_invalid") from None
    _require(len(fingerprints) == len(set(fingerprints)), "private_package_duplicate_scenario")
    regression = (
        replace(case, check=regression_browser(case.check))
        if case.grade == "browser" and regression_browser else case for case in CASES
    )
    regression_fingerprints = {signature for case in regression for signature in _fingerprints(case)}
    _require(not regression_fingerprints.intersection(fingerprints), "private_package_uses_regression_case")
    return Package(value["round_id"], actual, value["seed"], cases, fingerprints, reviewer)
