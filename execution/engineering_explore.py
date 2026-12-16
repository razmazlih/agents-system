"""Typed observations on disposable engineering candidates. No publication or owner actions."""

from dataclasses import replace
import re
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator

from . import development
from .development_profiles import PYTHON_BUILD
from .web_builds import BUILDS, claims_web_build
from .browser import BrowserCheck, _Report, _Viewport, _valid_selector
from .protocol import ExecutionError, MAX_FILE_BYTES, Strict, apply_edits, digest, source_path, source_revision
from .source_index import search, source_excerpt


class _Read(Strict):
    name: Literal["read"]
    path: Annotated[str, Field(min_length=1, max_length=180)]
    offset: int = Field(default=0, ge=0, le=MAX_FILE_BYTES)
    limit: int = Field(default=4000, ge=1, le=4000)


class _Search(Strict):
    name: Literal["search"]
    query: Annotated[str, Field(min_length=1, max_length=160)]


class _Named(Strict):
    name: Literal["inspect", "build", "test", "lint", "serve", "typecheck"]


class _Browser(Strict):
    name: Literal["browser"]
    check: BrowserCheck
    selector: Annotated[str, Field(min_length=1, max_length=160)] | None = None


class _Cli(Strict):
    name: Literal["cli"]
    runtime: Literal["python", "node"]
    entry: Annotated[str, Field(min_length=1, max_length=180)]


ProbeAction = Annotated[_Read | _Search | _Named | _Browser | _Cli, Field(discriminator="name")]

# This is defense in depth. The sandbox has no host mounts, tokens or project credentials.
# Filter before paging, searching or taking log tails so a boundary cannot reveal half a token.
_PRIVATE_NAME = re.compile(
    r"(?:^|[/._-])(?:secrets?|credentials?|passwords?|tokens?|private[_-]?key|answer[_-]?key|"
    r"holdout|heldout|grader|oracle|protected)(?:[/._-]|$)", re.I,
)
_SENSITIVE = re.compile(
    r"""(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\bbearer[ \t]+[a-z0-9._~+/=-]{5,}"""
    r"""|://[^/\s:@]+:[^/\s@]+@|\b(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{12,}"""
    r"""|(?:authorization|api[ _-]?key|password|secret|token|credential|cookie|סיסמ[הא]|מפתח גישה)["']?[ \t]*[:=][ \t]*"""
    r"""(?:["'][^"'\r\n]+|[a-z0-9._~+/=-]{4,}(?![a-z0-9._~+/=(])))"""
)


def visible_sources(files):
    return {path: data for path, data in files.items()
            if not _PRIVATE_NAME.search(path) and not _SENSITIVE.search(data.decode("utf-8"))}


def engineering_environment(files, visible, plan, wheels, sandbox):
    """Describe the same staged inputs used by the Python probes and final verifier."""
    restricted = len(visible) != len(files)
    summary = development.agent_summary(plan, restricted_to=visible if restricted else None)
    # Named development actions use only the manifest lock. Legacy project
    # wheels are independent inputs, never approval for those actions.
    allow = development.command_policy(sandbox)
    if (wheels and not restricted and plan["image_id"] and "Python" in plan["languages"]
            and "requirements.lock" not in files and not claims_web_build(files)
            and (allow is None or allow(PYTHON_BUILD))):
        summary["project_wheels"] = list(wheels)
    return summary


def require_visible(files):
    # Even an approved command could copy an omitted input into a log or an archive.
    if len(visible_sources(files)) != len(files):
        raise ExecutionError("scope_denied", "The candidate contains protected source", category="read_scope")


def _excerpt(text):
    if "PRIVATE KEY-----" in text.upper():
        return "[redacted]"
    if _SENSITIVE.search(text):
        text = "\n".join("[redacted]" if _SENSITIVE.search(line) else line for line in text.splitlines())
    return text[-1200:]


def _output(result):
    return {"stdout": _excerpt(result.stdout), "stderr": _excerpt(result.stderr)}


class BrowserProbe(BrowserCheck):
    """Development only. Verification requests cannot specify an observation."""

    observe_selector: Annotated[str, Field(min_length=1, max_length=160)]
    _selector = field_validator("observe_selector")(_valid_selector)


class _ProbeViewport(_Viewport):
    probe_text: str | None = Field(default=None, max_length=240)


class ProbeReport(_Report):
    viewports: list[_ProbeViewport] = Field(max_length=3)


class _ProbeOutput:
    """Separate the optional draft text channel from the standard Chromium receipt."""

    def __init__(self, sandbox):
        self.sandbox = sandbox
        self.texts = []

    def run(self, *args, **kwargs):
        result = self.sandbox.run(*args, **kwargs)
        if result.exit_code:
            return result
        try:
            report = ProbeReport.model_validate_json(result.stdout)
        except ValidationError:
            return result  # The regular browser validator rejects malformed receipts.
        self.texts = [row.probe_text for row in report.viewports if row.probe_text is not None]
        return replace(result, stdout=report.model_dump_json(exclude={"viewports": {"__all__": {"probe_text"}}}))


