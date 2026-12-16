"""Host-only authorizer for disposable software engineering operations."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack, contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import signal
import stat
import sys
import threading
import time
import uuid
from typing import Annotated

from pydantic import Field, ValidationError

from .browser import observes_page_reload
from .web_builds import BUILDS, claims_web_build
from .dependencies import ApprovedDependencies
from .development_cache import DevelopmentCache
from .development_profiles import PYTHON_BUILD, changed_dependency_failure
from .delivery import DeferredService, DeliveryCapacityError, PREVIEW_SECONDS, _zip, checked_document, preview_asset_error
from .engineering_revisions import EngineeringRevision, EngineeringRevisions
from .engineering_checks import CliCheck, verification_digest
from .engineering_explore import ProbeAction, engineering_environment, explore, require_visible, visible_sources
from .source_index import dependencies as inspect_dependencies, search
from .protocol import (
    Candidate, ENGINEERING_EXPLORE, Envelope, ExecutionError, FRAME_LIMIT, MAX_PROJECT_BYTES, SCOPED_ENGINEERING, Strict,
    VERSION, WEB_BUILD_PREFLIGHT,
    apply_edits, digest, encode, fingerprint, source_path, source_revision,
)

# Model-generated file edits are applied to a candidate snapshot, never to the managed source.
_WORKSPACE_OPS = frozenset({
    "files.list", "files.read", "files.write", "files.patch", "files.diff", "files.import",
    "code.search", "code.dependencies", "git.status", "git.diff", "git.branch",
    "git.commit", "git.worktree",
})
_TICKET_TTL = 900
ScopeID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class EngineeringScope(Strict):
    conversation: ScopeID | None = None
    revision: ScopeID | None = None

    def validate_binding(self, worktree=None, *, fresh=False):
        if self.revision is not None and (self.conversation is None or worktree is not None):
            raise ExecutionError("invalid_arguments", "A retained revision requires its conversation and excludes a worktree.")
        if fresh and (self.conversation is None or self.revision is not None or worktree is not None):
            raise ExecutionError("invalid_arguments", "A new source snapshot must belong to one conversation.")


class InspectEngineering(EngineeringScope):
    worktree: str | None = None
    preflight: bool = False
    fresh: bool = False
    check_web_builds: bool = False


class ReadEngineering(EngineeringScope):
    base: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    paths: list[str] = Field(default_factory=list, max_length=8)


class ExploreEngineering(Candidate, EngineeringScope):
    worktree: None = None
    fresh: bool = False
    action: ProbeAction


class DeliverEngineering(Strict):
    ticket: ScopeID
    conversation: ScopeID | None = None


class Verify(Candidate, EngineeringScope):
    browser: dict | None = None
    cli: CliCheck | None = None
    test_only: bool = False
    fresh: bool = False
    replay_previous_browser: bool = False
    build_outputs: list[str] = Field(default_factory=list, max_length=8)


@dataclass
class _EngineeringTicket:
    deadline: float
    project: str
    conversation: str | None
    snapshot: EngineeringRevision | None
    result: dict | None = None


class Terminal(Strict):
    argv: list[str] = Field(min_length=1, max_length=8)
    artifacts: list[str] = Field(default_factory=list, max_length=8)
    worktree: str | None = None


class BrowserCommand(EngineeringScope):
    check: dict
    worktree: str | None = None


class BrowserSnapshot(Strict):
    files: dict[str, str] = Field(min_length=1, max_length=3)
    check: dict


@contextmanager
def broker_lease(root, *, offline=False):
    """The serving process and embedded dispatches share a fence with cold recovery."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Broker storage must be private and owner-controlled")
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if offline else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Broker storage is in use by a service or cold recovery") from None
        yield
    finally:
        os.close(fd)


