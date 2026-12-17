"""Launch a disposable loopback instance and test it using Chrome or Chromium and playwright-cli."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

import httpx

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def browser_stage(stage, scenario="-"):
    try:
        yield
    except Exception:
        # Only caller-supplied stage and scenario identifiers go to the receipt stream.
        print(f"RELAY_BROWSER_FAILURE {stage} {scenario}", flush=True)
        raise


def check_application_download(outcome, approved, private, admin):
    from scripts.accept_managed_crm import archive_grade

    # Only the hashes and size may leave the private harness. The href is a capability.
    _, found, body = outcome.partition("### Result\n")
    if not found:
        raise RuntimeError("Missing browser export result")
    receipt, _ = json.JSONDecoder().raw_decode(body.lstrip())
    link = receipt["link"]
    if (receipt["marker"] != "RELAY_APP_MANAGEMENT_PASS" or
            not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/d/[\w-]{43}/project\.zip", link, re.ASCII) or
            not (approved["revision"] == private["revision"] == receipt["revision"]) or
            type(receipt["bytes"]) is not int or not 0 < receipt["bytes"] <= 1024 * 1024):
        raise RuntimeError("Invalid application export receipt")
    data = bytearray()
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=8) as public:
            with public.stream("GET", link) as response:
                if response.status_code != 200 or response.headers.get("content-type") != "application/zip":
                    raise RuntimeError("Application release download unavailable")
                for chunk in response.iter_raw(chunk_size=65536):
                    if len(data) + len(chunk) > receipt["bytes"]:
                        raise RuntimeError("Application release exceeds its declared size")
                    data.extend(chunk)
    except (httpx.HTTPError, httpx.InvalidURL):
        raise RuntimeError("Application release transport failed") from None
    if len(data) != receipt["bytes"] or sha256(data).hexdigest() != receipt["digest"]:
        raise RuntimeError("Downloaded ZIP differs from its receipt")
    archive_grade(data, approved["spec"], receipt["revision"], receipt["release"],
                  [admin, *private["credentials"].values(), "מקרן כיתתי", "חצובה מקצועית"])
    return bytes(data)


def report_runtime(browser, cli_path, env):
    def version(executable):
        return subprocess.check_output(
            [executable, "--version"], env=env, text=True, stderr=subprocess.DEVNULL, timeout=10
        ).strip()

    browser_info = re.match(r"^(Google Chrome(?: for Testing)?|Chromium) ([0-9]+(?:\.[0-9]+){3})(?:\s|$)", version(browser))
    cli_version = version(cli_path)
    if not browser_info or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", cli_version):
        raise RuntimeError("Could not identify the installed browser and CLI versions")
    product = "Chromium" if browser_info[1] == "Chromium" else "Chrome"
    print(f"RELAY_BROWSER_RUNTIME {product} {browser_info[2]} {cli_version}", flush=True)


# Each task owns a disposable server, database, retained socket, CLI session and
# transport ledger. Keep callbacks that share state, including across restarts,
# in one task. Application verifies persistence through both design turns.
GROUPS = {
    "appearance": ["appearance.js"],
    "chat": ["chat-shell.js", "chat-history.js", "chat-plan.js", "chat-markdown.js"],
    "chat-streaming": ["chat-streaming.js"],
    "console": ["console.js"],
    "integrations": ["integrations.js"],
    "chat-research": ["chat-research.js", "chat-routing.js"],
    "knowledge": ["knowledge.js"],
    "automations": ["automations.js"],
    "workspace": ["workspace.js"],
    "intelligence": ["intelligence.js"],
    "platform": ["platform.js"],
    "repository": ["repository.js"],
    "development": ["development.js"],
    "application": ["application.js", "application-followup.js"],
    "skills": ["skills.js"],
    "lab-sequence": ["dynamic-evaluation.js", "laboratory.js"],
}


def ordered_cases(groups):
    return [scenario for group in groups for scenario in GROUPS[group]]


def check_inventory():
    # shell.js is a helper. local-page.js belongs to the installed-model gate.
    scenarios = {file.name for file in Path(__file__).parent.glob("*.js")} - {"shell.js", "local-page.js"}
    ordered = ordered_cases(GROUPS)
    if ("application-followup.js" in scenarios or set(ordered) != scenarios | {"application-followup.js"}
            or len(ordered) != len(set(ordered))):
        raise RuntimeError("Browser scenarios and continuity groups disagree")


def isolated_environment(root):
    # Keep browser sessions, command history and fixture credentials in this run.
    env = {name: os.environ[name] for name in ("PATH", "LANG", "LC_ALL", "TZ") if name in os.environ}
    env.update(XDG_CACHE_HOME=str(root / "cache"), XDG_CONFIG_HOME=str(root / "config"), NO_UPDATE_NOTIFIER="1")
    return env


def identify_runtime(browser, cli_path):
    with browser_stage("runtime"), TemporaryDirectory(prefix="relay-runtime-") as tmp:
        report_runtime(browser, cli_path, isolated_environment(Path(tmp).resolve()))


def run_all(args, browser, cli_path):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.regression.verification import finish, plan

    check_inventory()
    # The first three groups share the original database and restart points.
    # Keep saved-error rendering, native selection and the held SSE stream
    # free from competing Chrome sessions, including the appearance prelude.
    adaptive = args.flow == "adaptive"
    prefix = ("appearance", "chat", "chat-streaming")
    exclusive = tuple(GROUPS) if args.flow == "all" else prefix if adaptive else ("chat",)
    execution = plan("browser", GROUPS, workers=2, setup=0, exclusive=exclusive)
    ordered = [group for groups in execution.bins for group in groups]
    if (not 1 <= len(execution.bins) <= 2 or len(ordered) != len(GROUPS)
            or set(ordered) != GROUPS.keys()):
        raise RuntimeError("Invalid browser schedule")

    if args.flow == "all" and execution.bins != [list(GROUPS)]:
        raise RuntimeError("Invalid browser schedule")
    shared = args.flow == "all" or adaptive and len(execution.bins) == 1
    if shared:
        # On a one-worker plan, keep the complete original fixture order
        # even when the planner prioritizes a recent failure.
        execution.bins = [list(GROUPS)]

    started = time.monotonic()
    identify_runtime(browser, cli_path)
    setup = time.monotonic() - started
    stop = Event()

    def execute(flow, expected):
        local = argparse.Namespace(**vars(args))
        local.flow = flow
        completed = {}
        try:
            run_flow(local, browser, cli_path, completed)
            if list(completed) != expected:
                raise RuntimeError("Browser continuity group incomplete or reordered")
        except Exception:
            stop.set()
            print(f"RELAY_BROWSER_NONPASS_MS {int(1000 * (time.monotonic() - started))}", flush=True)
            raise
        return completed

    def worker(groups):
        records = {}
        for group in groups:
            if stop.is_set():
                break
            records.update(execute(group, GROUPS[group]))
        return records

    lanes = [list(lane) for lane in execution.bins]
    records = {}
    if shared:
        records = execute("all", ordered_cases(GROUPS))
    else:
        if len(lanes) == 2:
            if lanes[0][:len(exclusive)] != list(exclusive):
                raise RuntimeError("Invalid exclusive browser group")
            records = execute("prelude" if adaptive else "chat", ordered_cases(exclusive))
            del lanes[0][:len(exclusive)]
        with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
            for completed in pool.map(worker, lanes):
                if records.keys() & completed.keys():
                    raise RuntimeError("Duplicate browser result")
                records.update(completed)
    if not finish(execution, records, setup=setup):
        raise RuntimeError("Browser validation failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cli", default="playwright-cli", help="Installed playwright-cli executable"
    )
    parser.add_argument("--browser-executable", help="Installed Google Chrome or Chromium executable")
    parser.add_argument("--mobile-screenshot", type=Path, help="Optional 390px Hebrew code conversation screenshot")
    parser.add_argument("--code-screenshot", type=Path, help="Optional Hebrew chat with a synthetic Markdown answer")
    parser.add_argument("--chat-visual-screenshot", type=Path, help="Optional Hebrew phone-width chat with synthetic visual data")
    parser.add_argument("--quote-screenshot", type=Path, help="Optional Hebrew chat with a quote attached to a draft")
    parser.add_argument("--login-screenshot", type=Path, help="Optional empty Hebrew login screen in dark mode")
    parser.add_argument("--home-screenshot", type=Path, help="Optional Hebrew chat welcome screenshot")
    parser.add_argument("--home-mobile-screenshot", type=Path, help="Optional Hebrew chat welcome screenshot at phone width")
    parser.add_argument("--work-tools-screenshot", type=Path, help="Optional Hebrew work tools screenshot at phone width")
    parser.add_argument("--plan-screenshot", type=Path, help="Optional expanded Hebrew execution plan screenshot")
    parser.add_argument("--task-trace-screenshot", type=Path, help="Optional desktop Hebrew task trace screenshot")
    parser.add_argument("--task-trace-mobile-screenshot", type=Path, help="Optional mobile dark Hebrew task trace screenshot")
    parser.add_argument("--plan-mobile-screenshot", type=Path, help="Optional Hebrew execution plan screenshot at 390px")
    parser.add_argument("--adaptive-plan-screenshot", type=Path, help="Optional Hebrew adaptive workflow screenshot")
    parser.add_argument("--screenshot", type=Path, help="Optional completed Hebrew conversation screenshot")
    parser.add_argument("--approval-mobile-screenshot", type=Path, help="Optional Hebrew search review on a phone")
    parser.add_argument("--approval-screenshot", type=Path, help="Optional Hebrew one-off web approval before confirmation")
    parser.add_argument("--chat-sources-screenshot", type=Path, help="Optional Hebrew chat with expanded cited sources")
    parser.add_argument("--source-preview-screenshot", type=Path, help="Optional Hebrew chat with a source preview open")
    parser.add_argument("--chat-sources-mobile-screenshot", type=Path, help="Optional Hebrew chat with cited sources at phone width")
    parser.add_argument("--research-screenshot", type=Path, help="Optional completed Hebrew research screenshot")
    parser.add_argument("--memory-screenshot", type=Path, help="Optional Hebrew project memory screenshot")
    parser.add_argument("--automation-screenshot", type=Path, help="Optional Hebrew scheduled workflow screenshot")
    parser.add_argument("--dynamic-screenshot", type=Path, help="Optional Hebrew dynamic evaluation screenshot")
    parser.add_argument("--learning-screenshot", type=Path, help="Optional mobile Hebrew local learning capture")
    parser.add_argument("--strategy-screenshot", type=Path, help="Optional mobile Auto/Deep selector capture")
    parser.add_argument("--workspace-screenshot", type=Path, help="Optional Hebrew workspace screenshot")
    parser.add_argument("--application-screenshot", type=Path, help="Optional synthetic equipment screenshot")
    parser.add_argument("--application-releases", type=Path, help="Fresh directory for the two verified equipment ZIPs")
    parser.add_argument("--intelligence-screenshot", type=Path, help="Optional English desktop Intelligence overview from fixtures")
    parser.add_argument("--intelligence-mobile-screenshot", type=Path, help="Optional Hebrew dark mobile simulators")
    parser.add_argument("--flow", choices=("all", "adaptive", "scheduled", "dashboards", "intelligence", "console", "chat", "chat-history", "chat-markdown", "chat-research", "chat-streaming", "plan", "appearance", "integrations", "automations", "workspace", "repository", "development", "application", "skills", "platform", "laboratory", "dynamic-evaluation"), default="all",
                        help="adaptive isolates independent groups after chat. scheduled experiments with isolated groups. all preserves the shared fixture. dashboards covers the general UI, chat and project dashboards.")
    args = parser.parse_args()
    if args.application_releases:
        if args.flow not in {"all", "application"}:
            parser.error("--application-releases requires --flow application or all")
        if os.path.lexists(args.application_releases):
            parser.error("--application-releases requires a fresh directory")
    cli_path = shutil.which(args.cli)
    if not cli_path:
        parser.exit(2, "BLOCKED: install @playwright/cli@0.1.25 and put playwright-cli on PATH.\n")
    cli_path = str(Path(cli_path).absolute())
    candidates = (args.browser_executable,) if args.browser_executable else (
        "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    )
    browser = next((path for name in candidates if (path := shutil.which(name))), None)
    if not browser:
        parser.exit(2, "BLOCKED: install Chrome or Chromium, or specify --browser-executable.\n")
    for target in (args.approval_mobile_screenshot, args.approval_screenshot, args.login_screenshot, args.intelligence_screenshot, args.intelligence_mobile_screenshot, args.dynamic_screenshot, args.mobile_screenshot, args.code_screenshot, args.quote_screenshot, args.home_screenshot, args.screenshot, args.research_screenshot, args.memory_screenshot, args.automation_screenshot,
                   args.workspace_screenshot, args.learning_screenshot, args.strategy_screenshot, args.application_screenshot,
                   args.plan_screenshot, args.plan_mobile_screenshot, args.chat_sources_screenshot,
                   args.chat_sources_mobile_screenshot, args.source_preview_screenshot, args.work_tools_screenshot, args.home_mobile_screenshot,
                   args.task_trace_screenshot, args.task_trace_mobile_screenshot, args.chat_visual_screenshot):
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
    if args.flow in {"all", "adaptive", "scheduled"}:
        run_all(args, browser, cli_path)
    else:
        identify_runtime(browser, cli_path)
        run_flow(args, browser, cli_path, {})


def run_flow(args, browser, cli_path, completed):
    # Include server and session prep in the next case, and teardown plus
    # postconditions (notably the real application preview) in the final case.
    boundary = time.monotonic()
    with TemporaryDirectory(prefix="relay-ui-") as tmp, closing(
        socket.socket()
    ) as sock:
        # macOS can expose its temporary directory through /var, a symlink.
        # Use the actual disposable directory so the broker can verify each ancestor.
        root = Path(tmp).resolve()
        child_env = isolated_environment(root)
        key = secrets.token_urlsafe(32)
        operator = secrets.token_urlsafe(32)
        viewer = secrets.token_urlsafe(32)
        old_secret = secrets.token_urlsafe(32)
        rotated_secret = secrets.token_urlsafe(32)
        transport_log = root / "transport.jsonl"
        lab_outbox = root / "lab-outbox"
        lab_outbox.mkdir(mode=0o700)
        lab_reviews = root / "lab-reviews.json"
        dynamic_reviews = root / "dynamic-reviews.json"
        lab_reviews.write_text(json.dumps({"version": 1, "items": [{
            "experiment": "e" * 32, "created_at": "2026-12-01T08:00:00Z", "recipe": "hebrew-tokenization",
            "state": "review", "baseline": 4, "candidate": 9, "cohort": 9, "regressions": 0,
        }]}))
        lab_reviews.chmod(0o600)
        settings = dict(
            DATA_DIR=str(root / "state"),
            RELAY_LAB_OUTBOX=str(lab_outbox),
            RELAY_LAB_REVIEW_FILE=str(lab_reviews),
            RELAY_DYNAMIC_EVAL_FILE=str(dynamic_reviews),
            MODEL_PROVIDER="mock",
            MODEL_MOCK_DELAY_MS="800",
            WORKBENCH_AGENT_PROFILES="",
            ADMIN_TOKEN=key,
            OPERATOR_TOKEN=operator,
            VIEWER_TOKEN=viewer,
        )
        # A source checkout's .env and any model credentials stay outside this isolated factory.
        shutil.copyfile(Path(__file__).with_name("integration_fixture.py"), root / "integration_fixture.py")
        factory = root / "browser_fixture.py"
        factory.write_text(
            "import os\nfrom pathlib import Path\nfrom backend.app import create_app\n"
            "from integration_fixture import IntegrationTransport\ndef app():\n    return create_app("
            + repr(settings)
            + f", integration_transport=IntegrationTransport(Path({str(transport_log)!r}), {rotated_secret!r}))\n"
            + "def intelligence():\n    from tests.browser.intelligence_fixture import create_intelligence_fixture\n"
            + f"    return create_intelligence_fixture({{**{settings!r}, 'DATA_DIR': {str(root / 'intelligence-state')!r}}})\n"
            + "def streaming():\n    from tests.browser.streaming_fixture import create_streaming_fixture\n"
            + f"    return create_streaming_fixture({settings!r})\n"
            + "def platform():\n    from tests.browser.platform_fixture import create_platform_fixture\n"
            + f"    return create_platform_fixture({settings!r})\n"
            + "def repository():\n    from tests.browser.repository_fixture import create_repository_fixture\n"
            + f"    return create_repository_fixture({settings!r})\n"
            + "def development():\n    from tests.browser.development_fixture import create_development_fixture\n"
            + f"    return create_development_fixture({settings!r})\n"
            + "def application():\n    from tests.browser.application_fixture import create_application_fixture\n"
            + f"    return create_application_fixture({settings!r})\n"
        )
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        config = root / ".playwright" / "cli.config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({
            "browser": {"browserName": "chromium", "launchOptions": {"executablePath": str(Path(browser).absolute())}},
            "network": {"allowedOrigins": [url]},
        }))
        def start_server(factory_name="app"):
            target = "browser_fixture:" + factory_name
            command = [sys.executable, "-m", "uvicorn", "--app-dir", str(root), "--factory", target,
                       "--fd", str(sock.fileno()), "--no-access-log", "--log-level", "warning"]
            process = subprocess.Popen(command, pass_fds=(sock.fileno(),), cwd=ROOT, env=child_env)
            try:
                with httpx.Client(trust_env=False, timeout=0.6) as client:
                    for _ in range(20):
                        try:
                            if client.get(url + "/healthz").status_code == 200:
                                return process
                        except httpx.TransportError:
                            pass
                        if process.poll() is not None:
                            raise RuntimeError("Server exited during startup")
                        time.sleep(0.1)
                raise RuntimeError("Server failed readiness")
            except BaseException:
                process.terminate()
                process.wait(timeout=10)
                raise

        with browser_stage("server_start"):
            server = start_server("streaming" if args.flow == "chat-streaming" else args.flow if args.flow in {
                "repository", "development", "application", "platform", "intelligence",
            } else "app")
        session = "relay-" + secrets.token_hex(5)

        def redact(message):
            for value in (key, operator, viewer, old_secret, rotated_secret):
                message = message.replace(value, "[fixture secret]")
            return re.sub(r"/d/[A-Za-z0-9_-]{43}/", "/d/[private]/", message)

        def cli(*parts):
            result = subprocess.run(
                [cli_path, "--session", session, *parts],
                cwd=root,
                env=child_env,
                text=True,
                capture_output=True,
                timeout=100,
            )
            if result.returncode or "### Error" in result.stdout:
                raise RuntimeError(redact(result.stderr + result.stdout)[-2400:])
            return result.stdout

        def close_chrome(scenario="-"):
            with browser_stage("browser_close", scenario):
                try:
                    cli("close")
                except RuntimeError as error:
                    if "Session closed" not in str(error):
                        raise

        def open_chrome(*, fresh=False, factory_name="app", scenario="-"):
            nonlocal server, session
            if fresh:
                close_chrome(scenario)
                # Keep the disposable database and reset per-process request windows between
                # independent scenarios, without changing the app's production request limits.
                with browser_stage("server_restart", scenario):
                    server.terminate()
                    server.wait(timeout=10)
                    server = start_server(factory_name)
                session = "relay-" + secrets.token_hex(5)
            with browser_stage("browser_open", scenario):
                cli("open", url, "--config", str(config))
                cli("snapshot")

        def verify_flow(filename, marker, **fixtures):
            nonlocal boundary
            identity = "application-followup.js" if fixtures.get("FIXTURE_FOLLOWUP") else filename
            if identity in completed:
                raise RuntimeError("Duplicate browser scenario")
            print(f"RELAY_BROWSER_SCENARIO {filename}", flush=True)
            with browser_stage("scenario", filename):
                flow = root / filename
                # playwright-cli evaluates the callback as an expression inside parentheses.
                source = Path(__file__).with_name(filename).read_text().strip().removesuffix(";")
                source = source.replace("BROWSER_SHELL", Path(__file__).with_name("shell.js").read_text().strip())
                for placeholder, value in fixtures.items():
                    source = source.replace(placeholder, json.dumps(value))
                flow.write_text(source)
                result = cli("run-code", "--filename", str(flow))
                outcome = result.split("### Ran Playwright code")[0]
                if marker not in outcome:
                    raise RuntimeError(f"Chrome scenarios did not complete: {redact(outcome)[:1200]}")
                now = time.monotonic()
                completed[identity] = {"seconds": now - boundary, "outcome": "passed"}
                boundary = now
                return outcome

        def verify_integrations():
            scenario = "integrations.js"
            verify_flow(
                scenario, "RELAY_INTEGRATIONS_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                FIXTURE_OPERATOR_KEY=operator, FIXTURE_OLD_SECRET=old_secret, FIXTURE_NEW_SECRET=rotated_secret,
                FIXTURE_INTEGRATION_SCREENSHOT_PATH=str(args.research_screenshot.resolve()) if args.research_screenshot else None,
            )
            with browser_stage("project_library", scenario):
                with httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                    notes = client.get("/api/projects/integration-lab/knowledge").raise_for_status().json()
                    if not any("exactly 17 brown birds" in item.get("content", "") for item in notes):
                        raise RuntimeError("Cited report was not saved to the selected project library")
            with browser_stage("transport_ledger", scenario):
                requests = [json.loads(line) for line in transport_log.read_text().splitlines()]
                calls = [(host, path) for host, path, _ in requests]
                if calls != [
                    ("example.com", "/health"), ("en.wikipedia.org", "/w/api.php"),
                    ("en.wikipedia.org", "/wiki/Relay_fixture"),
                    ("api.github.com", "/repos/relay-fixture/samples/issues/8"),
                    ("api.github.com", "/repos/relay-fixture/samples/branches/main"),
                    ("api.github.com", "/repos/relay-fixture/samples/branches/relay%2Fsample"),
                    ("api.github.com", "/repos/relay-fixture/samples/compare/" + "1a" * 20 + "..." + "2b" * 20),
                ]:
                    raise RuntimeError("Denied or unexpected calls reached the fixture transport")
            print("Chrome E2E passed: project integration lifecycle, credential rotation and redaction, role boundaries, "
                  "approve and deny, cited research saved to the project library, and mobile Hebrew and English (fixture transport).")

        def verify_automations():
            verify_flow(
                "automations.js", "RELAY_AUTOMATION_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                FIXTURE_AUTOMATION_SCREENSHOT_PATH=(str(args.automation_screenshot.resolve())
                                                    if args.automation_screenshot else None),
            )
            print("Chrome E2E passed: reviewed schedules, conditional checkpoints, notifications, per-workflow "
                  "and global controls, signed webhook deduplication, unattended timer, lab schedule review, "
                  "and Hebrew/English mobile.")

        def verify_platform():
            verify_flow("platform.js", "RELAY_PLATFORM_BROWSER_PASS", FIXTURE_OPERATOR_KEY=operator, FIXTURE_VIEWER_KEY=viewer)
            print("Chrome E2E passed: scoped project goal launch and recovery, saved conversation memory, measured "
                  "usage, broker source browsing and ZIP, scripted terminal receipt, viewer boundaries, "
                  "English and Hebrew on desktop and mobile (Mock model).")

        def verify_workspace():
            verify_flow(
                "workspace.js", "RELAY_WORKSPACE_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                FIXTURE_OPERATOR_KEY=operator, FIXTURE_VIEWER_KEY=viewer,
                FIXTURE_WORKSPACE_SCREENSHOT_PATH=(str(args.workspace_screenshot.resolve())
                                                   if args.workspace_screenshot else None),
            )
            print("Chrome E2E passed: unified bilingual workspace, project-scoped work and approvals, "
                  "linked task and conversation evidence, scheduler state, measured usage, "
                  "scheduled work and administrator-only lab review projection (Mock and local fixtures).")

        def verify_repository():
            # The script entry point starts with tests/browser on sys.path.
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from scripts.accept_repository_model import REPAIR, seed
            from tests.browser.repository_fixture import seed_checkout

            async def seed_repository():
                async with httpx.AsyncClient(base_url=url, headers={"Authorization": "Bearer " + key},
                                             trust_env=False) as client:
                    await seed(client)
                    (await client.post("/api/projects", json={"id": "catalog-demo", "title": "Catalog demo"})).raise_for_status()

            asyncio.run(seed_repository())
            verify_flow("repository.js", "RELAY_REPOSITORY_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                        FIXTURE_OPERATOR_KEY=operator, FIXTURE_REPAIR=REPAIR, FIXTURE_COMMIT=seed_checkout(root))
            print("Browser E2E passed: repository instructions, scoped submission, verification receipts, "
                  "operator review, administrator adoption and rollback (fixture model and sandbox).")

        def verify_development():
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from tests.browser.development_fixture import FIXTURE_SHA, project_files, react_files
            verify_flow("development.js", "RELAY_DEVELOPMENT_BROWSER_PASS", FIXTURE_ADMIN_KEY=key,
                        FIXTURE_OPERATOR_KEY=operator, FIXTURE_VIEWER_KEY=viewer,
                        FIXTURE_REACT_FILES={path: data.decode() for path, data in react_files().items()},
                        FIXTURE_DIGEST=FIXTURE_SHA, FIXTURE_PROJECT_FILES=project_files())
            print("Browser E2E passed: environment detection, exact one-use dependency review, role boundaries "
                  "and build receipts (synthetic catalog, fixture registry transport and sandbox).")

        def verify_application():
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from scripts.check_application_preview import access, chromium_check
            from tests.browser.application_fixture import INITIAL, FOLLOWUP, PROJECT
            row_id = None
            prior_revision = None
            releases = []
            try:
                for followup, goal in ((False, INITIAL), (True, FOLLOWUP)):
                    outcome = verify_flow("application.js", "RELAY_APP_MANAGEMENT_PASS", FIXTURE_ADMIN_KEY=key,
                                          FIXTURE_FOLLOWUP=followup, FIXTURE_GOAL=goal, FIXTURE_BASE=prior_revision)
                    private = access(url, PROJECT, key)
                    with httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                        approved = client.post(f"/api/projects/{PROJECT}/engineering/actions",
                                               json={"operation": "application.inspect", "arguments": {}}).raise_for_status().json()
                    releases.append(check_application_download(outcome, approved, private, key))
                    prior_revision = private["revision"]
                    result = chromium_check(ROOT / "tests/browser/application_records.cjs", cli_path, browser,
                                            {"url": private["url"], **private["credentials"],
                                             "followup": followup, "row_id": row_id})
                    if result.get("verified") is not True or not result.get("row_id"):
                        raise RuntimeError("Equipment records failed verification")
                    row_id = result["row_id"]
                target = root / "equipment-screenshots"
                checked = subprocess.run(
                    [sys.executable, "-m", "scripts.check_application_preview", "--relay-url", url,
                     "--project", PROJECT, "--output", str(target), "--browser-executable", browser, "--cli", cli_path],
                    cwd=ROOT, env={**child_env, "ADMIN_TOKEN": key}, text=True, capture_output=True, timeout=100)
                if checked.returncode or json.loads(checked.stdout).get("verified") is not True:
                    raise RuntimeError("Reader preview check did not pass: " + redact(checked.stderr)[:200])
                if args.application_screenshot:
                    shutil.copyfile(target / "desktop.png", args.application_screenshot)
            finally:
                route = f"/api/projects/{PROJECT}/engineering"
                body = {"operation": "application.stop", "arguments": {}}
                with httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                    status = client.post(route + "/actions", json={**body, "operation": "application.status"})
                    if status.is_success and status.json().get("status") == "running":
                        token = client.post(route + "/approval", json=body).raise_for_status().json()["approval"]
                        client.post(route + "/actions", json={**body, "approval": token}).raise_for_status()
            if args.application_releases:
                args.application_releases.mkdir(mode=0o700, parents=True, exist_ok=False)
                created = []
                try:
                    for version, archive in enumerate(releases, start=1):
                        path = args.application_releases / f"equipment-v{version}.zip"
                        with path.open("xb") as file:
                            created.append(path)
                            file.write(archive)
                except BaseException:
                    for path in created:
                        path.unlink()
                    args.application_releases.rmdir()
                    raise
            for version, archive in enumerate(releases, start=1):
                print(f"RELAY_APP_RELEASE {version} {len(archive)} {sha256(archive).hexdigest()}")
            print("Browser E2E passed: two simulated Hebrew application design turns, approved revisions, real service, "
                  "Hebrew equipment CRUD, search and filters, editor/reader roles, restart persistence, "
                  "verified portable ZIP downloads, and desktop/mobile reader screenshots.")

        def verify_streaming():
            verify_flow("chat-streaming.js", "RELAY_CHAT_STREAMING_PASS", FIXTURE_ROLE_KEY=key)
            print("Chrome E2E passed: gated synthetic provider, formatted first chunk, reconnect, Markdown finalization and interruption.")

        def verify_chat_research():
            verify_flow("chat-research.js", "RELAY_CHAT_RESEARCH_PASS", FIXTURE_ROLE_KEY=key,
                        FIXTURE_APPROVAL_SCREENSHOT=str(args.approval_screenshot.resolve()) if args.approval_screenshot else None,
                        FIXTURE_SOURCES_SCREENSHOT=str(args.chat_sources_screenshot.resolve()) if args.chat_sources_screenshot else None,
                        FIXTURE_SOURCE_PREVIEW_SCREENSHOT=str(args.source_preview_screenshot.resolve()) if args.source_preview_screenshot else None,
                        FIXTURE_SOURCES_MOBILE_SCREENSHOT=str(args.chat_sources_mobile_screenshot.resolve()) if args.chat_sources_mobile_screenshot else None)
            open_chrome(fresh=True)
            verify_flow("chat-routing.js", "RELAY_CHAT_ROUTING_PASS", FIXTURE_ROLE_KEY=key, FIXTURE_OPERATOR_KEY=operator,
                        FIXTURE_REVIEW_MOBILE=str(args.approval_mobile_screenshot.resolve()) if args.approval_mobile_screenshot else None)
            requests = [json.loads(line) for line in transport_log.read_text().splitlines()]
            news = ["html.duckduckgo.com", "/html/", {"q": ["תספר לי חדשות מהיום"]}]
            following = ["html.duckduckgo.com", "/html/", {"q": ["Search the web for stork migration"]}]
            secondary_news = ["mwmbl.org", "/api/v1/search/", {"s": ["תספר לי חדשות מהיום"]}]
            news_calls = requests[requests.index(news):requests.index(following)]
            wider = ["www.bing.com", "/search", {"q": ["תספר לי חדשות מהיום"], "cc": ["il"], "setlang": ["he"]}]
            missing = ["www.bing.com", "/search", {"q": ["current ferry prices travel times between Northport Harbor Point"]}]
            if [request for request in requests if request[0] == "www.bing.com"] != [missing, wider]:
                raise RuntimeError("Unexpected order, count or scope of public index queries")
            if news_calls != [news, wider, secondary_news]:
                raise RuntimeError("Challenged current news reached an unexpected fallback destination")
            if requests[requests.index(following):] != [following, following]:
                raise RuntimeError("Repeated lookups escaped scope, or declined or disabled research sent a request")
            print("Chrome E2E passed: direct operator search, repeated queries, scoped reviews, disabled search, verified match scores, "
                  "mobile citations, keyboard disclosure and restored research history (fixture transport).")

        def verify_skills():
            verify_flow("skills.js", "RELAY_SKILL_BROWSER_PASS", FIXTURE_ADMIN_KEY=key,
                        FIXTURE_OPERATOR_KEY=operator, FIXTURE_VIEWER_KEY=viewer)
            print("Browser E2E passed: reviewed skill versions, validation, testing, discovery, execution, "
                  "project boundaries, disable and rollback (real SQLite, deterministic actions).")

        def verify_plan():
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from execution.delivery import _zip
            verify_flow("chat-plan.js", "RELAY_PLAN_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                        FIXTURE_REACT_ZIP=list(_zip({"src/App.tsx": b"export default () => <main>Votes</main>"})),
                        FIXTURE_PLAN_SCREENSHOT=str(args.plan_screenshot.resolve()) if args.plan_screenshot else None,
                        FIXTURE_MOBILE_PLAN_SCREENSHOT=str(args.plan_mobile_screenshot.resolve()) if args.plan_mobile_screenshot else None,
                        FIXTURE_ADAPTIVE_PLAN_SCREENSHOT=str(args.adaptive_plan_screenshot.resolve()) if args.adaptive_plan_screenshot else None)
            print("Chrome E2E passed: bilingual execution plan, adaptive recovery, recorded steps, independent verification, keyboard "
                  "disclosures, per-turn history and mobile light/dark layouts (synthetic saved-run responses).")

        def verify_markdown():
            verify_flow("chat-markdown.js", "RELAY_CHAT_MARKDOWN_PASS", FIXTURE_ROLE_KEY=key,
                        FIXTURE_MOBILE_SCREENSHOT_PATH=str(args.mobile_screenshot.resolve()) if args.mobile_screenshot else None,
                        FIXTURE_QUOTE_SCREENSHOT_PATH=str(args.quote_screenshot.resolve()) if args.quote_screenshot else None,
                        FIXTURE_CODE_SCREENSHOT_PATH=str(args.code_screenshot.resolve()) if args.code_screenshot else None,
                        FIXTURE_VISUAL_SCREENSHOT_PATH=str(args.chat_visual_screenshot.resolve()) if args.chat_visual_screenshot else None)
            print("Chrome E2E passed: Markdown, bounded visual replies and calculator, keyboard and touch selection, and multiple quoted replies "
                  "through retry and saved conversation history.")

        def verify_history():
            verify_flow("chat-history.js", "RELAY_CHAT_HISTORY_PASS", FIXTURE_ROLE_KEY=key, FIXTURE_OPERATOR_KEY=operator)

        def verify_chat():
            verify_flow("chat-shell.js", "RELAY_CHAT_SHELL_PASS", FIXTURE_ROLE_KEY=key,
                        FIXTURE_LOGIN_SCREENSHOT_PATH=str(args.login_screenshot.resolve()) if args.login_screenshot else None,
                        FIXTURE_HOME_SCREENSHOT_PATH=str(args.home_screenshot.resolve()) if args.home_screenshot else None,
                        FIXTURE_HOME_MOBILE_SCREENSHOT_PATH=str(args.home_mobile_screenshot.resolve()) if args.home_mobile_screenshot else None,
                        FIXTURE_WORK_TOOLS_SCREENSHOT_PATH=str(args.work_tools_screenshot.resolve()) if args.work_tools_screenshot else None)
            verify_history()
            verify_plan()
            # Markdown creates its own project and exercises fresh browser permissions.
            open_chrome(fresh=True)
            verify_markdown()
            print("Chrome E2E passed: chat-first entry, accessible motion, keyboard navigation, clipboard, "
                  "safe code rendering from a fixture answer, themes, multiline draft "
                  "and first-send recovery (real API, injected 503 and Mock inference).")

        def verify_intelligence():
            if args.flow != "intelligence":
                open_chrome(fresh=True, factory_name="intelligence")
            verify_flow("intelligence.js", "RELAY_INTELLIGENCE_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                        FIXTURE_VIEWER_KEY=viewer, FIXTURE_OPERATOR_KEY=operator,
                        FIXTURE_INTELLIGENCE_SCREENSHOT=str(args.intelligence_screenshot.resolve()) if args.intelligence_screenshot else None,
                        FIXTURE_INTELLIGENCE_MOBILE_SCREENSHOT=str(args.intelligence_mobile_screenshot.resolve()) if args.intelligence_mobile_screenshot else None)
            print("Chrome E2E passed: scoped Intelligence, period and failure states, comparison import, simulators and eight locale/theme/width combinations (synthetic ledger).")

        def verify_dynamic_evaluation():
            candidate = root / "strategy-candidate.json"
            candidate.write_text(json.dumps({"hypothesis": "Synthetic private candidate hypothesis", "settings": {
                "max_agents": 2, "max_parallel": 1, "max_replans": 0, "independent_review": True,
            }}), encoding="utf-8")
            for command in (["dynamic", "--profile", "standard", "--seed", "browser"],
                            ["dynamic", "--profile", "standard", "--seed", "browser"],
                            ["dynamic", "--profile", "quick", "--seed", "browser-other"],
                            ["dynamic-strategy-propose", "--candidate", str(candidate)],
                            ["dynamic-export", str(dynamic_reviews)]):
                subprocess.check_output([sys.executable, "-m", "lab", "--home",
                                         str(root / "dynamic-lab"), *command], cwd=ROOT,
                                        env=child_env, text=True, timeout=20)
            with httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                client.post("/api/automations/kill-switch", json={"enabled": True}).raise_for_status()
                schedules = "/api/projects/default/automations"
                definition = {"title": "Synthetic daily evaluation",
                              "trigger": {"kind": "calendar", "time": "08:00", "timezone": "Asia/Jerusalem"},
                              "steps": [{"id": "lab", "action": "lab.enqueue", "arguments": {"profile": "dynamic-standard"}}]}
                approval = client.post(schedules + "/review", json=definition).raise_for_status().json()
                client.post(schedules, json={key: approval[key] for key in ("definition", "approval")}).raise_for_status()
            verify_flow("dynamic-evaluation.js", "RELAY_DYNAMIC_EVALUATION_BROWSER_PASS",
                        FIXTURE_ADMIN_KEY=key, FIXTURE_OPERATOR_KEY=operator, FIXTURE_VIEWER_KEY=viewer,
                        FIXTURE_DYNAMIC_SCREENSHOT=str(args.dynamic_screenshot.resolve()) if args.dynamic_screenshot else None)
            until = time.monotonic() + 8
            while not tuple(lab_outbox.glob("*.json")) and time.monotonic() < until:
                time.sleep(.05)
            output = subprocess.check_output([sys.executable, "-m", "lab", "--home", str(root / "dynamic-lab"),
                                              "worker", "--outbox", str(lab_outbox), "--profile", "dynamic-standard",
                                              "--once"], cwd=ROOT, env=child_env, text=True, timeout=30)
            receipt = json.loads(output)
            if (not receipt or receipt["inputs"]["evidence"] != "evaluator_controls"
                    or receipt["metrics"]["overall"]["calls"] or receipt["metrics"]["overall"]["sample"] != 30):
                raise RuntimeError("Reviewed scheduled evaluation did not run through the lab worker")
            print("Browser E2E passed: dynamic evaluation CLI projection, administrator-only API, profile and Hebrew mobile.")

        def verify_laboratory():
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from tests.browser.laboratory_fixture import export_fixture

            route = "/api/lab/dashboard"
            with httpx.Client(base_url=url, trust_env=False) as public:
                if public.get(route).status_code != 401:
                    raise RuntimeError("Dashboard served an unauthenticated request")
            with httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                old = client.get(route).raise_for_status().json()
                if old["version"] != 1 or not old["items"] or old["experiments"]:
                    raise RuntimeError("Legacy review projection changed")
                fixture = export_fixture(root / "private-lab", lab_reviews, child_env)
                verify_flow("laboratory.js", "RELAY_LAB_DASHBOARD_BROWSER_PASS", FIXTURE_LAB_RUNS=fixture,
                            FIXTURE_ADMIN_KEY=key, FIXTURE_OPERATOR_KEY=operator, FIXTURE_VIEWER_KEY=viewer,
                            FIXTURE_LEARNING_SCREENSHOT=str(args.learning_screenshot.resolve()) if args.learning_screenshot else None,
                            FIXTURE_STRATEGY_SCREENSHOT=str(args.strategy_screenshot.resolve()) if args.strategy_screenshot else None)
                if client.post(route, json={}).status_code != 405:
                    raise RuntimeError("Dashboard accepted a write method")
                original = lab_reviews.read_bytes()
                try:
                    extra_field = json.loads(original)
                    extra_field["experiments"][0]["private_inputs"] = "private"
                    wrong_count = json.loads(original)
                    wrong_count["learnings"][0]["qualified"] += 1
                    wrong_source = json.loads(original)
                    wrong_source["studies"][0]["evidence"] = "unreviewed-path"
                    for invalid in (extra_field, wrong_count, wrong_source):
                        lab_reviews.write_text(json.dumps(invalid))
                        if client.get(route).status_code != 503:
                            raise RuntimeError("Dashboard accepted a malformed experiment or inconsistent learning count")
                finally:
                    lab_reviews.write_bytes(original)
                if client.get(route).raise_for_status().json()["version"] != 3:
                    raise RuntimeError("Dashboard did not recover after a corrected export")
                previous = json.loads(original)
                previous.pop("studies")
                previous["version"] = 2
                try:
                    lab_reviews.write_text(json.dumps(previous))
                    earlier = client.get(route).raise_for_status().json()
                    if earlier["version"] != 2 or earlier["studies"] or not earlier["experiments"]:
                        raise RuntimeError("V2 dashboard compatibility failed")
                finally:
                    lab_reviews.write_bytes(original)
            print("Browser E2E passed: local learning opt-in and budget, diagnostic validation and approval, "
                  "administrator-only lab exports, controlled trials, retained learning history and Hebrew mobile.")

        def verify_knowledge():
            verify_flow(
                "knowledge.js", "RELAY_MEMORY_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                FIXTURE_MEMORY_SCREENSHOT_PATH=str(args.memory_screenshot.resolve()) if args.memory_screenshot else None,
            )
            with httpx.Client(base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                exported = client.get("/api/projects/knowledge-audit/memory/export").raise_for_status().json()["items"]
                expected = {"decision": ("stale", 2), "preference": ("active", 1),
                            "document": ("active", 1), "pattern": ("active", 1)}
                actual = {item["category"]: (item["status"], item["revision"]) for item in exported}
                if len(exported) != len(expected) or actual != expected:
                    raise RuntimeError("Project memory export did not preserve browser changes")
                document = next(item for item in exported if item["category"] == "document")
                source = next(item for item in exported if item["category"] == "pattern")["source"]
                if (source["kind"], source["locator"], source["revision"]) != ("reference", document["id"], document["revision"]):
                    raise RuntimeError("Exported code pattern lost its reviewed document revision")
            print("Chrome E2E passed: project memory, conflicts, revisions, approved preferences, Markdown ingestion, "
                  "trust filters, deletion, export, attributed run context, and Hebrew and English mobile layouts "
                  "(local SQLite and Mock model).")

        try:
            open_chrome(scenario="integrations.js" if args.flow == "integrations" else "-")
            if args.flow == "lab-sequence":
                verify_dynamic_evaluation()
                verify_laboratory()
                return
            if args.flow == "appearance":
                print(verify_flow("appearance.js", "RELAY_APPEARANCE_PASS", FIXTURE_ROLE_KEY=key).strip())
                return
            if args.flow not in {"all", "prelude", "console", "dashboards"}:
                handlers = {
                    "integrations": verify_integrations, "chat-streaming": verify_streaming,
                    "chat-research": verify_chat_research, "plan": verify_plan, "chat": verify_chat,
                    "chat-history": verify_history, "chat-markdown": verify_markdown, "platform": verify_platform,
                    "intelligence": verify_intelligence, "dynamic-evaluation": verify_dynamic_evaluation,
                    "laboratory": verify_laboratory, "skills": verify_skills, "application": verify_application,
                    "development": verify_development, "repository": verify_repository,
                    "automations": verify_automations, "workspace": verify_workspace, "knowledge": verify_knowledge,
                }
                handlers[args.flow]()
                return
            if args.flow != "console":
                verify_flow("appearance.js", "RELAY_APPEARANCE_PASS", FIXTURE_ROLE_KEY=key)
                print("Chrome E2E passed: bilingual responsive work tools and appearance.")
                open_chrome(fresh=True)
                verify_chat()
                open_chrome(fresh=True, factory_name="streaming")
                verify_streaming()
                if args.flow == "prelude":
                    return
                open_chrome(fresh=True)
            verify_flow(
                "console.js", "RELAY_BROWSER_PASS", FIXTURE_ROLE_KEY=key,
                FIXTURE_SCREENSHOT_PATH=str(args.screenshot.resolve()) if args.screenshot else None,
                FIXTURE_TASK_TRACE_SCREENSHOT=str(args.task_trace_screenshot.resolve()) if args.task_trace_screenshot else None,
                FIXTURE_TASK_TRACE_MOBILE_SCREENSHOT=str(args.task_trace_mobile_screenshot.resolve()) if args.task_trace_mobile_screenshot else None,
            )
            # The CLI gives each native confirmation dialog its own browser command.
            approve = "async page => page.getByRole('button', {name:'Approve deletion', exact:true}).click()"
            file_path = "/api/projects/empty-project/files/read"
            with httpx.Client(
                base_url=url,
                headers={"Authorization": "Bearer " + key},
                trust_env=False,
            ) as client:
                cli("run-code", approve)
                cli("dialog-dismiss")
                read = client.post(file_path, json={"path": "audit-proof.txt"})
                if (
                    read.status_code != 200
                    or read.json()["content"] != "קובץ בדיקה זמני"
                ):
                    raise RuntimeError(
                        "File changed after the operator dismissed the confirmation"
                    )
                cli("run-code", approve)
                cli("dialog-accept")
                cli("run-code", "async page => page.getByText(/^Deleted ·/).waitFor()")
                if (
                    client.post(file_path, json={"path": "audit-proof.txt"}).status_code
                    != 404
                ):
                    raise RuntimeError("Approved test file is still readable")
            print(
                "Chrome E2E passed: RTL, project selection, shared document, worker tree, follow-up draft, "
                "active cancellation, in-flight project switch, recipe run, file approval, English mobile layout, "
                "persistent conversations, SSE plan progress, checkpoint resume and conversational follow-up (Mock)."
            )
            if args.flow == "console":
                return
            open_chrome(fresh=True, scenario="integrations.js")
            verify_integrations()
            open_chrome(fresh=True, scenario="chat-research.js")
            verify_chat_research()
            open_chrome(fresh=True)
            verify_knowledge()
            open_chrome(fresh=True)
            verify_automations()
            open_chrome(fresh=True)
            verify_workspace()
            verify_intelligence()
            if args.flow == "dashboards":
                return
            open_chrome(fresh=True, factory_name="platform")
            verify_platform()
            open_chrome(fresh=True, factory_name="repository")
            verify_repository()
            open_chrome(fresh=True, factory_name="development")
            verify_development()
            open_chrome(fresh=True, factory_name="application")
            verify_application()
            open_chrome(fresh=True)
            verify_skills()
            open_chrome(fresh=True)
            verify_dynamic_evaluation()
            verify_laboratory()
        finally:
            try:
                close_chrome()
            finally:
                server.terminate()
                server.wait(timeout=10)
                # The shared integration ledger also detects unexpected calls
                # from preceding scenarios. Check their private ledgers too.
                if args.flow in {"prelude", "console"} and transport_log.exists() and transport_log.stat().st_size:
                    raise RuntimeError("Unexpected call before integrations")
                if completed:
                    completed[next(reversed(completed))]["seconds"] += time.monotonic() - boundary


if __name__ == "__main__":
    main()
