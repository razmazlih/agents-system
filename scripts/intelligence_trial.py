"""Private subprocess for one arm. Reads prompts only and returns model answers to the evaluator."""

from __future__ import annotations

import asyncio
import inspect
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import httpx

# An archived baseline can use the current evaluator without importing current Relay.
sys.path.insert(0, str(Path.cwd()))

from backend.app import create_app
from models.hardware import NativeHardwareProbe


OLLAMA = "http://127.0.0.1:11434"
CONTEXT = 4096
TIMEOUT = 50
TOKENS = 12000


def json_response(response):
    response.raise_for_status()
    return response.json()


async def inventory(client, model):
    tags = json_response(await client.get("/api/tags"))["models"]
    installed = next((item for item in tags if item["name"] == model), None)
    if not installed or "cloud" in model.lower() or installed.get("remote_host") or installed.get("remote_model"):
        raise ValueError("A locally installed model is required")
    # Ollama can expose a cloud alias only through its show endpoint even when
    # /tags looks local. Confirm the model can perform text completion locally.
    details = json_response(await client.post("/api/show", json={"model": model}))
    if details.get("remote_host") or details.get("remote_model") or "completion" not in details.get("capabilities", []):
        raise ValueError("The selected model is not a local completion model")
    resident = json_response(await client.get("/api/ps"))["models"]
    warm = any(row["name"] == model and row["digest"] == installed["digest"] for row in resident)
    return installed, warm


def host_gate(hardware, installed, warm):
    if hardware.thermal in {"serious", "critical"} or hardware.power == "battery":
        raise RuntimeError("Host power or thermal guard denied inference")
    memory = hardware.ram_available_mib
    needed = 2048 if warm else installed["size"] // (1024 ** 2) + 4096
    if memory is None or memory < needed or hardware.pressure in {"constrained", "critical"}:
        raise RuntimeError("Host memory guard denied inference")


async def admission(probe, ollama, model, digest):
    # An existing application or test can briefly consume headroom. Give it one
    # minute to finish without loading, unloading, or changing any host settings.
    for attempt in range(7):
        info, warm = await inventory(ollama, model)
        if info["digest"] != digest:
            raise ValueError("The installed model digest changed")
        hardware = await asyncio.to_thread(probe)
        try:
            host_gate(hardware, info, warm)
        except RuntimeError:
            if attempt == 6:
                raise
            await asyncio.sleep(10)
        else:
            return info, warm, hardware


async def direct_turn(ollama, model, history):
    started = monotonic()
    first = None
    parts = []
    async with asyncio.timeout(TIMEOUT):
        async with ollama.stream("POST", "/api/chat", json={
            "model": model, "messages": history, "stream": True, "keep_alive": "90s",
            "options": {"num_ctx": CONTEXT, "num_predict": 512},
        }) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line:
                    continue
                frame = json.loads(line)
                if frame.get("model") != model:
                    raise ValueError("Unexpected inference identity")
                fragment = frame.get("message", {}).get("content", "")
                if fragment:
                    first = first if first is not None else monotonic() - started
                    parts.append(fragment)
                if frame.get("done") is True:
                    answer = "".join(parts)
                    return dict(answer=answer, seconds=monotonic() - started, ttft=first,
                                ttft_source="ollama_content" if first is not None else None,
                                calls=1, uncertain_calls=0, tool_calls=0,
                                observed_models=[model], input_tokens=frame.get("prompt_eval_count"),
                                output_tokens=frame.get("eval_count"), estimated=False, mode="raw",
                                load_seconds=frame["load_duration"] / 1e9 if "load_duration" in frame else None,
                                provider_samples=[{key.removesuffix("_duration"): round(frame[key] / 1e6)
                                                   for key in ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration")
                                                   if type(frame.get(key)) is int}],
                                error=None if answer.strip() and frame.get("done_reason") == "stop" else "incomplete")
    raise RuntimeError("Ollama stream ended without a completion")


