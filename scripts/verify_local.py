"""Exercise two direct conversation turns with a selected installed Ollama model."""

import asyncio
import secrets
from tempfile import TemporaryDirectory

import httpx

from backend.app import create_app
from scripts.local_runtime import model_preflight


async def verify(env):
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
                    MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1", MODEL_LOCAL_NAME=model, TASK_ACTIVE="1",
                    MODEL_TIMEOUT_SECONDS="90", TASK_TIMEOUT_SECONDS="100", TASK_TOKENS="4096",
                    RELAY_AUTOMATIONS_DISABLED="1")
    settings.update({role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")})
    reference = "RELAY-" + secrets.token_hex(3).upper()
    prompts = [f"Remember the parcel reference {reference}. Reply with just the reference.",
               "מה היה קוד החבילה בהודעה הקודמת? השב רק בקוד."]
    with TemporaryDirectory(prefix="relay-local-verify-") as directory:
        app = create_app({**settings, "DATA_DIR": directory})
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", trust_env=False
        ) as client:
            if (await client.get("/api/session")).status_code != 401:
                raise RuntimeError("Anonymous API request did not require a role key.")
            client.headers["Authorization"] = "Bearer " + settings["OPERATOR_TOKEN"]
            (await client.get("/api/readiness")).raise_for_status()
            base = "/api/projects/default/conversations"
            chat = (await client.post(base, json={"title": "Local verification"})).raise_for_status().json()
            path = base + "/" + chat["id"]
            for prompt in prompts:
                post = await client.post(path + "/messages", json={"mode": "direct", "prompt": prompt})
                run_path = path + "/runs/" + post.raise_for_status().json()["id"]
                try:
                    async with asyncio.timeout(110):
                        (await client.get(run_path + "/stream")).raise_for_status()
                except TimeoutError:
                    raise RuntimeError("The local conversation exceeded its verification deadline.") from None
                run = (await client.get(run_path)).raise_for_status().json()
                events = (await client.get(run_path + "/events")).raise_for_status().json()
                calls = [event["detail"] for event in events if event["kind"] == "model.call"]
                if (run["status"] != "completed" or len(calls) != 1 or calls[0].get("provider") != "local"
                        or calls[0].get("simulated") is not False or calls[0].get("estimated") is not False
                        or calls[0].get("model") != model or not calls[0].get("output_tokens")
                        or run["result"].get("simulated") is not False):
                    raise RuntimeError("The API did not complete one attributable local model call for this turn.")
                if reference not in run["result"]["answer"]:
                    raise RuntimeError("The selected model did not return the expected reference.")
    print(f"Verified access, scheduler readiness, two direct turns and cross-turn recall using {model}.")
