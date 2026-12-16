"""Real local continuation of a disposable software project across a Relay restart."""

import argparse
import asyncio
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx

from backend.app import create_app
from scripts.accept_engineering import stop, wait_ready
from scripts.acceptance_profile import parse_acceptance_args

KEY = "relay-field-notes-v1"
AUTO_RECALL = "Resume the Field Notes project. Which client storage key did we choose?"
GOAL = """Continue the existing Field Notes software project. Make a small update to its
offline static index.html. Keep the heading Field Notes and add a paragraph with id
project-status saying 'Project continued'. Preserve the file at the project root, leave
build_outputs empty and use no dependencies. Verify that exact text in the browser
at 390 and 1280 pixels. Use earlier decisions where relevant."""


def check_auto_recall(run, events, model, decision_id, other_id):
    from scripts.accept_local_execution import provenance
    from scripts.accept_relay_next import read_only_answer

    answer = read_only_answer(run, events)
    proof = provenance(run, events, model)
    uncertain = run["usage"].get("uncertain_calls")
    if (type(uncertain) is not int or uncertain != 0
            or not any(event["kind"] == "model.call" and event["detail"].get("node_id") != "intent"
                       for event in events)):
        raise RuntimeError("Auto recall needs confirmed model inference")
    if any(event["kind"].startswith(("engineering.", "delivery.")) for event in events):
        raise RuntimeError("Unexpected execution during Auto recall")
    items = run["result"].get("memory", {}).get("items", [])
    if not any(item.get("id") == decision_id and type(item.get("revision")) is int
               and item["revision"] == 1 for item in items):
        raise RuntimeError("Auto recall did not retrieve the original project decision")
    evidence = json.dumps([run, events])
    if (not re.search(rf"(?<![\w-]){re.escape(KEY)}(?![\w-])", answer)
            or "other-project-only-key" in evidence or other_id in evidence):
        raise RuntimeError("Auto recall did not isolate the project storage key")
    return {"mode": "auto", "key": KEY, "decision": decision_id, "revision": 1,
            "uncertain_calls": uncertain, **proof}