async def relay_turn(api, conversation, prompt, project="default"):
    url = f"/api/projects/{project}/conversations/{conversation}"
    started = monotonic()
    wall_start = datetime.now(timezone.utc)
    job = json_response(await api.post(url + "/messages", json={"mode": "auto", "strength": "medium", "prompt": prompt}))
    url += "/runs/" + job["id"]
    events = []
    cursor = 0
    observation_error = None
    try:
        async with asyncio.timeout(TIMEOUT + 8):
            while job["status"] in {"queued", "running"}:
                if (job.get("plan") or {}).get("approval", {}).get("status") == "pending":
                    observation_error = "approval_required"
                    break
                # ASGITransport buffers each SSE connection. The event timestamp still
                # records the server publication time of the first user-visible text.
                response = await api.get(url + "/stream", params={"after": cursor})
                response.raise_for_status()
                for line in response.text.splitlines():
                    if line.startswith("data: "):
                        event = json.loads(line[6:])
                        cursor = event["id"]
                        events.append(event)
                job = json_response(await api.get(url))
    except TimeoutError:
        observation_error = "observation_deadline"
    if observation_error:
        job = json_response(await api.get(url))
        if job["status"] in {"queued", "running"}:
            job = json_response(await api.post(url + "/cancel"))
        while batch := json_response(await api.get(url + "/events", params={"after": cursor})):
            events.extend(batch)
            cursor = batch[-1]["id"]
    seconds = monotonic() - started
    published = next((e for e in events if e["kind"] == "answer_delta" and e["detail"].get("text")), None)
    result = job.get("result") or {}
    answer = result.get("answer", "")
    # A nonstreaming answer first becomes visible with the final result.
    first = (datetime.fromisoformat(published["created_at"]) - wall_start).total_seconds() if published else (
        seconds if answer else None)
    usage = job.get("usage") or {}
    model_calls = [e["detail"] for e in events if e["kind"] in {"model.call", "intent.classified"}
                   or e["kind"] == "model.route" and e["detail"].get("phase") == "failed"
                   and e["detail"].get("dispatched") is True]
    provider_samples = [call["provider_ms"] for call in model_calls if call.get("provider_ms")]
    return dict(provider_samples=provider_samples, observed_models=[
                    call["model"] for call in model_calls if call.get("provider") == "local"
                    and call.get("transport") == "local" and call.get("simulated") is False
                    and result.get("simulated") is False and isinstance(call.get("model"), str)
                    and call.get("response_model") == call["model"]],
                dispatch_samples_ms=[
                    call["dispatch_ms"] for call in model_calls if isinstance(call.get("dispatch_ms"), (int, float))],
                answer=answer, seconds=seconds, ttft=first,
                ttft_source="relay_answer_delta" if published else "final_result" if answer else None,
                calls=usage.get("calls"), input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"), uncertain_calls=usage.get("uncertain_calls"),
                tool_calls=sum(e["kind"] == "tool.receipt" for e in events),
                node_retries=sum(e["kind"] == "node.retry" for e in events),
                plan_fallbacks=sum(e["kind"] == "plan.fallback" for e in events),
                estimated=any(e["detail"].get("estimated") is not False for e in events if e["kind"] == "model.call"),
                mode=(job.get("plan") or {}).get("mode"), error=observation_error or (job.get("error") or {}).get("code")
                or (None if job["status"] == "completed" and answer else job["status"]))


def deny_integration(request):
    raise httpx.ConnectError("Public network disabled in this evaluation", request=request)