class Broker:
    def __init__(self, root, sandbox, delivery, *, workspace_factory=None, browser=None, dependencies=ApprovedDependencies,
                 development_cache=DevelopmentCache, managed_apps_only=False, repository_catalog=None,
                 desktop_telemetry=False):
        if managed_apps_only and sandbox is not None:
            raise ValueError("A managed-applications-only broker cannot attach a sandbox")
        self.managed_apps_only = managed_apps_only
        self._desktop_sampler = None
        if desktop_telemetry:
            if managed_apps_only or sys.platform != "darwin":
                raise ValueError("Desktop telemetry requires the full Mac broker")
            from models.desktop import MacDesktopSampler
            self._desktop_sampler = MacDesktopSampler()
        if not managed_apps_only and workspace_factory is None:
            from .workspace import ProjectWorkspace
            workspace_factory = ProjectWorkspace
        if not managed_apps_only and browser is None:
            from .browser import check_browser
            browser = check_browser
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or stat.S_IMODE(self.root.stat().st_mode) & 0o077:
            raise ValueError("The broker data directory must be private and cannot be a symlink")
        self.sandbox = sandbox
        self.delivery = delivery
        self.workspace_factory = workspace_factory
        self.browser = browser
        self.dependencies = dependencies
        self.repository_catalog = repository_catalog
        self.development_cache = development_cache
        self._locks = tuple(threading.Lock() for _ in range(16))
        self._tickets_lock = threading.Lock()
        self._tickets = {}
        self._engineering_revisions = EngineeringRevisions(self.root)
        self._engineering_publications = {}
        self.applications = None
        self._app_init = threading.Lock()

    def dispatch(self, project, operation, args, *, cancel=None):
        envelope = Envelope(version=VERSION, project=project, operation=operation, arguments=args)
        key = digest(envelope.project.encode())
        with broker_lease(self.root), self._locks[int(key[:2], 16) % len(self._locks)]:
            if cancel is not None and cancel.is_set():
                raise ExecutionError("cancelled", "The broker request was cancelled")
            return self._dispatch(key, project, operation, envelope.arguments, cancel)

    def _dispatch(self, key, project, operation, args, cancel):
        if operation == "probe":
            if args == {"desktop_resources": "mac_unified_v1"} and self._desktop_sampler is not None:
                return {"version": VERSION, "desktop_resources": self._desktop_sampler()}
            return {"version": VERSION, "profile": "managed_apps_only" if self.managed_apps_only else "full",
                    "strategies": ["application"] if self.managed_apps_only else ["engineering", "repository", "application"],
                    **({} if self.managed_apps_only else {"scoped_engineering": SCOPED_ENGINEERING,
                                                         "engineering_explore": ENGINEERING_EXPLORE,
                                                         "web_build_preflight": WEB_BUILD_PREFLIGHT})}
        if operation == "checkout.status":
            if args:
                raise ExecutionError("invalid_arguments", "Checkout availability takes no arguments")
            if self.managed_apps_only or self.repository_catalog is None:
                return {"available": False, "checkout": None}
            from .pinned_checkout import PinnedCheckout
            checkout = PinnedCheckout(self.repository_catalog, project, None, cancel,
                                      project_root=self.root / "projects" / key)
            return checkout.status()
        if self.managed_apps_only and not operation.startswith("application."):
            raise ExecutionError("capability_denied", "This broker serves only managed applications")
        if operation.startswith("application."):
            with self._app_init:
                if self.applications is None:
                    from .app_runtime import AppRuntime
                    self.applications = AppRuntime(self.root / "applications")
            if operation == "application.export":
                from .app_package import build_release
                if set(args) != {"revision"} or not self.delivery:
                    raise ExecutionError("invalid_arguments", "Export requires the current application revision and delivery service")
                current = self.applications.dispatch(project, "application.inspect", {})
                if current["spec"] is None or args["revision"] != current["revision"]:
                    raise ExecutionError("conflict", "The approved application revision changed")
                files, release_id = build_release(current["spec"])
                return {"revision": current["revision"], "release_id": release_id,
                        "delivery": self.delivery.publish(project, files, entry=None)}
            return self.applications.dispatch(project, operation, args)
        if operation in {"learning.repair_probe", "learning.repair_grade"}:
            from .learning_repair import dispatch

            return dispatch(project, operation, args, self.sandbox, cancel)
        if operation == "browser.snapshot":
            return self._inspect_snapshot(project, args, cancel)
        if operation == "knowledge.parse":
            from .knowledge import parse_isolated

            return parse_isolated(self.sandbox, args, cancel)
        if operation == "engineering.deliver":
            return self._deliver(project, args, cancel)
        if operation == "engineering.reopen":
            value = EngineeringScope.model_validate(args)
            if value.conversation is None or value.revision is None:
                raise ExecutionError("invalid_arguments", "A conversation and verified revision are required.")
            snapshot = self._engineering_revisions.read(project, value.conversation, value.revision)
            with self._tickets_lock:
                return self._publish_revision(project, value.conversation, value.revision, snapshot, cancel)
        if operation == "engineering.source" and args.get("revision") and not args.get("base"):
            value = ReadEngineering.model_validate(args)
            value.validate_binding()
            snapshot = self._engineering_revisions.read(project, value.conversation, value.revision)
            return self._engineering_source(snapshot.sources, value.paths)
        deps = self.dependencies(self.root / "dependencies" / key)
        if operation == "dependency.fetch":
            if set(args) != {"url", "sha256", "confirmation"}:
                raise ExecutionError("invalid_arguments", "Provide the approved URL, digest and confirmation")
            return deps.fetch(**args)
        workspace = self.workspace_factory(self.root / "projects" / key)
        from . import development
        cache = self.development_cache(self.root / "development-dependencies" / key)
        if operation.startswith(("checkout.", "repository.")):
            from .pinned_checkout import PinnedCheckout, CheckoutSandbox
            checkout = PinnedCheckout(self.repository_catalog, project, workspace, cancel,
                                      project_root=self.root / "projects" / key)
        if operation == "checkout.run":
            from .pinned_checkout import Pin
            value = Pin.model_validate(args)
            if not checkout.database.is_file():
                raise ExecutionError("checks_unavailable", "Attach a pinned checkout first")
            return checkout.registered_check(self.sandbox, value.commit)
        if operation == "checkout.export_adopted":
            wheels = development.LockedDependencies(workspace, cache, self.sandbox, deps).wheels()
            return checkout.export_adopted(args, wheels)
        if operation.startswith("checkout."):
            return checkout.dispatch(operation, args)
        if operation.startswith("environment."):
            return development.dispatch(self, project, workspace, cache, operation, args, cancel)
        if operation == "repository.pinned_lookup":
            return checkout.model_lookup(args)
        if operation == "repository.inspect":
            # Inspection must remain possible before an administrator grants acquisition.
            # A grant changing the verified wheel set produces a new source-and-wheel base.
            original = workspace.snapshot()
            plan = development.inspect(original, cache, self.sandbox)
            from .repository_checks import inspect as inspect_repository
            wheels = development.selected_wheels(original, cache, self.sandbox, deps, inspection=plan)
            result = inspect_repository(original, source_revision(original, wheels), args, framework=checkout.framework())
            visible = visible_sources({row["path"]: original[row["path"]] for row in result["files"]})
            result["development"] = development.agent_summary(
                plan, restricted_to=visible if len(visible) != len(original) else None)
            if pinned := checkout.context():
                result["checkout"] = pinned
            return result
        if operation.startswith("repository."):
            from .repository_checks import dispatch_repository

            dependency_view = development.LockedDependencies(workspace, cache, self.sandbox, deps)
            sandbox = self.sandbox
            if operation == "repository.verify" and checkout.context():
                sandbox = CheckoutSandbox(checkout, sandbox)
            if operation in {"repository.review", "repository.adopt"}:
                checkout.assert_current_review(args)
            framework = checkout.framework() if operation in {"repository.verify", "repository.explore"} else None
            result = dispatch_repository(operation, workspace, dependency_view, sandbox, args, cancel, framework=framework)
            if operation == "repository.verify" and isinstance(sandbox, CheckoutSandbox):
                if sandbox.receipt is None:
                    raise ExecutionError("checks_unavailable", "The verifier did not run the complete pinned tree")
                result["checkout"] = sandbox.receipt
                if result.get("ok") and result.get("adoption"):
                    checkout.remember_full_check(result["adoption"], sandbox.receipt)
            return result
        if operation == "knowledge.scan":
            from .knowledge import scan_repository

            return scan_repository(workspace, args)
        if operation in _WORKSPACE_OPS:
            return workspace.invoke(operation, args)
        if operation == "browser.check":
            from .browser import BrowserCheck

            value = BrowserCommand.model_validate(args)
            check = BrowserCheck.model_validate(value.check)
            action = any(step.type == "fill_click_read_number" for step in check.actions)
            value.validate_binding(value.worktree)
            if value.revision is not None:
                if not action:
                    raise ExecutionError("invalid_arguments", "A retained page requires a page interaction")
                snapshot = self._engineering_revisions.read(project, value.conversation, value.revision)
                files = snapshot.delivered
                if snapshot.checks.get("web_build"):
                    files = {path: files[path] for path in snapshot.checks["build_outputs"]}
                target = snapshot.checks.get("browser") or {}
                path = target.get("path", "/")
                if (target.get("server") != "static" or snapshot.checks.get("service") is not None
                        or not checked_document(files, snapshot.entry, path)
                        or check.entry not in {".", target["entry"]} or check.path not in {"/", path}):
                    raise ExecutionError("page_target_required", "Choose the page checked for this preview")
                check = check.model_copy(update={"entry": target["entry"], "path": path})
            else:
                files = workspace.snapshot(worktree=value.worktree)
                if action and "index.html" not in files:
                    raise ExecutionError("page_target_required", "Import an approved index.html into this project")
            wheels = development.selected_wheels(files, cache, self.sandbox, deps) if check.server == "python" else {}
            receipt, screenshot = self.browser(self.sandbox, files, check,
                                               wheels=wheels or None, cancel=cancel)
            if screenshot:
                receipt["screenshot"] = self.delivery.publish_screenshot(project, screenshot)
            return receipt
        if operation == "artifact.export":
            if set(args) - {"worktree"}:
                raise ExecutionError("invalid_arguments", "Invalid source export request")
            return self.delivery.publish(project, workspace.snapshot(worktree=args.get("worktree")), entry=None)
        if operation == "terminal.run":
            value = Terminal.model_validate(args)
            if value.argv[0] == "browser":
                raise ExecutionError("capability_denied", "Browser verification requires the typed browser strategy")
            if value.argv[0] == "document-parser":
                raise ExecutionError("capability_denied", "Document extraction requires a dedicated typed broker operation")
            for path in value.artifacts:
                source_path(path)
            files = workspace.snapshot(worktree=value.worktree)
            wheels = development.selected_wheels(files, cache, self.sandbox, deps) if value.argv[0] == "python" else {}
            if value.argv[0] == "npm" and claims_web_build(files):
                raise ExecutionError("capability_denied", "Use the registered web build instead of package scripts")
            result = self.sandbox.run(files, tuple(value.argv), artifacts=tuple(value.artifacts),
                                      timeout=22, cancel=cancel, wheels=wheels or None)
            receipt = self._command_receipt(value.argv, result)
            if result.artifacts and result.exit_code == 0:
                receipt["delivery"] = self.delivery.publish(project, result.artifacts)
            return receipt
        if operation == "engineering.inspect":
            value = InspectEngineering.model_validate(args)
            value.validate_binding(value.worktree, fresh=value.fresh)
            if value.preflight:
                check = getattr(self.sandbox, "check_available", None)
                if check is not None:
                    check()
            snapshot = self._engineering_revisions.read(project, value.conversation, value.revision) if value.revision else None
            files = {} if value.fresh else snapshot.sources if snapshot else workspace.snapshot(worktree=value.worktree)
            plan = development.inspect(files, cache, self.sandbox)
            wheels = {} if value.fresh else development.selected_wheels(files, cache, self.sandbox, deps, inspection=plan)
            visible = visible_sources(files)
            result = self._inspect(files, wheels, visible)
            result["development"] = engineering_environment(files, visible, plan, wheels, self.sandbox)
            if value.worktree is None:
                result["engineering_explore"] = ENGINEERING_EXPLORE
                needs_web = value.check_web_builds or bool(claims_web_build(files))
                if value.preflight and not needs_web:
                    result["web_builds"] = []
                else:
                    result["web_builds"] = development.available_web_builds(
                        self.sandbox, preflight=value.preflight, cancel=cancel)
                    if value.preflight:
                        result["web_build_preflight"] = WEB_BUILD_PREFLIGHT
            if claims_web_build(files) and plan["status"] != "supported":
                result["unsupported_web_build"] = True
            if snapshot:
                result.update(revision=value.revision, verification=snapshot.checks)
            return result
        if operation == "engineering.explore":
            return explore(self, project, workspace, cache, deps, ExploreEngineering.model_validate(args), cancel)
        if operation == "engineering.source":
            value = ReadEngineering.model_validate(args)
            value.validate_binding()
            if value.base is None:
                raise ExecutionError("invalid_arguments", "Read source at the inspected base or retained revision.")
            snapshot = self._engineering_revisions.read(project, value.conversation, value.revision) if value.revision else None
            files = snapshot.sources if snapshot else workspace.snapshot()
            wheels = development.selected_wheels(files, cache, self.sandbox, deps)
            if self._base(files, wheels) != value.base:
                raise ExecutionError("conflict", "Source files or approved dependencies changed during the run")
            return self._engineering_source(visible_sources(files), value.paths)
        if operation == "engineering.verify":
            value = Verify.model_validate(args)
            value.validate_binding(value.worktree, fresh=value.fresh)
            if value.test_only and (value.edits or value.fresh):
                raise ExecutionError("invalid_arguments", "A test-only run requires existing source without edits.")
            snapshot = self._engineering_revisions.read(project, value.conversation, value.revision) if value.revision else None
            files = {} if value.fresh else snapshot.sources if snapshot else workspace.snapshot(worktree=value.worktree)
            wheels = {} if value.fresh else development.selected_wheels(files, cache, self.sandbox, deps)
            if self._base(files, wheels) != value.base:
                raise ExecutionError("conflict", "Source files or approved dependencies changed during the run")
            candidate = apply_edits(files, value.edits)
            require_visible(files)
            if value.edits:
                require_visible(candidate)
            if not value.test_only and candidate == files:
                raise ExecutionError("unchanged_source", "The proposed changes did not modify the source.")
            if "requirements.lock" in candidate:
                wheels = development.selected_wheels(candidate, cache, self.sandbox, deps)
            if issue := changed_dependency_failure(files, candidate, wheels):
                return {"ok": False, "commands": [], "browser": None, "error": issue}
            browser, cli, build_outputs = value.browser, value.cli, value.build_outputs
            expected_delivery = None
            browser_replays = list(snapshot.checks.get("browser_replays", ())) if snapshot else []
            if original_web := claims_web_build(files):
                if claims_web_build(candidate) != original_web or (snapshot and not value.test_only and not value.replay_previous_browser):
                    raise ExecutionError("capability_denied", "Retain the web build and its browser checks")
            if value.replay_previous_browser:
                if not snapshot or value.test_only or not browser or browser.get("server", "static") != "static":
                    raise ExecutionError("invalid_arguments", "Replay requires an edited retained static preview.")
                prior_browser = snapshot.checks.get("browser") or {}
                if prior_browser.get("server") != "static":
                    raise ExecutionError("invalid_arguments", "Replay requires a retained static browser plan.")
                browser_replays.append(prior_browser)
            if snapshot is not None and value.test_only:
                browser, cli, build_outputs = (snapshot.checks[key] for key in ("browser", "cli", "build_outputs"))
                cli = CliCheck.model_validate(cli) if cli else None
                expected_delivery = fingerprint(snapshot.delivered)
            result = self._verify(project, candidate, browser, build_outputs, wheels, cancel,
                                  cli=cli, test_only=value.test_only, expected_delivery=expected_delivery,
                                  conversation=value.conversation, revision=value.revision,
                                  browser_replays=browser_replays)
            if result["ok"]:
                result["verification_sha256"] = verification_digest(project, args, browser_replays)
            return result
        raise ExecutionError("capability_denied", "The execution capability is unavailable")

    def _inspect_snapshot(self, project, args, cancel):
        from .browser import BrowserCheck

        value = BrowserSnapshot.model_validate(args)
        check = BrowserCheck.model_validate(value.check)
        if (check.server != "static" or check.entry != "." or "index.html" not in value.files
                or set(value.files) - {"index.html", "page-2.html", "page-3.html"}):
            raise ExecutionError("capability_denied", "Web snapshots require a bounded static browser job")
        snapshot = {name: html.encode("utf-8") for name, html in value.files.items()}
        if any(len(data) > 32_000 for data in snapshot.values()):
            raise ExecutionError("limit", "Web snapshot exceeded its size limit")
        observation, screenshot = self.browser(self.sandbox, snapshot, check, cancel=cancel)
        return {"observation": observation,
                "screenshot": self.delivery.publish_screenshot(project, screenshot) if screenshot else None}

    @staticmethod
    def _base(files, wheels):
        return source_revision(files, wheels)

    @staticmethod
    def _engineering_source(files, requested):
        paths = [source_path(path) for path in requested]
        if len(paths) != len(set(paths)) or any(path not in files for path in paths):
            raise ExecutionError("invalid_arguments", "Choose distinct files from the inspected revision.")
        budget = 40 * 1024
        rows = []
        for name in paths or sorted(files):
            data = files[name]
            row = {"path": name, "sha256": digest(data), "bytes": len(data)}
            if paths:
                try:
                    row["content"] = data[:budget].decode("utf-8", errors="ignore" if len(data) > budget else "strict")
                except UnicodeDecodeError:
                    row["binary"] = True
                else:
                    if len(data) > budget:
                        row["truncated"] = True
                    budget -= min(len(data), budget)
            rows.append(row)
        return {"files": rows}

    def _inspect(self, files, wheels, visible):
        manifest = []
        remaining = 6000
        for name, data in sorted(visible.items()):
            row = {"path": name, "sha256": digest(data), "bytes": len(data)}
            if remaining > 0:
                preview = data[:min(1200, remaining)]
                try:
                    row["excerpt"] = preview.decode("utf-8")
                    remaining -= len(preview)
                except UnicodeError:
                    pass
            manifest.append(row)
        return {"base": self._base(files, wheels), "files": manifest, "wheels": list(wheels),
                "symbols": search(visible, "*", "symbol")["matches"][:24],
                "dependencies": inspect_dependencies(visible)["manifests"][:8]}

    @staticmethod
    def _command_receipt(argv, result):
        return {"id": uuid.uuid4().hex, "argv": list(argv), "exit_code": result.exit_code,
                "duration_ms": result.duration_ms, "stdout": result.stdout[-4000:], "stderr": result.stderr[-4000:],
                "outputs": {path: digest(data) for path, data in result.artifacts.items()},
                **({"failure_stage": result.failure_stage} if getattr(result, "failure_stage", None) else {})}

    @staticmethod
    def _source_commands(files, outputs, *, require_tests):
        commands, test_commands = [], []
        if any(path.endswith(".py") for path in files):
            commands.append(PYTHON_BUILD)
            python_tests = [path for path in files if Path(path).name.startswith("test") and path.endswith(".py")]
            if python_tests:
                discover = ("python", "-m", "unittest", "discover")
                roots = {path.partition("/")[0] for path in python_tests}
                if len(roots) == 1 and roots <= {"test", "tests"}:
                    discover += ("-s", next(iter(roots)))
                test_commands.append(discover)
        scripts = [path for path in sorted(files) if path.endswith((".js", ".mjs", ".cjs"))]
        # Check every script under the project file cap and shared deadline. Keep
        # aggregate successful syntax logs bounded while retaining failure details.
        syntax_log_limit = min(4000, 32000 // max(1, len(scripts)))
        commands.extend(("node", "--check", path) for path in scripts)
        try:
            package = json.loads(files.get("package.json", b"{}"))
        except (ValueError, UnicodeError, RecursionError):
            package = {}
        package_scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if isinstance(package_scripts, dict) and package_scripts.get("test"):
            test_commands.append(("npm", "test"))
        if require_tests and not test_commands:
            raise ExecutionError("checks_unavailable", "No runnable Python or npm tests were found in the current workspace")
        commands.extend(test_commands)
        if outputs or isinstance(package_scripts, dict) and package_scripts.get("build"):
            commands.append(("npm", "run", "build"))
        return commands, test_commands, syntax_log_limit

    def _verify(self, project, sources, raw_browser, build_outputs, wheels, cancel, *, cli=None,
                test_only=False, expected_delivery=None, conversation=None, revision=None, browser_replays=()):
        from .browser import BrowserCheck, MAX_BROWSER_ACTIONS
        from .development import _test_counts, compile_web
        from .development_profiles import detect

        browser = BrowserCheck.model_validate(raw_browser) if raw_browser is not None else None
        if (browser and cli or not test_only and not (browser or cli)
                or browser and not browser.api_checks
                and not any(action.type in {"expect_text", "expect_text_exact", "click_expect_change"} for action in browser.actions)):
            raise ExecutionError("checks_unavailable", "A behavioral browser or CLI verification plan is required")
        replays = [BrowserCheck.model_validate(raw) for raw in browser_replays]
        # Budget the actual viewport checks. Multiple short replays can share the
        # existing capacity of two full plans, within the same overall deadline.
        replay_checks = sum(len(check.viewports) * (1 + len(check.actions) + int(check.require_responsive))
                            for check in replays)
        if replay_checks > 2 * 3 * (MAX_BROWSER_ACTIONS + 2):  # Two full plans at three widths each.
            raise ExecutionError("limit", "Retained browser checks exceed the verification budget.")
        if replays and (browser is None or browser.server != "static" or any(
            prior.server != "static" or prior.entry != browser.entry for prior in replays
        )):
            raise ExecutionError("invalid_arguments", "Retained checks must serve the same static entry.")
        files = dict(sources)
        outputs = tuple(source_path(path) for path in build_outputs)
        if (len(set(outputs)) != len(outputs) or any(not path.startswith("dist/") for path in outputs)
                or set(outputs).intersection(files)):
            raise ExecutionError("invalid_artifacts", "Build outputs must be new and confined to dist")
        web = None
        if claims_web_build(files):
            web = BUILDS.get(detect(files)["profile"])
            if not web:
                raise ExecutionError("unsupported_environment", "Use the reviewed web toolchain and exact lock")
            if (not browser or browser.server != "static" or browser.entry != web.entry or outputs != web.outputs):
                raise ExecutionError("invalid_artifacts", "Use the registered Web build outputs and static entry")
        if web:
            commands, test_commands = [web.build], []
        else:
            commands, test_commands, syntax_log_limit = self._source_commands(
                files, outputs, require_tests=test_only and not (browser or cli))
        receipts = []
        deadline = time.monotonic() + 65
        for argv in commands:
            expected = outputs if web or argv == ("npm", "run", "build") else ()
            try:
                timeout = self._check_timeout(deadline, 16)
                if web:
                    result = compile_web(self.sandbox, files, web.profile, timeout=timeout, cancel=cancel)
                else:
                    result = self.sandbox.run(files, argv, artifacts=expected, timeout=timeout, cancel=cancel,
                                              wheels=(wheels or None) if argv[0] == "python" else None)
            except RuntimeError as error:
                if expected and getattr(error, "code", None) == "invalid_snapshot":
                    return {"ok": False, "commands": receipts, "browser": None,
                            "error": "Requested build outputs are missing or unsafe"}
                raise
            receipts.append(self._command_receipt(argv, result))
            if not web and argv[:2] == ("node", "--check") and not result.exit_code:
                for stream in ("stdout", "stderr"):
                    receipts[-1][stream] = receipts[-1][stream][-syntax_log_limit:]
            if result.exit_code:
                return {"ok": False, "commands": receipts, "browser": None,
                        **({"error": "dependency_install_failed"}
                           if getattr(result, "failure_stage", None) == "dependency_install" else {})}
            if argv in test_commands and (argv[0] == "python" or test_only):
                counts, passed = _test_counts(result, argv)
                receipts[-1]["tests"] = counts
                if not passed:
                    return {"ok": False, "commands": receipts, "browser": None, "error": "test_count_unverified"}
            if expected:
                if set(result.artifacts) != set(expected):
                    return {"ok": False, "commands": receipts, "browser": None, "error": "missing_build_outputs"}
                files.update(result.artifacts)
                if sum(map(len, files.values())) > MAX_PROJECT_BYTES:
                    raise ExecutionError("limit", "The built project exceeds the snapshot size limit")
        browser_result, screenshot, entry = None, None, None
        response = {"ok": True, "commands": receipts, "browser": None}
        source_sha256 = fingerprint(files)
        if expected_delivery is not None and source_sha256 != expected_delivery:
            return dict(response, ok=False, error="rebuilt_digest_mismatch")
        prior_results = []
        if browser:
            served = {path: files[path] for path in outputs} if web else files
            if browser.server == "static":
                directory = "" if browser.entry == "." else f"{browser.entry}/"
                entry = directory + "index.html"
                paths = (path for plan in [browser, *replays]
                         for path in [plan.path, *(step.path for step in plan.actions if step.type == "navigate")])
                documents = (checked_document(served, entry, path) for path in paths)
                if error := preview_asset_error(served, directory, documents):
                    return dict(response, ok=False, error=error)
            for prior in replays:
                result, _ = self.browser(self.sandbox, served, prior, wheels=None, cancel=cancel,
                                         timeout=self._check_timeout(deadline, 35))
                prior_results.append(result)
                if not result["passed"]:
                    return dict(response, ok=False, error="retained_browser_replay_failed",
                                browser_replays=prior_results,
                                failed_replay_actions=[action.model_dump() for action in prior.actions])
            if prior_results:
                response["browser_replays"] = prior_results
            browser_result, screenshot = self.browser(
                self.sandbox, served, browser, wheels=(wheels or None) if browser.server == "python" else None,
                cancel=cancel, timeout=self._check_timeout(deadline, 35),
            )
            response.update(ok=browser_result["passed"], browser=browser_result)
            if browser.server == "static" and response["ok"] and not test_only and not checked_document(
                    served, entry, browser.path):
                return dict(response, ok=False, error="preview_entry_unavailable")
        elif cli:
            response.update(self._verify_cli(files, cli, wheels, cancel, receipts, deadline))
        if not response["ok"]:
            return response
        response["source_sha256"] = source_sha256
        if not test_only:
            checks = {"browser": browser.model_dump() if browser else None,
                      "cli": cli.model_dump() if cli else None, "build_outputs": build_outputs}
            if web:
                checks["web_build"] = {"profile": web.profile, "image": self.sandbox.image,
                                       "lock_sha256": digest(sources[web.lockfile])}
            if replays:
                checks["browser_replays"] = [prior.model_dump() for prior in replays]
            if (browser and browser.server != "static" and browser_result.get("isolated_backend") is True
                    and callable(getattr(self.sandbox, "start_private_service", None))):
                checks["service"] = {"image": self.sandbox.image,
                                     "wheels_sha256": fingerprint(wheels if browser.server == "python" else {})}
            response["archive_sha256"] = digest(_zip(files))
            if conversation:
                response["revision"] = self._engineering_revisions.identity_for(
                    project, conversation, revision, source_sha256, entry, checks,
                )
            response["ticket"] = self._remember_verified(project, files, entry, screenshot, source=sources, checks=checks,
                                                         conversation=conversation, revision=revision)
        return response

    @staticmethod
    def _check_timeout(deadline, maximum):
        timeout = min(maximum, deadline - time.monotonic())
        if timeout < 1:
            raise ExecutionError("sandbox_timeout", "Verification reached its sandbox time limit")
        return timeout

    def _verify_cli(self, files, check, wheels, cancel, receipts, deadline):
        argv = (check.runtime, check.entry)
        try:
            result = self.sandbox.run(check.stage(files), argv, artifacts=tuple(check.outputs),
                                      timeout=self._check_timeout(deadline, 16),
                                      cancel=cancel, wheels=(wheels or None) if check.runtime == "python" else None)
        except ExecutionError as error:
            if error.code not in {"cli_entry_missing", "cli_fixture_conflict"}:
                raise
            return {"ok": False, "error": error.code}
        except RuntimeError as error:
            if getattr(error, "code", None) != "invalid_snapshot":
                raise
            return {"ok": False, "error": "cli_outputs_missing_or_unsafe"}
        receipts.append(self._command_receipt(argv, result))
        evidence = check.evaluate(result)
        error = "dependency_install_failed" if getattr(result, "failure_stage", None) == "dependency_install" \
            else "cli_assertion_failed"
        return {"ok": evidence["passed"], "cli": evidence,
                **({"error": error} if not evidence["passed"] else {})}

    def _remember_verified(self, project, files, entry, screenshot, *, source, checks, conversation, revision):
        with self._tickets_lock:
            self._prune_tickets()
            if sum(record.snapshot is not None for record in self._tickets.values()) >= 8:
                raise ExecutionError("limit", "The broker verification queue is full")
            if len(self._tickets) >= 64:
                oldest = next(key for key, record in self._tickets.items() if record.snapshot is None)
                del self._tickets[oldest]
            ticket = uuid.uuid4().hex
            self._tickets[ticket] = _EngineeringTicket(
                time.monotonic() + _TICKET_TTL, project, conversation,
                EngineeringRevision(source, files, entry, screenshot, checks, revision),
            )
            return ticket

    def _prune_tickets(self):
        now = time.monotonic()
        for key, record in list(self._tickets.items()):
            if record.deadline <= now:
                del self._tickets[key]

    def _start_verified_service(self, project, snapshot, cancel, revision_scope=None, *,
                                lifetime=PREVIEW_SECONDS, expires_at=None):
        from .browser import BrowserCheck
        from .development import selected_wheels
        from .sandbox import SandboxError

        descriptor = snapshot.checks.get("service")
        if descriptor is None:
            return None
        if getattr(self.sandbox, "image", None) != descriptor.get("image"):
            raise ExecutionError("digest_mismatch", "The installed service image differs from the verified image.")
        if not callable(getattr(self.sandbox, "start_private_service", None)):
            raise ExecutionError("service_unavailable", "This broker cannot start a private service.")
        browser = BrowserCheck.model_validate(snapshot.checks["browser"])
        wheels = {}
        if browser.server == "python":
            key = digest(project.encode())
            deps = self.dependencies(self.root / "dependencies" / key)
            cache = self.development_cache(self.root / "development-dependencies" / key)
            wheels = selected_wheels(snapshot.sources, cache, self.sandbox, deps)
        if fingerprint(wheels) != descriptor["wheels_sha256"]:
            raise ExecutionError("digest_mismatch", "The approved service dependencies differ from the verified bundle.")
        options = {}
        lease = None
        try:
            if revision_scope:
                keys = (project, *revision_scope)
                lease = self._engineering_revisions.claim_service(*keys)
                options = {"state": self._engineering_revisions.read_service_state(*keys),
                           "checkpoint": lambda state: self._engineering_revisions.save_service_state(*keys, state),
                           "finished": lambda fd=lease: os.close(fd)}
            if expires_at is not None:
                options["expires_at"] = expires_at
            service = self.sandbox.start_private_service(snapshot.delivered, browser, lifetime=lifetime,
                                                         cancel=cancel, wheels=wheels or None, **options)
            lease = None  # The live service owns the exact revision fence.
            return service
        except SandboxError as error:
            raise ExecutionError(error.code, str(error)) from None
        finally:
            if lease is not None:
                os.close(lease)

    def _publish_snapshot(self, project, snapshot, cancel=None, revision_scope=None):
        if self.delivery is None:
            raise ExecutionError("delivery_unavailable", "The broker’s project delivery service is disabled.")
        def defer(*, on_open=False):
            return DeferredService(lambda lifetime, expires_at: self._start_verified_service(
                project, snapshot, None, revision_scope, lifetime=lifetime, expires_at=expires_at,
            ), on_open=on_open)

        actions = (snapshot.checks.get("browser") or {}).get("actions", ())
        browser_preview = bool(revision_scope and snapshot.checks.get("service") and any(
            action["type"] in {"click", "set_checked", "click_expect_change", "fill", "type_text"} for action in actions
        ))
        if browser_preview:
            service = defer(on_open=True)
        else:
            try:
                service = self._start_verified_service(project, snapshot, cancel, revision_scope)
            except ExecutionError as error:
                if error.code != "service_capacity":
                    raise
                service = defer()
        preview_options = {}
        if snapshot.entry:
            path = snapshot.checks["browser"].get("path", "/")
            if path != "/" or snapshot.entry not in snapshot.delivered:
                preview_options["checked_path"] = path
        if any(observes_page_reload(check) for check in
               [snapshot.checks.get("browser"), *snapshot.checks.get("browser_replays", [])]):
            preview_options["isolated_storage"] = True
            if revision_scope is not None:
                conversation, revision = revision_scope
                binding = json.dumps([project, conversation, revision], separators=(",", ":"), ensure_ascii=True)
                preview_options["storage_scope"] = digest(binding.encode("ascii"))
        try:
            result = self.delivery.publish(project, snapshot.delivered, entry=snapshot.entry,
                                           screenshot=snapshot.screenshot, **preview_options,
                                           **({"service": service, "service_browser": browser_preview or getattr(service, "browser_page", False)}
                                              if service else {}))
        except BaseException as error:
            if service is not None:
                service.close(save=False)
            if isinstance(error, DeliveryCapacityError):
                raise
            if isinstance(error, RuntimeError):
                raise ExecutionError("delivery_unavailable", "The local preview and download service is busy or unavailable.") from None
            raise
        return dict(result, source_sha256=fingerprint(snapshot.delivered))

    def _publish_revision(self, project, conversation, revision, snapshot, cancel=None, *, allow_wait=False):
        now = time.monotonic()
        for key, (deadline, _) in list(self._engineering_publications.items()):
            if deadline <= now:
                del self._engineering_publications[key]
        key = (project, conversation, revision)
        if key in self._engineering_publications:
            cached = self._engineering_publications[key][1]
            if "service" not in cached:
                return cached
            status = self.delivery.private_link_status(cached["preview_url"])
            if status is not None:
                return dict(cached, service=status)
        try:
            result = self._publish_snapshot(project, snapshot, cancel, (conversation, revision))
        except DeliveryCapacityError as error:
            if not allow_wait or error.receipt is None:
                raise
            # Keep only the retained revision and its identity. The pending receipt holds no slot.
            return dict(error.receipt, revision=revision, parent_revision=snapshot.parent,
                        source_sha256=fingerprint(snapshot.delivered))
        result = dict(result, revision=revision, parent_revision=snapshot.parent)
        expires = result.get("service", {}).get("expires_seconds", PREVIEW_SECONDS)
        self._engineering_publications[key] = (time.monotonic() + expires, result)
        return result

    def _deliver(self, project, args, cancel=None):
        value = DeliverEngineering.model_validate(args)
        with self._tickets_lock:
            self._prune_tickets()
            record = self._tickets.get(value.ticket)
            if record is None or record.project != project or record.conversation != value.conversation:
                raise ExecutionError("review_expired", "The candidate needs fresh sandbox verification")
            if record.result is not None:
                return record.result
            snapshot = record.snapshot
            if value.conversation is None:
                result = self._publish_snapshot(project, snapshot, cancel)
            else:
                revision = self._engineering_revisions.retain(project, value.conversation, snapshot)
                retained = self._engineering_revisions.read(project, value.conversation, revision)
                result = self._publish_revision(project, value.conversation, revision, retained, cancel, allow_wait=True)
                if snapshot.screenshot != retained.screenshot:
                    # Re-verifying identical sources and checks reuses the immutable
                    # revision. Never present its older image as this ticket's proof.
                    result = dict(result)
                    result.pop("screenshot", None)
                    if snapshot.screenshot and result.get("download_url"):
                        try:
                            result["screenshot"] = self.delivery.publish_screenshot(project, snapshot.screenshot)
                        except DeliveryCapacityError:
                            pass  # Optional evidence cannot displace an active delivery.
            record.result = result
            record.snapshot = None
            return record.result


class UnixBroker:
    def __init__(self, broker):
        self.broker = broker
        self._slots = asyncio.Semaphore(2)
        self._connections = set()

    async def _dispatch_connected(self, request, disconnected, cancelled):
        async with self._slots:
            if disconnected.done():
                return
            job = asyncio.create_task(asyncio.to_thread(
                self.broker.dispatch, request.project, request.operation, request.arguments, cancel=cancelled,
            ))
            try:
                return await asyncio.shield(job)
            except asyncio.CancelledError:
                # Count an interrupted job against capacity until it has finished cleanup.
                cancelled.set()
                await asyncio.gather(job, return_exceptions=True)
                raise

    async def handle(self, reader, writer):
        if len(self._connections) >= 8:
            writer.close()
            return
        task = asyncio.current_task()
        self._connections.add(task)
        work = disconnected = None
        cancelled = threading.Event()
        try:
            async with asyncio.timeout(4):
                payload = await reader.readline()
                if not payload.endswith(b"\n"):
                    return
                request = Envelope.model_validate_json(payload)
            # Watch the connection before joining the queue so abandoned messages cannot dispatch.
            disconnected = asyncio.create_task(reader.read(1))
            work = asyncio.create_task(self._dispatch_connected(request, disconnected, cancelled))
            await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
            if disconnected.done():
                cancelled.set()
                return
            reply = {"version": VERSION, "result": work.result()}
        except (ValidationError, ValueError, TypeError, RecursionError, TimeoutError):
            reply = {"version": VERSION, "error": {"code": "invalid_arguments", "message": "Invalid broker request"}}
        except (ExecutionError, KeyError, PermissionError, OSError, RuntimeError) as error:
            # Only structured broker and sandbox errors carry public messages.
            code = error.code if hasattr(error, "code") else "execution_failed"
            message = str(error) if hasattr(error, "code") else "The broker operation could not be completed"
            reply = {"version": VERSION, "error": {"code": code, "message": message}}
            if isinstance(error, ExecutionError) and error.category:
                reply["error"]["category"] = error.category
        finally:
            if isinstance(disconnected, asyncio.Task):
                disconnected.cancel()
            if work is not None and (cancelled.is_set() or not work.done()):
                cancelled.set()
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            if disconnected is not None:
                await asyncio.gather(disconnected, return_exceptions=True)
            # The disconnect path returns without writing a reply.
            if cancelled.is_set() or "reply" not in locals():
                writer.close()
                self._connections.discard(task)
        if "reply" not in locals() or cancelled.is_set():
            return
        try:
            async with asyncio.timeout(4):
                try:
                    frame = encode(reply)
                except ExecutionError:
                    frame = encode({"version": VERSION, "error": {"code": "limit", "message": "Broker reply exceeded its limit"}})
                writer.write(frame)
                await writer.drain()
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()
            self._connections.discard(task)

    async def shutdown(self):
        tasks = tuple(self._connections)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        applications = getattr(self.broker, "applications", None)
        if applications is not None:
            await asyncio.to_thread(applications.close)


async def serve(broker, path, *, compose_tls=None):
    with broker_lease(broker.root):
        await _serve(broker, path, compose_tls=compose_tls)


async def _serve(broker, path, *, compose_tls=None):
    parent = path.parent
    if (not path.is_absolute() or len(os.fsencode(path)) > 100 or not parent.is_dir()
            or parent.is_symlink() or parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077):
        raise ValueError("Use a short absolute socket path inside an owner-only directory")
    if os.path.lexists(path):
        raise ValueError("Execution broker socket path already exists")
    endpoint = UnixBroker(broker)
    server = await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT)
    path.chmod(0o600)
    original = path.stat().st_ino
    finished = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, finished.set)
    try:
        async with AsyncExitStack() as listeners:
            await listeners.enter_async_context(server)
            if compose_tls is not None:
                port, context = compose_tls
                tcp = await asyncio.start_server(endpoint.handle, "127.0.0.1", port, ssl=context,
                                                 ssl_handshake_timeout=3, limit=FRAME_LIMIT)
                await listeners.enter_async_context(tcp)
            await finished.wait()
    finally:
        await endpoint.shutdown()
        if path.exists() and path.stat().st_ino == original:
            path.unlink()


