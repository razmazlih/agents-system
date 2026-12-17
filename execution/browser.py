"""Bounded browser requests for the host broker's networkless Chromium job."""

from __future__ import annotations

import json
from pathlib import PurePosixPath
import re
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from pydantic import Field, JsonValue, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from .delivery import MAX_SCREENSHOT_BYTES
from .protocol import ExecutionError, Strict, digest, source_path


_PNG = b"\x89PNG\r\n\x1a\n"
PRIVATE_INPUT_MISMATCH = {"expect_value_exact": "value_mismatch", "expect_checked": "checked_mismatch"}
MAX_BROWSER_ACTIONS = 20
MAX_API_CHECKS = 6
MAX_API_JSON_BYTES = 4096
_NUMERIC_TEXT = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_ERRORS = Literal[
    "chromium_unavailable", "server_entry_missing", "server_unavailable", "browser_timeout",
    "browser_exited", "browser_output_limit", "browser_command_failed", "navigation_failed",
    "screenshot_limit", "browser_assertion_failed", "api_assertion_failed", "browser_runtime_error",
    "browser_isolation_required",
]


def _page_path(path):
    try:
        parts = urlsplit(path)
        decoded = unquote(parts.path, errors="strict")
        path.encode("utf-8")
    except (UnicodeError, ValueError):
        raise ValueError("Browser navigation requires a local URL path") from None
    if (parts.scheme or parts.netloc or parts.fragment or not path.startswith("/")
            or decoded.startswith("//") or "\\" in decoded
            or any(ord(char) < 32 or ord(char) == 127 for char in path + decoded)
            or any(part in {".", ".."} for part in decoded.split("/"))):
        raise ValueError("Browser navigation requires a local URL path")
    return path


def _valid_selector(value):
    if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Invalid browser selector")
    return value


class _SelectorAction(Strict):
    selector: Annotated[str, Field(min_length=1, max_length=160)]

    _valid_selector = field_validator("selector")(_valid_selector)


class _Click(_SelectorAction):
    type: Literal["click"]

class _ExpectHidden(_SelectorAction):
    type: Literal["expect_hidden"]


class _SetChecked(_SelectorAction):
    type: Literal["set_checked"]
    checked: bool


class _ExpectChecked(_SelectorAction):
    type: Literal["expect_checked"]
    checked: bool


class _BackgroundColor(_SelectorAction):
    type: Literal["expect_background_color"]
    color: Annotated[str, Field(min_length=7, max_length=7, pattern=r"^#[0-9a-f]{6}$")]


class _FontSize(_SelectorAction):
    type: Literal["expect_font_size"]
    pixels: Annotated[int, Field(ge=1, le=256)]


class _TextDirection(_SelectorAction):
    type: Literal["expect_direction"]
    direction: Literal["ltr", "rtl"]


class _Text(_SelectorAction):
    type: Literal["fill", "type_text", "expect_text", "expect_text_exact"]
    text: Annotated[str, Field(max_length=256)]

    @field_validator("text")
    @classmethod
    def valid_text(cls, value):
        if "\0" in value:
            raise ValueError("Invalid browser text")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def check_assertion(self):
        if self.type == "expect_value_exact" and ("\r" in self.text or "\n" in self.text):
            raise ValueError("An input value must be a single line")
        if not self.text.strip() and (self.type == "expect_text" or
                                      self.type in {"expect_text_exact", "click_expect_change"} and self.text != ""):
            raise ValueError("Use nonempty assertion text or an exact empty string")
        return self


class _ExpectValue(_Text):
    type: Literal["expect_value_exact"]
    require_change: bool = Field(default=False, exclude_if=lambda flag: not flag)


