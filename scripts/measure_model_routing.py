"""Measure fixed synthetic chat tasks against a local Relay checkout and Ollama."""

import argparse
import asyncio
import json
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import httpx


DEPTHS = ("instant", "weak", "medium", "deep", "strong")
DEFAULT_CASES = ("simple", "complex")
CASES = {
    "simple": ("Reply with just the single English word READY in uppercase.", "READY"),
    "arithmetic": ("Calculate 17 * 28.", "476"),
    "hebrew": ("מה עיר הבירה של יפן? ענה במילה אחת בעברית.", "טוקיו"),
    "complex": (
        "A team buys 17 units at $8 each and 9 units at $12 each. "
        "Apply a 25% discount only to the 17-unit line, then 10% tax to the subtotal, "
        "then add $7 untaxed shipping. Return only a JSON object with integer values and these keys: "
        "subtotal_cents, tax_cents, total_cents (dollar amounts expressed in cents). "
        "Use each total before the next operation.",
        {"subtotal_cents": 21000, "tax_cents": 2100, "total_cents": 23800},
    ),
}
RECEIPT_FIELDS = ("model", "estimated", "simulated", "input_tokens", "output_tokens", "latency_ms",
                  "provider_ms", "reasoning_requested", "reasoning_applied", "reasoning_observed",
                  "output_limit", "routing", "requested_depth", "action", "truncated")


async def read(client, path, **params):
    return (await client.get(path, params=params)).raise_for_status().json()


async def post(client, path, data):
    return (await client.post(path, json=data)).raise_for_status().json()


async def events_after(client, run):
    events, cursor = [], 0
    while True:
        batch = await read(client, run + "/events", after=cursor)
        events.extend(batch)
        if len(batch) < 100:
            return events
        cursor = batch[-1]["id"]


async def measure(client, case, strength, mode):
    prompt, expected = CASES[case]
    base = "/api/projects/default/conversations"
    conversation = await post(client, base, {"title": "Synthetic model routing evaluation"})
    path = f"{base}/{conversation['id']}"
    started = monotonic()
    response = await client.post(path + "/messages", json={"mode": mode, "prompt": prompt, "strength": strength})
    job = response.json()
    if response.status_code != 202:
        return {"case": case, "strength_requested": strength, "mode_requested": mode,
                "status": "rejected", "http_status": response.status_code, "error_code": job.get("code"),
                "strategy": job.get("execution_route"), "independent_check_passed": False,
                "elapsed_s": round(monotonic() - started, 3)}
    run = f"{path}/runs/{job['id']}"
    (await client.get(run + "/stream")).raise_for_status()
    async with asyncio.timeout(70):
        while True:
            row = await read(client, run)
            if row["status"] not in {"queued", "running"}:
                break
            await asyncio.sleep(0.15)
    elapsed = round(monotonic() - started, 3)
    events = await events_after(client, run)
    readiness = await read(client, "/api/readiness", components="true")
    hardware = readiness.get("hardware") or {}
    result = row.get("result") or {}
    plan_mode = (row.get("plan") or {}).get("mode")
    answer = result.get("answer") or ""
    if isinstance(expected, dict):
        try:
            answer = json.loads(answer)
        except ValueError:
            answer = None
    else:
        answer = answer.strip()
    correct = row["status"] == "completed" and answer == expected
    calls = [event["detail"] for event in events if event["kind"] == "model.call"]
    return {
        "case": case, "strength_requested": strength, "mode_requested": mode, "run_id": row["id"],
        "strategy": row.get("strategy") or plan_mode,
        "execution_engine": (result.get("execution") or {}).get("engine"),
        "status": row["status"], "verification": (result.get("verification") or {}).get("status"),
        "error_code": (row.get("error") or {}).get("code"),
        "independent_check_passed": correct, "incorrect_completion": row["status"] == "completed" and not correct,
        "elapsed_s": elapsed, "usage": row.get("usage"),
        "intent_inference": [
            {k: v for k, v in event["detail"].items() if k in {
                "model", "provider", "transport", "simulated", "latency_ms", "routing", "requested_depth",
            }}
            for event in events if event["kind"] == "intent.classified"
        ],
        "calls": [{k: call[k] for k in RECEIPT_FIELDS if k in call} for call in calls],
        "attempts": [
            {k: v for k, v in event["detail"].items() if k in {
                "phase", "agent", "model", "reason", "reasoning_requested", "reasoning_applied",
                "failure_reason", "fallback_reason", "dispatched", "estimated",
            }}
            for event in events if event["kind"] == "model.route"
        ],
        "delegated_agents": sorted({
            event["detail"]["agent"] for event in events
            if event["kind"] == "node.started" and event["detail"].get("agent") not in {None, "manager"}
        }),
        "resident_sample": hardware.get("loaded"), "model_limit_mib": hardware.get("model_limit_mib"),
    }


async def compare(checkout, memory, cases, depths, mode):
    sys.path.insert(0, str(checkout.resolve()))
    from backend.app import create_app

    settings = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    settings.update(MODEL_PROVIDER="local", MODEL_LOCAL_ENGINE="ollama", MODEL_HARDWARE_MODE="auto",
                    MODEL_CONTEXT_TOKENS="4096", MODEL_LOCAL_MAX_MEMORY_MIB=str(memory),
                    MODEL_LOCAL_MAX_PARALLEL="1", TASK_ACTIVE="1", MODEL_TIMEOUT_SECONDS="55",
                    TASK_TIMEOUT_SECONDS="65", TASK_TOKENS="6000", RELAY_AUTOMATIONS_DISABLED="1")
    with TemporaryDirectory(prefix="relay-routing-ab-") as data:
        app = create_app({**settings, "DATA_DIR": data})
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            base_url="http://test", transport=httpx.ASGITransport(app=app), trust_env=False, timeout=75,
            headers={"Authorization": "Bearer " + settings["OPERATOR_TOKEN"]},
        ) as client:
            session = await read(client, "/api/session")
            models = session["models"]
            print(json.dumps({"inventory": (models.get("ollama") or {}).get("installed"),
                              "configured_budget_tokens": 6000, "model_cap_mib": memory}), flush=True)
            for case in cases:
                for depth in depths:
                    print(json.dumps(await measure(client, case, depth, mode)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--memory", type=int, default=12288, choices=(8192, 12288))
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--depth", choices=DEPTHS, action="append")
    parser.add_argument("--mode", choices=("direct", "auto"), default="direct")
    args = parser.parse_args()
    asyncio.run(compare(args.checkout, args.memory, args.case or DEFAULT_CASES, args.depth or DEPTHS, args.mode))


if __name__ == "__main__":
    main()