async def prepare_inputs(api, arm, task, index):
    notes = task.get("notes", [])
    if arm == "raw":
        # A raw model has no retrieval API. Supply only eligible synthetic
        # evidence, and label this informational advantage in the comparison.
        records = [{"title": row["title"], "content": row["content"]} for row in notes if row["eligible"]]
        history = [{"role": "user", "content": "Project notes: " + json.dumps(records, ensure_ascii=False)}] if notes else []
        return "default", None, history
    project = f"evaluation-{index}" if notes else "default"
    if notes:
        json_response(await api.post("/api/projects", json={"id": project, "title": "Synthetic note case"}))
        for i, row in enumerate(notes):
            json_response(await api.post(f"/api/projects/{project}/memory", json={
                "title": row["title"], "content": row["content"], "model_context": row["eligible"],
                "key": f"note-{i}", "category": "decision",
            }))
    conversation = json_response(await api.post(f"/api/projects/{project}/conversations",
                                                json={"title": "Evaluation"}))["id"]
    return project, conversation, []


async def run(arm, model, tasks):
    probe = NativeHardwareProbe()
    with TemporaryDirectory(prefix="relay-intelligence-") as state:
        env = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        # This same harness evaluates archived revisions. Keep their native-model
        # switch in the synthetic environment so the baseline uses its original path.
        env.update(DATA_DIR=state, RELAY_SINGLE_MACHINE="1", MODEL_HARDWARE_MODE="auto",
                   MODEL_LOCAL_ENGINE="ollama", MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1",
                   MODEL_PROVIDER="local", MODEL_LOCAL_NAME=model, MODEL_CLOUD_MODE="local-only", MODEL_FALLBACK="",
                   MODEL_LOCAL_URL=OLLAMA + "/v1", RELAY_LOCAL_REQUIRE_KEY="1", TASK_ACTIVE="1",
                   MODEL_CONTEXT_TOKENS=str(CONTEXT), MODEL_LOCAL_MAX_PARALLEL="1", MODEL_ENGINE_PARALLEL="1",
                   MODEL_TIMEOUT_SECONDS=str(TIMEOUT), TASK_TIMEOUT_SECONDS=str(TIMEOUT), TASK_TOKENS=str(TOKENS),
                   RELAY_AUTOMATIONS_DISABLED="1")
        # Older baselines do not expose a per-instance pin. Any ambiguous
        # or different answering model stays unverified in the evaluator.
        pin = {"pinned_model": model} if "pinned_model" in inspect.signature(create_app).parameters else {}
        app = create_app(env, integration_transport=httpx.MockTransport(deny_integration), **pin)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            base_url=OLLAMA, timeout=TIMEOUT, trust_env=False, follow_redirects=False,
        ) as ollama, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                      headers={"Authorization": "Bearer " + env["OPERATOR_TOKEN"]}) as api:
            initial, _ = await inventory(ollama, model)
            for index, task in enumerate(tasks):
                info, warm, hardware = await admission(probe, ollama, model, initial["digest"])
                project, conversation, history = await prepare_inputs(api, arm, task, index)
                turns = []
                for prompt in task["prompts"]:
                    history.append({"role": "user", "content": prompt})
                    if arm == "raw":
                        began = monotonic()
                        try:
                            row = await direct_turn(ollama, model, history)
                        except (TimeoutError, httpx.TimeoutException):
                            row = dict(answer="", seconds=monotonic()-began, ttft=None, ttft_source=None,
                                       mode="raw", error="deadline", calls=1, uncertain_calls=1, tool_calls=0,
                                       input_tokens=None, output_tokens=None, estimated=False)
                    else:
                        row = await relay_turn(api, conversation, prompt, project)
                    turns.append(row)
                    history.append({"role": "assistant", "content": row["answer"]})
                    if row["error"]:
                        break
                after, _ = await inventory(ollama, model)
                if after["digest"] != initial["digest"]:
                    raise ValueError("The selected digest changed during the task")
                print(json.dumps({"available_ram_mib": hardware.ram_available_mib, "thermal": hardware.thermal,
                                  "memory_pressure": hardware.pressure, "power": hardware.power, "residency": "warm" if warm else "cold", "digest": info["digest"],
                                  "turns": turns}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], sys.argv[2], json.load(sys.stdin)))