class _ClickExpectChange(_Text):
    type: Literal["click_expect_change"]
    result_selector: Annotated[str, Field(min_length=1, max_length=160)]
    text_parts: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=2, exclude_if=lambda parts: not parts,
    )

    _valid_result = field_validator("result_selector")(_valid_selector)

    @field_validator("text_parts")
    @classmethod
    def distinct_parts(cls, parts):
        if parts and (len(parts) != 2 or not all(part.strip() and "\0" not in part for part in parts)
                      or parts[0] in parts[1] or parts[1] in parts[0]):
            raise ValueError("Use two distinct, nonoverlapping text parts")
        for part in parts:
            part.encode("utf-8")
        return parts


class _FillClickReadNumber(_SelectorAction):
    type: Literal["fill_click_read_number"]
    text: Annotated[str, Field(max_length=256)]
    unchanged_selector: Annotated[str, Field(min_length=1, max_length=160)]
    control_selector: Annotated[str, Field(min_length=1, max_length=160)]
    result_selector: Annotated[str, Field(min_length=1, max_length=160)]
    expected: Annotated[str, Field(max_length=160)] | None = None

    _selectors = field_validator("unchanged_selector", "control_selector", "result_selector")(_valid_selector)

    @field_validator("text")
    @classmethod
    def valid_text(cls, value):
        return _Text.valid_text(value)

    @model_validator(mode="after")
    def bounded_operation(self):
        selectors = {self.selector, self.unchanged_selector, self.control_selector, self.result_selector}
        if any(value.startswith("label:") and not value[6:].strip() for value in selectors):
            raise ValueError("A named control requires nonempty label text")
        if len(selectors) != 4:
            raise ValueError("Use four distinct controls and result selectors")
        if self.expected is not None and not _NUMERIC_TEXT.fullmatch(self.expected):
            raise ValueError("The expected result must be a number")
        return self


class _Navigate(Strict):
    type: Literal["navigate"]
    path: Annotated[str, Field(min_length=1, max_length=240)]

    _local_path = field_validator("path")(_page_path)


Action = Annotated[
    _Click | _SetChecked | _ExpectChecked | _ExpectHidden | _Text | _ClickExpectChange | _FillClickReadNumber |
    _BackgroundColor | _FontSize | _TextDirection | _Navigate | _ExpectValue,
    Field(discriminator="type"),
]


