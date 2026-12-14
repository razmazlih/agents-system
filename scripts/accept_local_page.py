"""Focused live regression through Relay's ordinary Auto endpoint."""
import argparse
import asyncio
from contextlib import closing, nullcontext
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from execution.broker import Broker
from execution.engineering_revisions import EngineeringRevision
from memory.store import Store
from execution.sandbox import ContainerSandbox
from scripts import accept_local_execution as local
from scripts.accept_development import services
from scripts.accept_repository_model import CriterionFailed, action, observe_run
from scripts.acceptance_profile import AcceptanceProfile
from scripts.intelligence_trial import deny_integration

MODEL = "gemma4:12b"
DIGEST = "sha256:c7597fc90b86aff6965317f37dd5465402284e26382d9b4bf2dfe3ef1491f4b6"
IMAGE = "sha256:2159f9f1b69f156b1961bc42bd92d03969c393b099bcf004aa6ead80fbcf019b"
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Signal calibration</title></head>
<body>
<label>Bias <input id="bias" type="number" value="4"></label>
<label>Gain <input id="gain" type="number" value="9"></label>
<button id="sample" type="button">Sample</button>
<output id="signal">-17</output>
<p>Samples <span id="sample-count">0</span></p>
<script>
let samples = 0;
document.querySelector("#sample").addEventListener("click", () => {
    samples++;
    const bias = Number(document.querySelector("#bias").value);
    const gain = Number(document.querySelector("#gain").value);
    document.querySelector("#signal").textContent = bias * gain + 5 + (samples - 1) * 1000;
    document.querySelector("#sample-count").textContent = samples;
});
</script>
</body></html>
"""
ACTION = (
    "On index.html, set #bias to 13, leave #gain unchanged, click #sample once, "
    "and report the number shown in #signal."
)
CASES = {
    "preview": (ACTION, True, True),
    "import": (ACTION, True, False),
    "wrong": (ACTION + " I expect #signal to be 123.", True, False),
    "ambiguous": ("On index.html, set the field to 13, click #sample once, and report the number shown in #signal.", True, False),
    "explain": (
        "On index.html the #sample button handler multiplies the Bias and Gain inputs, adds 5, "
        "and writes the number in #signal. Explain what clicking #sample does. This is an explanation only.",
        True, False,
    ),
    "missing": (ACTION, False, False),
}

class ObservedBroker(Broker):
    def __init__(self, *args):
        super().__init__(*args)
        self.records = []

    def dispatch(self, project, operation, args, *, cancel=None):
        row = {"operation": operation}
        self.records.append(row)
        if operation.startswith("browser."):
            row["check"] = args.get("check", args.get("arguments"))
            row["retained_target"] = bool(args.get("conversation") and args.get("revision"))
        result = super().dispatch(project, operation, args, cancel=cancel)
        if operation.startswith("browser."):
            row["result"] = {key: value for key, value in result.items()
                             if key not in {"screenshot", "screenshot_url"}}
        return result


async def exercise(args):
    profile = AcceptanceProfile(args.model, expected_digest=args.digest)
    pin, state = profile.inventory()
    if state != "installed":
        raise RuntimeError(f"Model inventory: {state}")
    sandbox = ContainerSandbox(image=args.image, engine="docker", socket_path=args.socket)
    await asyncio.to_thread(sandbox.check_available)
    with TemporaryDirectory(prefix="relay-local-dom-", dir="/tmp") as directory:
        root = Path(directory)
        host = await local.ready_model(profile, args.context, pin, root / "preflight")
        print(json.dumps({"model": args.model, "digest": pin, "image": args.image, "host": host}), flush=True)
        holders = []

        def broker_factory(*values):
            broker = ObservedBroker(*values)
            holders.append(broker)
            return broker

        settings = {
            **local.settings(profile, args.context, "repository"),
            "TASK_TIMEOUT_SECONDS": "180",
            "TASK_TOKENS": "24000",
            "RELAY_CHAT_MODEL_CALL_LIMIT": "14",
            "RELAY_LOCAL_REQUIRE_KEY": "1",
        }
        accepted = True
        async with services(root, sandbox, broker_factory=broker_factory, model_settings=settings,
                            pinned_model=profile.model,
                            integration_transport=httpx.MockTransport(deny_integration)) as (api, delivery):
            for case in args.case or CASES:
                prompt, imported, published = CASES[case]
                broker = holders[0]
                project = f"signal-{case}"
                scope = f"/api/projects/{project}"
                (await api.post("/api/projects", json={"id": project, "title": "Signal calibration"})).raise_for_status()
                if imported:
                    await action(api, "files.import", {"files": {"index.html": PAGE}}, approved=True, scope=scope)
                base = scope + "/conversations"
                chat = (await api.post(base, json={"title": "Signal calibration"})).raise_for_status().json()
                path = f"{base}/{chat['id']}"
                preview_status = None
                if published:
                    files = {"index.html": PAGE.encode()}
                    record = EngineeringRevision(files, files, "index.html", None, {"build_outputs": []}, None)
                    revision = broker._engineering_revisions.retain(project, chat["id"], record)
                    receipt = broker.dispatch(project, "engineering.reopen", {
                        "conversation": chat["id"], "revision": revision,
                    })
                    with closing(Store(root / "state" / "workbench.sqlite3")) as store:
                        chats = store.conversations
                        prior = chats.create_run(project, chat["id"], "Prepare the signal calibration page.",
                                                 "workflow", 1500, actor="acceptance", engineering=True)
                        chats.start(prior["id"])
                        chats.finish(prior["id"], "completed", result={
                            "answer": "The signal calibration page is available in the local preview.",
                            "delivery": receipt, "engineering": {"status": "verified"},
                        })
                        assert chats.delivery_context(project, chat["id"])["artifact"]["revision"] == revision
                    links = await api.post(scope + "/engineering/conversations/" + chat["id"] + f"/runs/{prior['id']}/links")
                    preview = links.raise_for_status().json()["preview_url"]
                    async with httpx.AsyncClient(timeout=4, trust_env=False) as transport:
                        wrapper = await transport.get(preview)
                        assert wrapper.status_code == 200 and 'sandbox="allow-scripts"' in wrapper.text
                        response = await transport.get(
                            preview + "content/index.html", headers={"Sec-Fetch-Dest": "iframe"},
                        )
                        assert response.status_code == 200 and response.text == PAGE
                        assert "sandbox allow-scripts" in response.headers["Content-Security-Policy"]
                        preview_status = response.status_code
                broker.records.clear()
                sent = await api.post(path + "/messages", json={"mode": "auto", "prompt": prompt})
                row = {"case": case, "http": sent.status_code, "preview_http": preview_status}
                if sent.status_code == 202:
                    job = sent.json()
                    run, events = await observe_run(api, f"{path}/runs/{job['id']}", timeout=188, receipt=row)
                    result = run.get("result") or {}
                    row.update(
                        strategy=run.get("strategy") or (run.get("plan") or {}).get("strategy") or
                                 (run.get("plan") or {}).get("mode") or job.get("strategy"),
                        answer=result.get("answer"),
                        result_keys=sorted(result),
                        browser_result=result.get("browser"),
                        route_events=[event for event in events if event["kind"] in {
                            "intent.classified", "route.selected", "tool.receipt", "model.route",
                        }],
                        broker=broker.records,
                    )
                    if run["usage"].get("calls"):
                        try:
                            row["provenance"] = local.provenance(run, events, profile.model)
                        except CriterionFailed as error:
                            row["provenance"] = {"unconfirmed": str(error), "simulated": result.get("simulated")}
                else:
                    row["code"] = sent.json().get("code")
                row["passed"] = grade(case, row, args.baseline)
                print(json.dumps(row, ensure_ascii=False, default=str), flush=True)
                accepted &= row["passed"]
            if args.control:
                scope = "/api/projects/signal-preview" if "preview" in (args.case or CASES) else "/api/projects/signal-import"
                for expected in ("122", "123"):
                    scenario = {
                        "viewports": [900],
                        "actions": [
                            {"type": "expect_text_exact", "selector": "#signal", "text": "-17"},
                            {"type": "fill", "selector": "#bias", "text": "13"},
                            {"type": "click_expect_change", "selector": "#sample",
                             "result_selector": "#signal", "text": expected},
                            {"type": "expect_text_exact", "selector": "#sample-count", "text": "1"},
                        ],
                    }
                    try:
                        receipt = await action(api, "browser.check", {"check": scenario}, scope=scope)
                    except httpx.HTTPStatusError as error:
                        receipt = {"http": error.response.status_code, "code": error.response.json().get("code")}
                    checks = (receipt.get("viewports") or [{}])[0].get("checks") or []
                    if expected == "122":
                        passed = receipt.get("passed") is True and all(check["passed"] for check in checks)
                    else:
                        passed = receipt.get("passed") is False and any(
                            check.get("failure_reason") == "text_mismatch" and check.get("observed_text") == "122"
                            for check in checks
                        )
                    print(json.dumps({
                        "control_expected": expected, "passed": passed,
                        "browser": {key: value for key, value in receipt.items() if key != "screenshot"},
                    }), flush=True)
                    accepted &= passed
            if args.playwright_cli:
                await exercise_chat_ui(api, root, args.playwright_cli)
                print(json.dumps({"case": "chat_ui", "passed": True}), flush=True)

    return accepted


async def exercise_chat_ui(api, root, cli):
    await action(api, "files.import", {"files": {"index.html": PAGE}}, approved=True, scope="/api/projects/default")
    key = api.headers["Authorization"].removeprefix("Bearer ")
    source = Path(__file__).parents[1] / "tests" / "browser" / "local-page.js"
    flow = root / "local-page.js"
    flow.touch(mode=0o600)
    flow.write_text(source.read_text().strip().removesuffix(";")
                    .replace("FIXTURE_ROLE_KEY", json.dumps(key)).replace("FIXTURE_PROMPT", json.dumps(ACTION)))
    env = {**os.environ, "XDG_CONFIG_HOME": str(root / "playwright"), "NO_UPDATE_NOTIFIER": "1"}

    async def command(*parts):
        process = await asyncio.create_subprocess_exec(
            cli, "--session", root.name, *parts, cwd=root, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            raw, _ = await asyncio.wait_for(process.communicate(), timeout=45)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise
        result = raw.decode().replace(key, "[fixture key]")
        if process.returncode or "### Error" in result:
            raise RuntimeError(result[-2600:])
        return result

    try:
        await command("open", str(api.base_url), "--browser", "chromium")
        result = await command("run-code", "--filename", str(flow))
        if "RELAY_LOCAL_PAGE_UI_PASS" not in result.split("### Ran Playwright code")[0]:
            raise RuntimeError("The browser did not verify the local-page chat response")
    finally:
        await command("close")


def grade(case, row, baseline):
    checked = [record for record in row.get("broker", []) if record["operation"] == "browser.check"]
    completed = row.get("terminal_state") == "completed"
    real_model = bool(row.get("provenance", {}).get("confirmed_model_events"))
    answer = row.get("answer") or ""
    chromium = [record for record in checked if record.get("result")]
    if baseline:
        if case == "preview":
            return row["preview_http"] == 200 and not checked and row["terminal_state"] == "failed"
        if case in {"import", "wrong"}:
            return not checked and completed and real_model
        return not checked
    if case == "ambiguous":
        return not checked and completed and bool(re.search(r"which field[^?]*\?", answer, re.I))
    if case == "missing":
        return not chromium and completed and bool(re.search(r"which approved page[^?]*\?", answer, re.I))
    if case == "explain":
        return (not chromium and completed and real_model and "signal" in answer.lower()
                and bool(re.search(r"multipl|product", answer, re.I)))
    if len(checked) != 1 or checked[0]["retained_target"] != (case == "preview"):
        return False
    browser = checked[0].get("result") or {}
    steps = checked[0].get("check", {}).get("actions", [])
    checks = (browser.get("viewports") or [{}])[0].get("checks") or []
    observations = [check["observation"] for check in checks if "observation" in check]
    if [step.get("type") for step in steps] != ["fill_click_read_number"]:
        return False
    if observations != [{"before": "-17", "after": "122", "unchanged_before": "9", "unchanged_after": "9"}]:
        return False
    if case == "wrong":
        return (browser.get("passed") is False and row.get("terminal_code") == "page_action_unverified" and
                any(check.get("failure_reason") == "text_mismatch" for check in checks))
    return (browser.get("passed") is True and completed and answer.strip() == "122" and
            (case != "preview" or row["preview_http"] == 200))


def main():
    from scripts.fresh_evaluation import guard_published

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--digest", default=DIGEST)
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--socket")
    parser.add_argument("--context", type=int, default=8192)
    parser.add_argument("--operator-state", type=Path)
    parser.add_argument("--playwright-cli", help="Installed Playwright CLI for the chat UI regression")
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--baseline", action="store_true", help="Require baseline routing failure for the action cases")
    parser.add_argument("--case", choices=CASES, action="append")
    args = parser.parse_args()
    if args.baseline and args.playwright_cli:
        parser.error("--playwright-cli tests the corrected chat UI")
    if args.control and args.case and not {"preview", "import"}.intersection(args.case):
        parser.error("--control requires the preview or import case")
    guard_published(parser, (CASES[key][0] for key in args.case or CASES))
    with local.idle_workbench(args.operator_state) if args.operator_state else nullcontext():
        passed = asyncio.run(exercise(args))
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