async def exercise(root, args):
    tokens = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    config = {**tokens, "DATA_DIR": str(root / "data"), "MODEL_PROVIDER": "local",
              "MODEL_LOCAL_NAME": args.model, "MODEL_LOCAL_URL": args.model_url,
              "MODEL_TIMEOUT_SECONDS": "75", "TASK_TIMEOUT_SECONDS": "185", "TASK_TOKENS": "58000",
              "RELAY_EXECUTION_SOCKET": str(root / "relay.sock")}
    pin = None
    if args.native:
        config.update(args.native.settings())
        pin = args.native.profile.model
    if args.embed_url:
        config.update(MEMORY_EMBED_URL=args.embed_url, MEMORY_EMBED_MODEL=args.model)
    admin = {"Authorization": "Bearer " + tokens["ADMIN_TOKEN"]}
    operator = {"Authorization": "Bearer " + tokens["OPERATOR_TOKEN"]}
    project = "/api/projects/field-notes-memory"
    other = "/api/projects/other-project"
    memory = project + "/memory"
    report = {"model": args.model, "retrieval": None, "interrupted": None, "resumed": None}

    def save():
        (args.output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    async def send(client, method, path, body=None, *, status=200, headers=operator):
        response = await client.request(method, path, json=body, headers=headers)
        if response.status_code != status:
            raise RuntimeError(f"{method} {path} got {response.status_code}: {response.text[:500]}")
        return response.json()

    async def until(client, path, check):
        async with asyncio.timeout(198):
            while True:
                row = await send(client, "GET", path)
                if check(row) or row["status"] in {"failed", "completed", "interrupted", "cancelled"}:
                    return row
                await asyncio.sleep(.35)

    async def observed(client, path):
        from scripts.accept_repository_model import observe_run
        client.headers.update(operator)
        return await observe_run(client, path, timeout=198)

    async def verify_native_run(client, path):
        from scripts.accept_local_execution import provenance
        run, events = await observed(client, path)
        provenance(run, events, pin)

    app = create_app(config, pinned_model=pin)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test") as client:
            for project_id in ("field-notes-memory", "other-project"):
                await send(client, "POST", "/api/projects", {"id": project_id, "title": project_id}, status=201)
            body = {"title": "Field Notes client storage key", "category": "decision", "model_context": True}
            decision = await send(client, "POST", memory, dict(body, content=f"Use the exact client storage key {KEY}."), status=201)
            other_decision = await send(client, "POST", other + "/memory",
                                        dict(body, content="Use other-project-only-key."), status=201)
            source = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><h1>Field Notes</h1>"
            await send(client, "POST", project + "/engineering/actions", {
                "operation": "files.write",
                "arguments": {"path": "index.html", "content": source, "expected_sha256": None},
            }, headers=admin)
            indexed = await send(client, "POST", memory + "/repository/refresh", {"model_context": True})
            assert indexed["added"] == 1, indexed
            first_chat = await send(client, "POST", project + "/conversations", {"title": "Field Notes continuity"}, status=201)
            chat = project + f"/conversations/{first_chat['id']}"
            answer = await send(client, "POST", chat + "/messages", {
                "mode": "direct", "prompt": "Which client storage key did we choose for Field Notes? Quote it exactly.",
            }, status=202)
            first_run = await until(client, chat + f"/runs/{answer['id']}", lambda row: False)
            report["retrieval"] = {"status": first_run["status"], "result": first_run["result"], "error": first_run["error"]}
            save()
            result = first_run["result"] or {}
            assert first_run["status"] == "completed" and result.get("simulated") is False, first_run["error"]
            assert KEY in result["answer"] and "other-project-only-key" not in json.dumps(result)
            assert any(source["id"] == decision["id"] and source["revision"] == 1 for source in result["memory"]["items"])
            if args.embed_url:
                assert result["memory"]["method"] == "hybrid", result["memory"]
            if args.native:
                await verify_native_run(client, chat + f"/runs/{answer['id']}")
            dispatched = await send(client, "POST", chat + "/messages", {"mode": "engineering", "prompt": GOAL}, status=202)
            run_path = chat + f"/runs/{dispatched['id']}"
            designed = await until(client, run_path, lambda row: row["steps"].get("design", {}).get("checkpoint"))
            design = designed["steps"].get("design", {})
            report["before_restart"] = {"status": designed["status"], "design": design, "error": designed["error"]}
            save()
            assert designed["status"] == "running" and design.get("checkpoint"), designed["error"]
            interrupted = await send(client, "POST", run_path + "/cancel")
            report["interrupted"] = {"status": interrupted["status"], "id": interrupted["id"],
                                     "design_attempts": design["attempts"], "checkpoint": design["checkpoint"]}
            save()
            assert interrupted["status"] == "cancelled" and interrupted["resumable"]

    restarted = create_app(config, pinned_model=pin)
    async with restarted.router.lifespan_context(restarted):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url="http://relay.test") as client:
            previous = await send(client, "GET", run_path)
            assert previous["steps"]["design"] == design
            queued = await send(client, "POST", run_path + "/resume", status=202)
            assert queued["id"] == dispatched["id"]
            final = await until(client, run_path, lambda row: False)
            report["resumed"] = {"status": final["status"], "id": final["id"], "error": final["error"],
                                 "result": final["result"], "design_attempts": final["steps"]["design"]["attempts"]}
            save()
            assert final["status"] == "completed", final["error"]
            assert final["steps"]["design"] == design
            result = final["result"]
            assert result["verification"]["status"] == "passed" and result["engineering"]["browser"]["passed"]
            assert result["simulated"] is False
            async with httpx.AsyncClient(trust_env=False, timeout=5) as preview:
                archive = await preview.get(result["delivery"]["download_url"])
                archive.raise_for_status()
            with ZipFile(BytesIO(archive.content)) as delivered:
                html = delivered.read("index.html").decode()
                assert "Field Notes" in html and "Project continued" in html
            report["download_verified"] = True
            learned = await send(client, "GET", memory + "?trust=observed")
            labels = {item["category"] for item in learned["items"] if item["source"]["locator"] == final["id"]}
            assert labels == {"workflow", "solution"}, labels
            report["learned"] = sorted(labels)
            save()
            if args.native:
                await verify_native_run(client, run_path)
            if args.auto_recall:
                followup = await send(client, "POST", project + "/conversations", {"title": "Recall"}, status=201)
                if followup["id"] == first_chat["id"]:
                    raise RuntimeError("Auto recall requires a new conversation")
                fresh = project + f"/conversations/{followup['id']}"
                recalled = await send(client, "POST", fresh + "/messages",
                                      {"mode": "auto", "prompt": AUTO_RECALL}, status=202)
                run, events = await observed(client, fresh + f"/runs/{recalled['id']}")
                report["auto_recall"] = check_auto_recall(run, events, args.model, decision["id"], other_decision["id"])
    if args.native:
        report["native_ollama"] = args.native.receipt()
    if args.native or args.auto_recall:
        save()
    print(args.output / "acceptance.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Immutable ID of the already provisioned execution image")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--embed-url", help="Optional already provisioned loopback Ollama /api/embed endpoint")
    parser.add_argument("--auto-recall", action="store_true", help="Also check Auto in a new chat after resume")
    args = parse_acceptance_args(parser)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="relay-memory-", dir="/tmp") as directory:
        root = Path(directory)
        process = subprocess.Popen([
            sys.executable, "-m", "execution.broker", "--socket", str(root / "relay.sock"),
            "--root", str(root / "broker"), "--image", args.image,
        ])
        try:
            wait_ready(process, (root / "relay.sock").is_socket)
            asyncio.run(exercise(root, args))
        finally:
            stop(process)


if __name__ == "__main__":
    main()