class _ApiCheck(Strict):
    method: Literal["GET", "POST"]
    path: Annotated[str, Field(min_length=1, max_length=240)]
    status: Annotated[int, Field(ge=200, le=599)]
    expect: JsonValue
    request: dict[str, JsonValue] | None = None

    @field_validator("path")
    @classmethod
    def local_ascii_path(cls, value):
        if any(not 33 <= ord(char) <= 126 for char in value):
            raise ValueError("Use an encoded local API path")
        return _page_path(value)

    @model_validator(mode="after")
    def bounded_json(self):
        if (self.method == "POST") != (self.request is not None) or 300 <= self.status < 400:
            raise ValueError("POST requires a JSON object, GET accepts no body, and redirects are unsupported")
        try:
            sizes = [len(json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8"))
                     for value in (self.expect, self.request)]
        except (RecursionError, ValueError):
            raise ValueError("API checks require bounded finite JSON") from None
        if max(sizes) > MAX_API_JSON_BYTES:
            raise ValueError("API check JSON exceeds the byte limit")
        return self


class BrowserCheck(Strict):
    server: Literal["static", "python", "node"] = "static"
    entry: Annotated[str, Field(min_length=1, max_length=120)] = "."
    path: Annotated[str, Field(min_length=1, max_length=240)] = "/"
    viewports: list[Annotated[int, Field(ge=320, le=1600)]] = Field(
        default_factory=lambda: [390, 1280], min_length=1, max_length=3)
    actions: list[Action] = Field(default_factory=list, max_length=MAX_BROWSER_ACTIONS)
    api_checks: list[_ApiCheck] = Field(default_factory=list, max_length=MAX_API_CHECKS,
                                       exclude_if=lambda checks: not checks)
    require_responsive: bool = True
    require_service_state: bool = Field(default=False, exclude_if=lambda value: not value)
    require_storage_fallback: bool = Field(default=False, exclude_if=lambda value: not value)

    _local_path = field_validator("path")(_page_path)

    @property
    def transient_prefix(self):
        """Replay only checked interactions before the first reload, on an opaque origin."""
        changed = False
        for index, step in enumerate(self.actions):
            if step.type == "click_expect_change":
                changed = True
            if step.type == "navigate" and changed:
                return self.actions[:index] if step.path == self.path else []
        return []

    @property
    def restore_probe(self):
        """Choose a read that observed changed state after a successful write."""
        if not self.api_checks:
            return None
        final = self.api_checks[-1]
        if final.method != "GET" or not 200 <= final.status < 300:
            return None
        expected = json.dumps(final.expect, sort_keys=True)
        baseline = False
        for step in self.api_checks[:-1]:
            if not 200 <= step.status < 300:
                continue
            if step.method == "GET" and step.path == final.path:
                baseline = json.dumps(step.expect, sort_keys=True) != expected
            elif step.method == "POST" and baseline:
                return final
        return None

    @model_validator(mode="after")
    def valid_entry(self):
        if len(self.viewports) != len(set(self.viewports)):
            raise ValueError("Browser viewports must be distinct")
        for index, action in enumerate(self.actions):
            if isinstance(action, _ExpectValue) and action.require_change and (
                    not index or self.actions[index - 1].type != "click"
                    or self.actions[index - 1].selector == action.selector):
                raise ValueError("An input transition needs an immediately preceding click on another control")
        if any(action.type == "fill_click_read_number" for action in self.actions) and (
                len(self.viewports) != 1 or len(self.actions) != 1 or self.server != "static"):
            raise ValueError("A static page interaction runs once in a single viewport")
        if self.api_checks and self.server == "static":
            raise ValueError("API checks require an isolated backend")
        if self.require_storage_fallback and not (
                self.server == "static" and self.transient_prefix and observes_page_reload(self.model_dump())):
            raise ValueError("Storage fallback requires a checked interaction and a same-page reload")
        if self.require_service_state and (self.server == "static" or self.restore_probe is None):
            raise PydanticCustomError("service_state_probe",
                                      "State verification requires a successful API GET, POST, and final GET "
                                      "of the original read path with a different expected JSON value")
        if self.api_checks and len(self.model_dump_json().encode("utf-8")) > 12_000:
            raise ValueError("The combined browser and API plan exceeds the byte limit")
        if self.server == "static" and self.entry == ".":
            return self
        try:
            source_path(self.entry)
        except ExecutionError:
            raise ValueError("The browser entry must be inside the staged project") from None
        suffix = PurePosixPath(self.entry).suffix
        if ((self.server == "python" and suffix != ".py") or
                (self.server == "node" and suffix not in {".js", ".mjs", ".cjs"})):
            raise ValueError("The browser entry does not match its server profile")
        return self


class _InteractionObservation(Strict):
    before: Annotated[str, Field(max_length=160)]
    after: Annotated[str, Field(max_length=160)]
    unchanged_before: Annotated[str, Field(max_length=256)]
    unchanged_after: Annotated[str, Field(max_length=256)]

    def matches(self, expected):
        return (self.before != self.after and self.unchanged_before == self.unchanged_after
                and _NUMERIC_TEXT.fullmatch(self.after) is not None
                and (expected is None or self.after == expected))


class _BrowserAssertion(Strict):
    type: Literal["http_status", "click", "set_checked", "expect_hidden", "click_expect_change", "fill", "type_text", "expect_text", "expect_text_exact",
                  "expect_background_color", "expect_font_size", "expect_direction", "navigate", "responsive",
                  "fill_click_read_number", "expect_value_exact", "expect_checked"]
    passed: bool
    skipped: bool = Field(default=False, exclude_if=lambda value: not value)
    observed_text: Annotated[str | None, Field(max_length=160, exclude_if=lambda value: value is None)] = None

    expected_in_control_value: bool = Field(default=False, exclude_if=lambda value: not value)
    observation: _InteractionObservation | None = Field(default=None, exclude_if=lambda value: value is None)

    failure_reason: Annotated[
        Literal["http_status", "wrong_document", "selector_invalid", "selector_missing", "text_mismatch",
                "control_disabled", "control_hidden", "control_visible", "control_not_fillable", "value_rejected",
                "page_unavailable", "text_unchanged", "selector_ambiguous", "control_not_clickable",
                "protected_field_changed", "result_not_numeric", "observation_limit", "color_mismatch",
                "font_size_mismatch", "direction_mismatch", "value_mismatch", "checked_mismatch",
                "value_unchanged"] | None,
        Field(exclude_if=lambda value: value is None),
    ] = None

    @model_validator(mode="after")
    def validate_observation(self):
        if self.skipped and self.passed:
            raise ValueError("A skipped action cannot pass")
        if self.failure_reason is not None and (self.passed or self.skipped):
            raise ValueError("A failure reason requires a failed action that ran")
        mismatch = PRIVATE_INPUT_MISMATCH.get(self.type)
        if self.failure_reason == "value_unchanged" and (
                self.type != "click" or self.observed_text is not None):
            raise ValueError("A failed input precondition is a private click failure")
        if self.failure_reason in PRIVATE_INPUT_MISMATCH.values() and self.failure_reason != mismatch:
            raise ValueError("An input mismatch requires the corresponding assertion")
        if mismatch:
            if self.observed_text is not None or not (self.passed or self.skipped) and self.failure_reason not in {
                "page_unavailable", "wrong_document", "selector_invalid", "selector_missing", "selector_ambiguous",
                "control_hidden", "control_disabled", "control_not_fillable", mismatch,
            }:
                raise ValueError("An input assertion reports only a pass or a sanitized reason")
        if self.failure_reason == "color_mismatch" and self.type != "expect_background_color":
            raise ValueError("A color mismatch requires a color assertion")
        if self.failure_reason == "font_size_mismatch" and self.type != "expect_font_size":
            raise ValueError("A font size mismatch requires a font size assertion")
        if self.type in {"expect_background_color", "expect_font_size"} and self.observed_text is not None:
            raise ValueError("A style assertion reports only a pass or a sanitized reason")
        if self.observation is not None and (self.type != "fill_click_read_number" or self.skipped):
            raise ValueError("An interaction observation requires a page interaction that ran")
        if self.type == "fill_click_read_number" and self.passed and self.observation is None:
            raise ValueError("A successful page interaction requires a DOM observation")
        if self.expected_in_control_value and (self.type not in {"expect_text", "expect_text_exact", "click_expect_change"}
                or self.failure_reason not in {"text_mismatch", "text_unchanged"}):
            raise ValueError("A control-value observation requires a failed DOM text check")
        return self


class _ScriptError(Strict):
    kind: Literal["Error", "TypeError", "ReferenceError", "RangeError", "SyntaxError"]
    line: Annotated[int, Field(ge=1, le=60000)]
    path_id: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class _Viewport(Strict):
    width: Annotated[int, Field(ge=320, le=1600)]
    height: Literal[800]
    document_width: Annotated[int, Field(ge=0)] | None
    status: Annotated[int, Field(ge=100, le=599)]
    checks: list[_BrowserAssertion] = Field(min_length=1, max_length=MAX_BROWSER_ACTIONS + 2)
    script_error: _ScriptError | None = Field(default=None, exclude_if=lambda value: value is None)


class _ApiResult(Strict):
    status: Annotated[int, Field(ge=100, le=599)] | None
    passed: bool


class _Report(Strict):
    passed: bool
    viewports: list[_Viewport] = Field(max_length=3)
    error: _ERRORS | None
    screenshot: bool
    isolated_backend: bool
    api_results: list[_ApiResult] = Field(default_factory=list, max_length=MAX_API_CHECKS,
                                          exclude_if=lambda results: not results)


def observes_page_reload(browser):
    """Recognize a checked mutation followed by an exact same-page replay."""
    browser = browser or {}
    if browser.get("server") != "static":
        return False
    page = browser.get("path", "/")
    actions = browser.get("actions", ())
    observed = set()
    reloading = False
    submitted = False
    for action in actions:
        kind = action["type"]
        if kind == "click_expect_change":
            submitted = True
            reloading = False
            observed.add((action["result_selector"], action["text"]))
        elif kind == "navigate":
            reloading = submitted and action["path"] == page
        elif kind in {"expect_text", "expect_text_exact"}:
            assertion = (action["selector"], action["text"])
            if reloading and assertion in observed:
                return True
            if submitted and not reloading:
                observed.add(assertion)
    return False


def needs_disposable_storage(browser):
    """Use the same isolated scratch origin for an explicit, contrasting reload test.

    Independent checks may sample, click, and sample as separate primitives.
    This never authorizes a published preview or changes any action or assertion.
    """
    if observes_page_reload(browser):
        return True
    if browser.get("server") != "static":
        return False
    readings = {}
    clicks = 0
    on_entry = True
    changed = replay = reconfirm = None
    for step in browser["actions"]:
        kind = step["type"]
        if kind == "navigate":
            replay = changed if on_entry and step["path"] == browser["path"] else None
            on_entry = step["path"] == browser["path"]
            changed = reconfirm = None
            readings.clear()
        elif kind == "expect_text_exact":
            key = step["selector"], step["text"]
            if replay == key:
                return True
            if replay and replay[0] == key[0]:
                replay = None
            if changed and changed[0] == key[0] and changed != key:
                changed = None
            prior = readings.get(key[0])
            if key == reconfirm or (prior and prior[0] < clicks and prior[1] != key[1] and key[1].strip()):
                changed = key
            reconfirm = None
            readings[key[0]] = clicks, key[1]
        elif kind in {"click", "fill", "type_text", "set_checked", "click_expect_change", "fill_click_read_number"}:
            # A click at a limit may preserve a previously proven change. Require a new
            # exact reading before reload. Neither the click nor a constant alone suffices.
            reconfirm = changed if kind == "click" else None
            clicks += int(kind == "click")
            changed = replay = None
    return False


def check_browser(sandbox, snapshot, check, *, wheels=None, cancel=None, timeout=35):
    """Return actual observations and a PNG read from the isolated command scratch area."""
    if not isinstance(check, BrowserCheck):
        raise TypeError("Expected validated browser arguments")
    if wheels is not None and check.server != "python":
        raise ValueError("Approved wheels can only be attached to a Python browser scenario")
    deadline = monotonic() + timeout
    options = {"wheels": wheels} if wheels is not None else {}
    result = sandbox.run(snapshot, ("browser", check.model_dump_json()), artifacts=("preview.png",),
                         timeout=timeout, cancel=cancel, **options)
    failure = {"passed": False, "viewports": [], "error": "invalid_browser_receipt",
               "duration_ms": result.duration_ms, "screenshot_sha256": None,
               "isolated_backend": False}
    if result.exit_code != 0:
        error = "browser_sandbox_failed"
        if getattr(result, "failure_stage", None) == "dependency_install":
            error = "dependency_install_failed"
        return {**failure, "error": error}, None
    try:
        report = _Report.model_validate_json(result.stdout)
    except ValidationError:
        return failure, None
    bitmap = result.artifacts.get("preview.png")
    if bitmap is not None and (not bitmap.startswith(_PNG) or len(bitmap) > MAX_SCREENSHOT_BYTES):
        return failure, None
    widths = [row.width for row in report.viewports]
    types = ["http_status", *(step.type for step in check.actions),
             *(["responsive"] if check.require_responsive else [])]
    api_results = report.api_results
    valid_api_results = (len(api_results) <= len(check.api_checks)
                         and all(not row.passed or row.status == spec.status
                                 for row, spec in zip(api_results, check.api_checks))
                         and all(row.passed for row in api_results[:-1]))
    valid_observations = all(
        item.passed == (item.observation is not None and item.observation.matches(step.expected))
        for row in report.viewports
        for item, step in zip(row.checks[1:], check.actions)
        if step.type == "fill_click_read_number"
    )
    if (widths != check.viewports[:len(widths)] or (bitmap is not None) != report.screenshot
            or (report.screenshot and report.isolated_backend != (check.server != "static"))
            or any([item.type for item in row.checks] != types
                   or row.checks[0].passed != (200 <= row.status < 400)
                   or (check.require_responsive and row.checks[-1].passed != (
                       row.document_width is not None and row.document_width <= row.width + 1))
                   for row in report.viewports)
            or not valid_api_results or not valid_observations
            or report.passed and (report.error is not None or bitmap is None or widths != check.viewports
                                  or not all(item.passed for row in report.viewports for item in row.checks)
                                  or len(api_results) != len(check.api_checks)
                                  or not all(row.passed for row in api_results))
            or not report.passed and report.error is None):
        return failure, None
    receipt = {**report.model_dump(exclude={"screenshot"}), "duration_ms": result.duration_ms,
               "screenshot_sha256": digest(bitmap) if bitmap is not None else None}
    for row in receipt["viewports"]:
        error = row.pop("script_error", None)
        if not error or report.passed or check.server != "static" or all(item["passed"] for item in row["checks"]):
            continue
        for path, content in snapshot.items():
            source = PurePosixPath(path)
            if source.suffix.lower() not in {".js", ".mjs", ".cjs", ".html", ".htm"} or not source.is_relative_to(check.entry):
                continue
            if (digest(str(source.relative_to(check.entry)).encode()) == error["path_id"]
                    and error["line"] <= content.count(b"\n") + 1):
                row["script_error"] = {"kind": error["kind"], "path": path, "line": error["line"]}
                break
    if check.require_service_state and report.passed:
        proof = getattr(result, "service_state", None)
        if proof == "restored":
            receipt["service_state"] = proof
        else:
            reason = {
                "checkpoint_failed": "service_state_checkpoint_failed",
                "restore_failed": "service_state_restore_failed",
            }.get(proof, "invalid_browser_receipt")
            receipt.update(passed=False, error=reason)
    if check.require_storage_fallback and receipt["passed"]:
        # A separate disposable origin denies even reading window.localStorage.
        # Share the original deadline and never return pixels from a failed probe.
        prefix = check.model_copy(update={"actions": check.transient_prefix, "require_storage_fallback": False})
        remaining = int(deadline - monotonic())
        if remaining <= 0 or needs_disposable_storage(prefix.model_dump()):
            return {**failure, "error": "storage_fallback_unverified"}, None
        probe, _ = check_browser(sandbox, snapshot, prefix, cancel=cancel, timeout=remaining)
        receipt["duration_ms"] += probe["duration_ms"]
        if not probe["passed"]:
            receipt.update(passed=False, screenshot_sha256=None, error="storage_fallback_failed"
                           if probe["error"] == "browser_assertion_failed" else "storage_fallback_unverified")
            return receipt, None
        receipt["storage_fallback"] = "verified"
    if not receipt["passed"] and any(step.type in PRIVATE_INPUT_MISMATCH for step in check.actions):
        # A failed input assertion must not expose the live value via pixels or backend diagnostics.
        receipt["screenshot_sha256"] = None
        return receipt, None
    if not report.passed and check.server != "static" and result.stderr:
        receipt["backend_log_excerpt"] = result.stderr[-1500:]
    return receipt, bitmap
