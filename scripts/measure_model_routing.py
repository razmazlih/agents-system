"""Measure independently graded, single-use synthetic chat tasks on local Ollama."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import httpx


DEPTHS = ("instant", "weak", "medium", "deep", "strong")
# Published tasks remain available for deterministic transport regression only.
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
                  "output_limit", "routing", "requested_depth", "action", "truncated",
                  "response_model", "inventory_digest", "context_tokens", "resident_before_dispatch",
                  "resource_wait_ms", "profile_evidence")


async def read(client, path, **params):
    return (await client.get(path, params=params)).raise_for_status().json()


async def post(client, path, data):
    return (await client.post(path, json=data)).raise_for_status().json()


async def measure(client, prompt, strength, mode, inventory):
    from scripts.accept_repository_model import run_events
    from scripts.execution_observations import inference_trace

    base = "/api/projects/default/conversations"
    conversation = await post(client, base, {"title": "Synthetic model routing evaluation"})
    path = f"{base}/{conversation['id']}"
    started = monotonic()
    response = await client.post(path + "/messages", json={"mode": mode, "prompt": prompt, "strength": strength})
    job = response.json()
    if response.status_code != 202:
        # An Auto request can reach the intent classifier before admission fails.
        usage = job.get("usage") or {}
        return {"strength_requested": strength, "mode_requested": mode,
                "status": "rejected", "http_status": response.status_code, "error_code": job.get("code"),
                "usage": {"calls": usage.get("calls")},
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
    events = await run_events(client, run)
    readiness = await read(client, "/api/readiness", components="true")
    hardware = readiness.get("hardware") or {}
    result = row.get("result") or {}
    plan_mode = (row.get("plan") or {}).get("mode")
    answer = result.get("answer") or ""
    calls = [event["detail"] for event in events if event["kind"] == "model.call"]
    return {
        "strength_requested": strength, "mode_requested": mode, "run_id": row["id"],
        "strategy": row.get("strategy") or plan_mode,
        "execution_engine": (result.get("execution") or {}).get("engine"),
        "status": row["status"], "verification": (result.get("verification") or {}).get("status"),
        "error_code": (row.get("error") or {}).get("code"),
        "answer": answer,
        "elapsed_s": elapsed, "usage": row.get("usage"),
        "inference": inference_trace(events, row.get("usage") or {}, inventory),
        "simulated": result.get("simulated"),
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


async def worker(prompt, strength, mode, memory):
    # The isolated process imports only the selected candidate. The evaluator
    # keeps the criteria, the rest of the plan and the ledger.
    sys.path.insert(0, str(Path.cwd()))
    from backend.app import create_app

    def deny_integration(request):
        raise httpx.ConnectError("Public network disabled in this evaluation", request=request)

    settings = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    settings.update(MODEL_PROVIDER="local", MODEL_LOCAL_ENGINE="ollama", MODEL_HARDWARE_MODE="auto",
                    MODEL_LOCAL_MAX_PARALLEL="1", TASK_ACTIVE="1", MODEL_TIMEOUT_SECONDS="55",
                    TASK_TIMEOUT_SECONDS="65", TASK_TOKENS="6000", RELAY_AUTOMATIONS_DISABLED="1",
                    MODEL_CLOUD_MODE="local-only", MODEL_FALLBACK="", MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1")
    if memory is not None:
        settings["MODEL_LOCAL_MAX_MEMORY_MIB"] = str(memory)
    with TemporaryDirectory(prefix="relay-routing-ab-") as data:
        app = create_app({**settings, "DATA_DIR": data}, integration_transport=httpx.MockTransport(deny_integration))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            base_url="http://test", transport=httpx.ASGITransport(app=app), trust_env=False, timeout=75,
            headers={"Authorization": "Bearer " + settings["OPERATOR_TOKEN"]},
        ) as client:
            models = (await read(client, "/api/session"))["models"]
            inventory = dict(app.state.model_gateway.resources.inventory.digests)
            row = await measure(client, prompt, strength, mode, inventory)
            row["inventory"] = (models.get("ollama") or {}).get("installed")
            return row


def compare(checkout, memory, cases, mode):
    from scripts import fresh_evaluation as fresh
    from scripts.accept_research_questions import runtime_digest
    from scripts.intelligence_eval import score, validate_cases

    validate_cases(cases)
    if any(case.get("strength") not in DEPTHS or len(case["prompts"]) != 1 or "notes" in case for case in cases):
        raise ValueError("Assign one strength and one new prompt per routing case")
    checkout = checkout.resolve(strict=True)
    revision = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    config = {"runtime": runtime_digest(checkout), "memory_mib": memory, "mode": mode,
              "runner": fresh.commitment(Path(__file__).read_text()), "timeout": 65, "tokens": 6000}
    tickets = fresh.reserve_diagnostics(cases, revision=revision, model="adaptive", config=config,
                                        plan_sha256=fresh.commitment(cases))
    command = [sys.executable, "-I", str(Path(__file__).resolve()), "--worker"]
    for ticket, case in zip(tickets, cases, strict=True):
        payload = {"prompt": case["prompts"][0], "strength": case["strength"], "mode": mode, "memory": memory}
        ticket.expose(prompts=(payload["prompt"],))
        try:
            child = subprocess.run(command, cwd=checkout, env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"},
                                   input=json.dumps(payload), text=True, capture_output=True, check=True, timeout=150)
            row = json.loads(child.stdout)
            answer = row.pop("answer", "")
            grade = case["grade"]
            correct = row["status"] == "completed" and (
                answer.strip() == grade["exact"] if "exact" in grade else score(answer, grade)
            )
            proof = row.get("inference") or {}
            usage = row.get("usage") or {}
            calls = usage.get("calls")
            if type(calls) is not int or calls < 0:
                calls = None
            local = (proof.get("accounted") is True and proof.get("models_confirmed") is True
                     and row.get("simulated") is False and usage.get("cost_usd") == 0
                     and usage.get("uncertain_calls") == 0 and calls == len(proof.get("calls", []))
                     and bool(proof.get("calls")))
            missing = "missing_accounting" if calls is None else (
                "missing_provenance" if correct and not local else None)
            verdict = "unverified" if missing else "verified" if correct else "failed"
            row.update(case=case["id"], evaluation_kind="diagnostic", developer_exposed=True,
                       plan_sha256=ticket.plan_sha256, revision=revision, config_sha256=fresh.commitment(config),
                       independent_check_passed=correct, local_inference_confirmed=local, evaluation_status=verdict,
                       incorrect_completion=row["status"] == "completed" and not correct)
        except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError, AttributeError):
            ticket.finish(status="unverified", attempts=None, failure="worker_incomplete")
            raise RuntimeError("Routing trial stopped. Keep the incomplete task in the denominator.") from None
        ticket.finish(status=verdict, attempts=calls,
                      models=[c["confirmed_model"] for c in proof.get("calls", []) if c.get("confirmed_model")],
                      failure=missing or (None if correct else "grade_failed"),
                      receipt_sha256=fresh.commitment(row))
        print(json.dumps(row), flush=True)
    if runtime_digest(checkout) != config["runtime"]:
        raise RuntimeError("Candidate runtime changed during the routing measurement. Results are invalid.")


def main():
    from scripts import fresh_evaluation as fresh
    from scripts.intelligence_eval import load_cases

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--memory", type=int, help="Optional explicit local memory ceiling in MiB")
    parser.add_argument("--fresh-plan", type=Path, help="External preassigned tasks, strengths and independent grades")
    parser.add_argument("--case", choices=CASES, action="append", help=argparse.SUPPRESS)
    parser.add_argument("--depth", choices=DEPTHS, action="append", help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=("direct", "auto"), default="direct")
    args = parser.parse_args()
    if not args.fresh_plan or args.case or args.depth:
        parser.error(fresh.HISTORICAL_CONFLICT)
    if args.memory is not None and not 1 <= args.memory <= 1_000_000:
        parser.error("Invalid local memory ceiling")
    if args.fresh_plan.resolve().is_relative_to(args.checkout.resolve()):
        parser.error("Keep diagnostic tasks outside the candidate checkout")
    try:
        compare(args.checkout, args.memory, load_cases(args.fresh_plan), args.mode)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        print(json.dumps(asyncio.run(worker(**json.load(sys.stdin)))))
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        main()
