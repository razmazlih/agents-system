"""Replay three reviewed sites through the HTTP conversation, broker, Chromium and actual ZIP export."""

import argparse
import asyncio
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

import httpx

from execution.broker import Broker
from execution.browser import needs_disposable_storage
from execution.browser_driver import BROWSER_DRIVER, STORAGE_BROWSER_DRIVER
from execution.delivery import preview_content_policy
from execution.protocol import digest
from models.resources import ResourceManager
from tests.test_hardware_resources import mac
from scripts.accept_development import services
from scripts.accept_website import fetch_delivery, need
from scripts.check_application_preview import chromium_check
from scripts.static_preview import fetch_static_preview, project_preview_scope
from scripts.validation_evidence import revision, write_receipt
from tests.website_delivery_cases import CASES, SHIFT_BROKEN, independent_actions, plan

MODEL = "relay-scripted-websites"
BROWSER_SCRIPT = Path(__file__).resolve().parent / "browser" / "website_delivery_replay.cjs"


@contextmanager
def listening(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            thread.join()


@contextmanager
def provider(case, prompt, source, responses, context=None):
    class Reply(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send_payload(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if context and self.path in {"/api/tags", "/api/ps"}:
                models = [{"name": MODEL, "size": 4_700_000_000, "capabilities": ["completion"]}]
                self.send_payload({"models": models if self.path == "/api/tags" else []})
            else:
                self.send_error(404)

        def do_POST(self):
            try:
                need(self.path == ("/api/chat" if context else "/v1/chat/completions"), "provider_path")
                size = int(self.headers.get("Content-Length", "0"))
                need(0 < size <= 100_000, "provider_payload_size")
                payload = json.loads(self.rfile.read(size))
                request = json.loads(payload["messages"][-1]["content"])
                need(request["requirements"] == prompt, "exact_prompt_changed")
                content, finish = self.answer(request)
                if context:
                    options = payload["options"]
                    need(options["num_ctx"] == context, "effective_context_changed")
                    responses[-1]["requested_output"] = options["num_predict"]
                    self.send_payload({"model": MODEL, "message": {"content": content}, "done": True,
                                       "done_reason": finish, "prompt_eval_count": 150, "eval_count": 100})
                else:
                    self.send_payload({"model": MODEL, "choices": [{
                        "message": {"content": content}, "finish_reason": finish,
                    }], "usage": {"prompt_tokens": 150, "completion_tokens": 100}})
            except (ValueError, KeyError) as error:
                responses.append({"stage": "fixture_error", "reason": type(error).__name__, "detail": str(error)})
                self.send_error(400)

        def answer(self, request):
            if "browser_test_date" in request:
                date = request["browser_test_date"]
                datetime.strptime(date, "%Y-%m-%d")
                responses.append({"stage": "plan", "test_date": date})
                return json.dumps(plan(case, date)), "stop"
            target = request.get("target_file")
            if failure := request.get("failure_evidence"):
                evidence = json.loads(failure) if isinstance(failure, str) else failure
                failed_actions = evidence.get("failed_actions", [])
                need(case == "shifts" and failed_actions, "missing_runtime_repair_evidence")
                need(all(row.get("observed_text") == "0" and row["action"].get("text") == "8" and (
                    row["action"]["type"] == "expect_text_exact" and row["action"]["selector"] == "#hours"
                    or row["action"]["type"] == "click_expect_change" and row["action"]["selector"] == "#save"
                    and row["action"].get("result_selector") == "#hours"
                ) for row in failed_actions), "wrong_runtime_repair_evidence")
                responses.append({"stage": "repair", "failed_actions": failed_actions})
                if target:
                    need(target == "app.js", "wrong_repair_path")
                    return json.dumps({"replacements": [{
                        "old": "el('month').value = '2024-01';",
                        "new": "el('month').value = today.slice(0, 7);",
                    }]}), "stop"
                edits = {"app.js": source["app.js"]}
            else:
                edits = SHIFT_BROKEN if case == "shifts" else source
                responses.append({"stage": "generate", "target": target})
                if target:
                    return edits[target], "stop"
                if case == "converter" and sum(row["stage"] == "generate" for row in responses) == 1:
                    responses[-1]["finish_reason"] = "length"
                    return '{"edits":[', "length"
            return json.dumps({"edits": [{"path": name, "content": value} for name, value in edits.items()]}), "stop"

    with listening(Reply) as url:
        yield url + "/v1"


class QuietStatic(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


class ReviewedPreview(QuietStatic):
    """Match the trusted driver server's origin policy on this temporary port."""

    def __init__(self, *args, isolated_storage, **kwargs):
        self.isolated_storage = isolated_storage
        super().__init__(*args, **kwargs)

    def end_headers(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        self.send_header("Content-Security-Policy", preview_content_policy(
            origin + "/", origin, isolated_storage=self.isolated_storage))
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
        self.send_header("Access-Control-Allow-Origin", "null")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()


def allowed_files(case, files):
    authored = [CASES[case][1]]
    if case == "shifts":
        authored.append(SHIFT_BROKEN)
    need(any(files.keys() == source.keys() and all(files[name].strip() == text.strip().encode()
             for name, text in source.items()) for source in authored), "unreviewed_fixture_bytes")


def prepare(root, files):
    for name, content in files.items():
        (root / name).write_bytes(content)


class ReviewedStaticSandbox:
    """Run only the allowlisted fixture bytes in Node syntax check and the production browser driver."""

    def __init__(self, case, chromium):
        self.case = case
        self.chromium = chromium

    def validate_files(self, files):
        allowed_files(self.case, files)

    def run(self, files, argv, **_options):
        self.validate_files(files)
        start = time.monotonic()
        if argv == ("node", "--check", "app.js"):
            result = subprocess.run([shutil.which("node"), "--check", "-"], input=files["app.js"],
                                    capture_output=True, timeout=6, check=False)
            return SimpleNamespace(exit_code=result.returncode, stdout="", stderr="",
                                   duration_ms=round((time.monotonic() - start) * 1000), artifacts={})
        need(len(argv) == 2 and argv[0] == "browser", "unreviewed_fixture_command")
        spec = json.loads(argv[1])
        need(spec["server"] == "static" and spec["entry"] == ".", "unreviewed_fixture_server")
        driver = {"__name__": "reviewed_website_fixture_driver"}
        storage = needs_disposable_storage(spec)
        exec(STORAGE_BROWSER_DRIVER if storage else BROWSER_DRIVER, driver)
        with TemporaryDirectory(prefix="relay-website-stage-") as temporary:
            root = Path(temporary)
            public = root / "source"
            public.mkdir()
            prepare(public, files)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            driver["EVIDENCE"] = evidence
            with listening(partial(ReviewedPreview, directory=public, isolated_storage=storage)) as origin:
                driver["ORIGIN"] = origin
                deadline = time.monotonic() + 25
                views = [driver["run_viewport"](self.chromium, width, spec, deadline,
                                               screenshot=index == len(spec["viewports"]) - 1)
                         for index, width in enumerate(spec["viewports"])]
            passed = all(check["passed"] for view in views for check in view["checks"])
            report = {"passed": passed, "viewports": views, "screenshot": True, "isolated_backend": False,
                      "error": None if passed else "browser_assertion_failed"}
            return SimpleNamespace(exit_code=0, stdout=json.dumps(report), stderr="",
                                   duration_ms=round((time.monotonic() - start) * 1000),
                                   artifacts={"preview.png": (evidence / "preview.png").read_bytes()})


async def run_case(root, output, case, cli, chromium, receipt, *, context=None, submit_api=False):
    prompt, expected = CASES[case]
    sandbox = ReviewedStaticSandbox(case, chromium)
    responses = receipt["provider_responses"] = []
    with provider(case, prompt, expected, responses, context) as url:
        settings = {
            "MODEL_PROVIDER": "local", "MODEL_LOCAL_URL": url, "MODEL_LOCAL_NAME": MODEL,
            "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1", "MODEL_FALLBACK": "", "MODEL_ROUTES": "{}",
            "TASK_TIMEOUT_SECONDS": "120", "TASK_TOKENS": "36000",
        }
        if context:
            settings.update(MODEL_LOCAL_ENGINE="ollama", MODEL_CONTEXT_TOKENS=str(context), TASK_TOKENS="24000")
        # Only host telemetry is synthetic. Allocation and the provider protocol
        # still run through the real ResourceManager and Gateway.
        def native_resources(**kwargs):
            return ResourceManager(probe=mac, **kwargs)

        with patch("models.gateway.ResourceManager", side_effect=native_resources):
            async with services(root, sandbox, model_settings=settings, client_role="OPERATOR") as (relay, delivery):
                await submit_case(relay, delivery, output, case, cli, chromium, receipt,
                                  context=context, submit_api=submit_api)


async def submit_case(relay, delivery, output, case, cli, chromium, receipt, *, context=None, submit_api=False):
    prompt, expected = CASES[case]
    project = f"fixture-{case}"
    (await relay.post("/api/projects", json={"id": project, "title": project})).raise_for_status()
    base = f"/api/projects/{project}/conversations"
    conversation = (await relay.post(base, json={"title": project})).raise_for_status().json()
    conversation_url = base + "/" + conversation["id"]
    if submit_api:
        response = await relay.post(conversation_url + "/messages", json={"prompt": prompt})
        start = response.raise_for_status().json()
    else:
        console_url = str(relay.base_url.copy_merge_params({
            "relay-view": "conversations", "relay-project": project, "relay-item": conversation["id"],
        }))
        submitted = await asyncio.to_thread(chromium_check, BROWSER_SCRIPT, cli, chromium, {
            "submit": {
                "url": console_url,
                "path": conversation_url + "/messages",
                "prompt": prompt,
                "token": relay.headers["Authorization"].removeprefix("Bearer "),
            }
        }, timeout=145)
        start = submitted["run"]
    route = conversation_url + "/runs/" + start["id"]
    receipt.update(run_id=start["id"], strategy=start.get("strategy"))
    need(start.get("strategy") == "engineering", "goal_not_routed_to_engineering")
    async with asyncio.timeout(125):
        while True:
            run = (await relay.get(route)).raise_for_status().json()
            if run["status"] not in ("running", "queued"):
                break
            await asyncio.sleep(.15)
    events = []
    while len(events) < 500:
        after = events[-1]["id"] if events else 0
        chunk = (await relay.get(route + "/events", params={"after": after, "limit": 100})).raise_for_status().json()
        events.extend(chunk)
        if len(chunk) < 100:
            break
    checks = [event["detail"] for event in events if event["kind"] == "engineering.checked"]
    receipt.update(run_status=run["status"], accounting=run["usage"], checks=checks, error=run.get("error"))
    need(run["status"] == "completed", "run_not_completed")
    need({"engineering.designed", "engineering.proposed", "engineering.delivered"}
         <= {event["kind"] for event in events}, "engineering_stage_inventory")
    need([check["ok"] for check in checks] == ([False, True] if case == "shifts" else [True]),
         "unexpected_verification_history")
    responses = receipt["provider_responses"]
    generations = [row["target"] for row in responses if row["stage"] == "generate"]
    project_files = ["index.html", "app.js", "styles.css"]
    if case == "shifts" and not context:
        need(generations == project_files and any(row["stage"] == "repair" for row in responses),
             "expected_planned_file_generation_and_repair")
    elif case == "converter" and not context:
        need(generations == [None, *project_files] and responses[1]["finish_reason"] == "length",
             "expected_truncation_and_file_fallback")

    artifact = run["result"]["delivery"]
    if not submit_api:
        need(submitted["preview"] == artifact["preview_url"] and submitted["download"] == artifact["download_url"],
             "chat_delivery_links_match_result")
        need(submitted.get("retained_workspace") is True,
             "chat_retained_workspace_unavailable_" + submitted.get("delivery_links_error", "unknown"))
        receipt["chat_delivery_links"] = True
        receipt["chat_retained_workspace"] = True
    observed = delivery.last_preview
    builds = (await relay.get(f"/api/projects/{project}/engineering/builds")).raise_for_status().json()
    scope = project_preview_scope(project, conversation["id"], start["id"], run, events, builds["builds"])
    exported, policies = await fetch_static_preview(artifact, observed, project, scope)
    need((policies is not None) == (case == "shifts"), "unexpected_static_storage_policy")
    need(exported.keys() == expected.keys()
         and all(value.strip() == expected[name].strip().encode() for name, value in exported.items()),
         "unexpected_exported_source")
    async with httpx.AsyncClient(trust_env=False, timeout=6) as client:
        raw = (await client.get(artifact["download_url"])).raise_for_status().content
    need(digest(raw) == artifact["sha256"], "saved_archive_digest")
    (output / (case + ".zip")).write_bytes(raw)
    variants = {}
    if policies is not None:
        # Prove both revision-bound reloads and the original no-storage fallback on the same source.
        host = digest(observed[2].encode("ascii"))[:52]
        port = urlsplit(artifact["preview_url"]).port
        opaque = delivery.publish(project, exported)
        replay, _ = await fetch_delivery({**opaque, "source_sha256": artifact["source_sha256"]}, delivery.last_url)
        need(replay == exported, "opaque_source_divergence")
        variants.update(opaque=opaque["preview_url"], storageOrigin=f"http://{host}.localhost:{port}")
    with TemporaryDirectory(prefix="relay-export-") as directory:
        with ZipFile(BytesIO(raw)) as archive:
            need(set(archive.namelist()) == set(exported), "archive_member_inventory")
            archive.extractall(directory)
        need(all((Path(directory) / path).read_bytes() == value for path, value in exported.items()),
             "unpacked_bytes_changed")
        with listening(partial(QuietStatic, directory=directory)) as export_url:
            score = await asyncio.to_thread(chromium_check, BROWSER_SCRIPT, cli, chromium, {
                "case": case, "preview": artifact["preview_url"], "export": export_url + "/",
                "actions": independent_actions(case), **variants,
            })
    targets = ("preview", "export", "opaque") if variants else ("preview", "export")
    need(sorted((r["target"], r["width"]) for r in score["observations"])
         == sorted((target, width) for target in targets for width in (390, 1280)), "browser_matrix")
    if case == "shifts":
        screenshot = base64.b64decode(score.pop("shiftPreview"), validate=True)
        need(screenshot.startswith(b"\x89PNG\r\n\x1a\n"), "preview_screenshot_format")
        path = output / "shifts-preview-390.png"
        path.write_bytes(screenshot)
        receipt["preview_screenshot"] = {"file": path.name, "sha256": digest(screenshot)}
    receipt.update(source_sha256=artifact["source_sha256"], zip_sha256=artifact["sha256"],
                   preview_archive_match=True, browser=score, status="VERIFIED")


async def replay(output, cli, chromium, receipt, *, context=None, cases=None, submit_api=False):
    for case in cases or CASES:
        row = {"case": case, "status": "FAILED"}
        receipt["cases"].append(row)
        with TemporaryDirectory(prefix=f"relay-website-{case}-") as directory:
            try:
                await run_case(Path(directory), output, case, cli, chromium, row,
                               context=context, submit_api=submit_api)
            except (ValueError, RuntimeError, TimeoutError, OSError, httpx.HTTPError) as error:
                row["reason"] = f"{type(error).__name__}: {error}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="playwright-cli")
    parser.add_argument("--chromium", default="chromium")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--context", type=int, choices=(4096, 8192, 16384),
                        help="Use scripted native Ollama, fixed 24,000-token budget and synthetic host counters")
    parser.add_argument("--case", choices=tuple(CASES), action="append")
    parser.add_argument("--submit-api", action="store_true", help="Submit through authenticated chat HTTP")
    args = parser.parse_args()
    cli, chromium = shutil.which(args.cli), shutil.which(args.chromium)
    if not cli or not chromium:
        parser.error("Installed Chromium and locked Playwright CLI are required")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    sha, dirty = revision()
    receipt = {"commit_sha": sha, "dirty_checkout": dirty, "cases": [],
               "inference": "scripted loopback responses with Codex-authored synthetic site source",
               "execution": "Relay chat UI in Chromium, HTTP, Unix broker and production Chromium driver",
               "sandbox": "reviewed static fixtures on host Chromium",
               "independent_browser": "Playwright Chromium grading the real sandboxed iframe and extracted ZIP"}
    if args.submit_api:
        receipt["execution"] = "Relay authenticated chat HTTP, Unix broker and production Chromium driver"
    receipt["context_tokens"] = args.context
    asyncio.run(replay(args.output, str(Path(cli).resolve()), chromium, receipt,
                       context=args.context, cases=args.case, submit_api=args.submit_api))
    receipt["status"] = "VERIFIED" if all(row["status"] == "VERIFIED" for row in receipt["cases"]) else "FAILED"
    write_receipt(args.output / "receipt.json", receipt)
    print(json.dumps(receipt, ensure_ascii=False))
    raise SystemExit(0 if receipt["status"] == "VERIFIED" else 1)


if __name__ == "__main__":
    main()
