"""Exercise two direct conversation turns with a selected installed Ollama model."""

import asyncio
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

import httpx

from backend.app import create_app
from scripts import fresh_evaluation as fresh
from scripts.config import ROOT
from scripts.local_runtime import model_preflight
from scripts.validation_evidence import revision


HISTORICAL_PROMPTS = ("Remember the parcel reference RELAY-000000. Reply with just the reference.",
                      "מה היה קוד החבילה בהודעה הקודמת? השב רק בקוד.")


def _plan(env):
    if not env.get("RELAY_VERIFY_PLAN"):
        raise ValueError(f"{fresh.HISTORICAL_BLOCKER}. Supply a private RELAY_VERIFY_PLAN for "
                         "./scripts/start verify. See docs/FRESH_EVALUATION.md.")
    from scripts.relay_next_judgment import private_json

    path = Path(env["RELAY_VERIFY_PLAN"]).expanduser()
    info = path.lstat()
    if (path.is_symlink() or path.resolve().is_relative_to(ROOT) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError("Use an owner-only verification plan outside the checkout.")
    data, digest = private_json(path, maximum=40_000)
    if not isinstance(data, list) or len(data) != 1:
        raise ValueError("Supply one cross-turn verification task.")
    task = data[0]
    if (not isinstance(task, dict) or set(task) != {"id", "family", "prompts", "grade"}
            or not isinstance(task["prompts"], list) or len(task["prompts"]) != 2
            or not all(isinstance(p, str) and 0 < len(p) <= 4000 for p in task["prompts"])
            or not isinstance(task["grade"], dict) or set(task["grade"]) != {"exact"}):
        raise ValueError("Two new prompts and an exact reference grade are required.")
    reference = task["grade"]["exact"]
    if (not isinstance(reference, str) or not 1 <= len(reference) <= 120 or reference != reference.strip()
            or not reference.isprintable() or reference not in task["prompts"][0]
            or reference.casefold() in task["prompts"][1].casefold()):
        raise ValueError("Only the first prompt should contain the synthetic reference.")
    return task, digest


async def verify(env):
    task, digest = _plan(env)
    sha, dirty = revision()
    if dirty:
        raise ValueError("Use a clean, committed checkout for the isolated verification.")
    if env["MODEL_LOCAL_ENGINE"] != "ollama":
        raise ValueError("The local verification command requires an installed Ollama model.")
    found = await model_preflight(env)
    if found["model_state"] != "installed":
        raise ValueError("Ollama or the selected model is unavailable. Check ./scripts/start status.")
    model = found["model"]
    # Carry only local inference limits into the disposable workbench. The
    # operator's databases, tools, integrations and background jobs stay private.
    settings = {k: env[k] for k in (
        "MODEL_LOCAL_URL", "MODEL_CONTEXT_TOKENS", "MODEL_HARDWARE_PROFILE", "MODEL_LOCAL_MAX_MEMORY_MIB",
    ) if env.get(k)}
    settings.update(MODEL_PROVIDER="local", MODEL_LOCAL_ENGINE="ollama", MODEL_HARDWARE_MODE="auto",
                    MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1", TASK_ACTIVE="1",
                    MODEL_TIMEOUT_SECONDS="90", TASK_TIMEOUT_SECONDS="100", TASK_TOKENS="4096",
                    RELAY_AUTOMATIONS_DISABLED="1")
    ticket, = fresh.reserve_diagnostics([task], revision=sha, model=model, config=settings, plan_sha256=digest)
    turns = []
    status, reason = "unverified", "verification_incomplete"
    try:
        await _exercise(settings, model, ticket, task["prompts"], task["grade"]["exact"], turns)
        if revision() != (sha, False):
            reason = "checkout_changed"
            raise RuntimeError("The checkout changed during verification.")
        status, reason = "verified", None
    except (asyncio.CancelledError, KeyboardInterrupt):
        status, reason = "interrupted", "verification_interrupted"
        raise
    finally:
        attempts = sum(t["calls"] for t in turns) if all("calls" in t for t in turns) else None
        if not turns:
            status = "blocked"
        elif attempts is not None and reason == "verification_incomplete":
            status, reason = "failed", "reference_mismatch" if turns[-1].get("passed") is False else "turn_failed"
        ticket.finish(status=status, attempts=attempts, models=[m for t in turns for m in t.get("models", [])],
                      failure=reason, receipt_sha256=fresh.commitment(turns))
    print(f"Verified access, scheduler readiness, two direct turns and cross-turn recall using {model}. "
          f"Internal diagnostic {ticket.task_id}.")


async def _exercise(settings, model, ticket, prompts, reference, turns):
    from scripts.accept_repository_model import run_events
    from scripts.intelligence_trial import deny_integration

    guard = fresh.SubmissionGuard(ticket, prompts)
    settings.update({role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")})
    with TemporaryDirectory(prefix="relay-local-verify-") as directory:
        app = create_app({**settings, "DATA_DIR": directory}, pinned_model=model,
                         integration_transport=httpx.MockTransport(deny_integration))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", trust_env=False,
            event_hooks={"request": [guard]},
        ) as client:
            if (await client.get("/api/session")).status_code != 401:
                raise RuntimeError("Anonymous API request did not require a role key.")
            client.headers["Authorization"] = "Bearer " + settings["OPERATOR_TOKEN"]
            (await client.get("/api/readiness")).raise_for_status()
            base = "/api/projects/default/conversations"
            chat = (await client.post(base, json={"title": "Local verification"})).raise_for_status().json()
            path = base + "/" + chat["id"]
            for prompt in prompts:
                turn = {}
                turns.append(turn)
                post = await client.post(path + "/messages", json={"mode": "direct", "prompt": prompt})
                run_path = path + "/runs/" + post.raise_for_status().json()["id"]
                try:
                    async with asyncio.timeout(110):
                        (await client.get(run_path + "/stream")).raise_for_status()
                except TimeoutError:
                    raise RuntimeError("The local conversation exceeded its verification deadline.") from None
                run = (await client.get(run_path)).raise_for_status().json()
                events = await run_events(client, run_path)
                turn["calls"] = run["usage"]["calls"]
                calls = [event["detail"] for event in events if event["kind"] == "model.call"]
                turn["models"] = [c["model"] for c in calls if c.get("provider") == "local"
                                  and c.get("model") == model and c.get("simulated") is False]
                if (run["status"] != "completed" or turn["calls"] != 1 or len(calls) != 1
                        or calls[0].get("provider") != "local"
                        or calls[0].get("simulated") is not False or calls[0].get("estimated") is not False
                        or calls[0].get("model") != model or not calls[0].get("output_tokens")
                        or run["result"].get("simulated") is not False):
                    raise RuntimeError("The API did not complete one attributable local model call for this turn.")
                turn["passed"] = reference == run["result"]["answer"].strip()
                if not turn["passed"]:
                    raise RuntimeError("The selected model did not return the expected reference.")