def _browser(broker, files, action, wheels, cancel):
    check = action.check
    sandbox = broker.sandbox
    if action.selector is not None:
        check = BrowserProbe(**check.model_dump(), observe_selector=action.selector)
        sandbox = _ProbeOutput(sandbox)
    report, _ = broker.browser(sandbox, files, check, cancel=cancel, timeout=35,
                               wheels=(wheels or None) if check.server == "python" else None)
    report.pop("backend_log_excerpt", None)
    for row in report["viewports"]:
        for item in row["checks"]:
            item.pop("observation", None)  # Never project form values into a model prompt.
            if "observed_text" in item:
                item["observed_text"] = _excerpt(item["observed_text"])
    result = {"ok": report["passed"], "browser": report}
    if action.selector is not None and result["ok"]:
        rows = report["viewports"]
        if not rows or len(sandbox.texts) != len(rows):
            result.update(ok=False, error="observation_unavailable")
        else:
            result["observed_text"] = _excerpt(sandbox.texts[0])
    return result


def _command(broker, files, action, wheels, cancel):
    entry = source_path(action.entry)
    suffixes = (".py",) if action.runtime == "python" else (".js", ".cjs", ".mjs")
    if entry not in files or not entry.endswith(suffixes):
        raise ExecutionError("cli_entry_missing", "Choose a matching Python or Node source in this candidate")
    command = (action.runtime, entry)
    result = broker.sandbox.run(files, command, artifacts=(), timeout=22, cancel=cancel,
                                wheels=(wheels or None) if action.runtime == "python" else None)
    return {"ok": result.exit_code == 0, "argv": list(command), "exit_code": result.exit_code,
            "duration_ms": result.duration_ms, **_output(result)}


def _observe(broker, files, plan, cache, wheels, action, cancel):
    visible = visible_sources(files)
    if action.name == "inspect":
        summary = engineering_environment(files, visible, plan, wheels, broker.sandbox)
        summary.pop("authorization_request", None)
        summary.setdefault("actions", [])
        return {"files": [{"path": path, "sha256": digest(data), "bytes": len(data)}
                          for path, data in sorted(visible.items())], "development": summary}
    if action.name == "read":
        path = source_path(action.path)
        if path not in visible:
            raise ExecutionError("scope_denied", "Choose a readable candidate file", category="read_scope")
        return source_excerpt(path, visible[path].decode("utf-8"), action.offset, action.limit)
    if action.name == "search":
        return search(visible, action.query, "text")
    if len(visible) != len(files):
        raise ExecutionError("scope_denied", "The candidate contains protected source", category="read_scope")
    if "requirements.lock" in files and not plan["approved"]:
        if plan["status"] != "supported":
            raise ExecutionError("unsupported_environment", "Review the locked environment diagnostics")
        raise ExecutionError("approval_required", "The candidate lock needs operator approval")
    if action.name in {"cli", "browser"} and claims_web_build(files):
        web = BUILDS.get(plan["profile"])
        if not web or action.name != "browser" or action.check.server != "static" or action.check.entry not in (".", web.entry):
            raise ExecutionError("unsupported_environment", "Use a supported web build and static browser check")
        result = development.compile_web(broker.sandbox, files, web.profile, timeout=22, cancel=cancel)
        if result.exit_code:
            return {"ok": False, "exit_code": result.exit_code, **_output(result)}
        check = action.check.model_copy(update={"entry": web.entry})
        return _browser(broker, result.artifacts, action.model_copy(update={"check": check}), {}, cancel)
    if action.name == "cli":
        return _command(broker, files, action, wheels, cancel)
    if action.name == "browser":
        return _browser(broker, files, action, wheels, cancel)
    if plan["status"] != "supported":
        raise ExecutionError("unsupported_environment", "Inspect the candidate's development diagnostics")
    if action.name not in plan["actions"]:
        raise ExecutionError("checks_unavailable", "Inspect the available actions for this candidate")
    request = development.EnvironmentRun(action=action.name, revision=plan["revision"], lock_id=plan["lock_id"])
    # Run the existing profile directly. The owner endpoint also exports a build archive.
    return development._run(broker, files, cache, plan, request, cancel, observe_output=_output)


def explore(broker, project, workspace, cache, deps, request, cancel):
    request.validate_binding(fresh=request.fresh)
    retained = (broker._engineering_revisions.read(project, request.conversation, request.revision)
                if request.revision else None)

    def load():
        files = {} if request.fresh else retained.sources if retained else workspace.snapshot()
        plan = development.inspect(files, cache, broker.sandbox) if "requirements.lock" in files else None
        wheels = {} if request.fresh else development.selected_wheels(
            files, cache, broker.sandbox, deps, inspection=plan)
        if source_revision(files, wheels) != request.base:
            raise ExecutionError("conflict", "Source or approved dependencies changed after inspection")
        return files, wheels, plan

    original, wheels, plan = load()
    files = apply_edits(original, request.edits)
    if request.edits:
        require_visible(original)
        require_visible(files)
    locked = "requirements.lock" in files
    if (locked or request.action.name not in {"read", "search"}) and (request.edits or plan is None):
        plan = development.inspect(files, cache, broker.sandbox)
    if request.edits and locked:
        wheels = development.selected_wheels(files, cache, broker.sandbox, deps, inspection=plan)
    revision = source_revision(files, wheels)
    result = _observe(broker, files, plan, cache, wheels, request.action, cancel)
    if cancel is not None and cancel.is_set():
        raise ExecutionError("cancelled", "The probe was cancelled")
    if request.action.name not in {"inspect", "read", "search"}:
        load()  # Discard stale observations even when an owner change raced the sandbox.
        if development._image(broker.sandbox) != plan["image_id"] or (
                locked and request.edits and development.selected_wheels(files, cache, broker.sandbox, deps) != wheels):
            raise ExecutionError("conflict", "The pinned environment changed during the probe")
    return {"base": request.base, "candidate_revision": revision, "action": request.action.name,
            "ok": True, **result}