def main():
    import ssl

    from .delivery import DeliveryService

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path)
    profile = parser.add_mutually_exclusive_group(required=True)
    profile.add_argument("--image", help="Immutable OCI execution image for the full broker")
    profile.add_argument("--managed-apps-only", action="store_true",
                         help="Serve trusted declarative applications without an OCI engine")
    parser.add_argument("--engine", choices=("docker", "podman"))
    parser.add_argument("--registry-proxy", help="Explicit credential-free proxy for approved development wheel downloads")
    parser.add_argument("--repository-catalog", type=Path, help="Operator-managed directory of per-project bare Git mirrors")
    parser.add_argument("--compose-tls-dir", type=Path, help="Private server TLS directory for Docker Desktop")
    parser.add_argument("--compose-tls-port", type=int, default=18782, help="Mac loopback-only Compose broker port")
    parser.add_argument("--desktop-telemetry", action="store_true",
                        help="Allow the Desktop app to request bounded Mac admission readings")
    parser.add_argument("--preview-port", type=int, default=0,
                        help="Initial loopback preview port. By default the broker chooses and retains one.")
    args = parser.parse_args()
    if not 0 <= args.preview_port <= 65535:
        parser.error("--preview-port must be between 0 and 65535")
    if args.desktop_telemetry and (args.managed_apps_only or sys.platform != "darwin"):
        parser.error("--desktop-telemetry requires the full Mac broker")
    compose_tls = None
    if args.compose_tls_dir is not None:
        if (args.managed_apps_only or sys.platform != "darwin" or not 1 <= args.compose_tls_port <= 65535
                or not args.compose_tls_dir.is_absolute()):
            parser.error("Compose TLS requires the full Docker Desktop broker and an absolute TLS directory")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cafile=str(args.compose_tls_dir / "ca.crt"))
        context.load_cert_chain(args.compose_tls_dir / "cert.crt", args.compose_tls_dir / "key.pem")
        compose_tls = (args.compose_tls_port, context)
    if args.managed_apps_only and (args.engine or args.registry_proxy or args.repository_catalog):
        parser.error("The engine, package proxy and repository catalog require --image")
    if args.managed_apps_only and (os.geteuid() == 0 or not hasattr(os, "pidfd_open")):
        parser.error("--managed-apps-only requires a non-root Linux broker with pidfd support")
    os.umask(0o077)
    delivery = DeliveryService(port_file=args.root / "preview-port", port=args.preview_port)
    try:
        sandbox = None
        if args.image is not None:
            from .sandbox import ContainerSandbox
            sandbox = ContainerSandbox(engine=args.engine or "docker", image=args.image)
        cache_factory = DevelopmentCache
        if args.registry_proxy:
            from functools import partial
            from .development_cache import registry_transport
            cache_factory = partial(DevelopmentCache, transport_factory=partial(registry_transport, args.registry_proxy))
        broker = Broker(args.root, sandbox, delivery, development_cache=cache_factory, managed_apps_only=args.managed_apps_only,
                        repository_catalog=args.repository_catalog, desktop_telemetry=args.desktop_telemetry)
        asyncio.run(serve(broker, args.socket, compose_tls=compose_tls))
    finally:
        delivery.close()


if __name__ == "__main__":
    main()
