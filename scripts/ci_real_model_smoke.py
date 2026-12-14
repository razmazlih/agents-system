"""Exercise local real inference through the authenticated Relay conversation API."""

import argparse
import asyncio
import json
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory

import httpx

from backend.app import create_app
from models import ModelError, RunBudget
from models.routing import RouteRequest
from scripts.accept_repository_model import wait_finished
from scripts.validation_evidence import revision, write_receipt

MODEL = "qwen2.5:1.5b"
# SHA-256 of the exact manifest at registry.ollama.ai/v2/library/qwen2.5/manifests/1.5b.
MODEL_DIGEST = "65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b"
ENGINE = "0.40.19"
ORIGIN = "http://127.0.0.1:11434"
SCOPE = "/api/projects/ci-model-smoke"
MAX_OUTPUT_BYTES = 1024
CASES = (
    ("reference_literal", "Record: parcel reference ZX-614; destination Port Elm; status ready.",
     {"reference": "ZX-614"}),
    ("status_literal", "Record: invoice reference XC-207; status awaiting payment; amount 310 cents.",
     {"status": "awaiting payment"}),
)
ALLOWED_RELAY_ERRORS = frozenset({
    "provider_unavailable", "model_unavailable", "invalid_report", "deadline",
    "budget_exhausted", "verification_failed", "invalid_task", "isolated_required",
})


class Blocked(Exception):
    """The expected infrastructure or identity was unavailable."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def grade(answer, expected):
    if not isinstance(answer, str) or len(answer.encode()) > MAX_OUTPUT_BYTES:
        return False
    try:
        observed = json.loads(answer, object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        return False
    return type(observed) is dict and observed == expected


async def identity(client):
    version = (await client.get(ORIGIN + "/api/version")).raise_for_status().json()
    tags = (await client.get(ORIGIN + "/api/tags")).raise_for_status().json()
    if not isinstance(version, dict) or version.get("version") != ENGINE:
        raise Blocked("engine_version_mismatch")
    if not isinstance(tags, dict) or not isinstance(tags.get("models"), list):
        raise Blocked("model_inventory_unavailable")
    models = tags["models"]
    if (len(models) != 1 or not isinstance(models[0], dict)
            or models[0].get("name") != MODEL
            or models[0].get("digest", "").removeprefix("sha256:") != MODEL_DIGEST
            or models[0].get("remote_model") or models[0].get("remote_host")):
        raise Blocked("model_digest_mismatch")


def token_count(value):
    return value if type(value) is int and 0 <= value <= 8192 else None


def attributed(row, events):
    result = row.get("result") or {}
    usage = row.get("usage") or {}
    calls = [event.get("detail", {}) for event in events if event.get("kind") == "model.call"]
    verified = (
        row.get("status") == "completed"
        and result.get("simulated") is False
        and type(usage.get("calls")) is int and usage["calls"] == len(calls) == 1
        and type(usage.get("uncertain_calls")) is int and usage["uncertain_calls"] == 0
        and type(usage.get("cost_usd")) in (int, float) and usage["cost_usd"] == 0
        and all(call.get("provider") == "local" and call.get("model") == MODEL
                and call.get("simulated") is False and call.get("estimated") is False
                and type(call.get("cost_usd")) in (int, float) and call["cost_usd"] == 0
                and token_count(call.get("input_tokens")) and token_count(call.get("output_tokens"))
                for call in calls)
        and token_count(usage.get("input_tokens")) and token_count(usage.get("output_tokens"))
    )
    return bool(verified)


def prompt_for(content, expected, *, structured):
    key, = expected
    if structured:
        return f'Return the exact text value for the key "{key}". {content}'
    return (f"Extract the {key} from the record. Return only one valid JSON object with the "
            f'key "{key}" and its exact text value. No explanation or Markdown. {content}')


def historical_prompts():
    return tuple(prompt_for(content, expected, structured=structured)
                 for _, content, expected in CASES for structured in (False, True))


async def exercise(client, receipt):
    (await client.post("/api/projects", json={"id": "ci-model-smoke",
                                              "title": "CI model smoke"})).raise_for_status()
    for name, content, expected in CASES:
        chat = (await client.post(SCOPE + "/conversations", json={"title": name})).raise_for_status().json()
        path = SCOPE + "/conversations/" + chat["id"]
        prompt = prompt_for(content, expected, structured=False)
        posted = (await client.post(path + "/messages", json={"mode": "direct",
                                                               "prompt": prompt})).raise_for_status().json()
        run = path + "/runs/" + posted["id"]
        row = await wait_finished(client, run, timeout=42)
        events = (await client.get(run + "/events", params={"limit": 100})).raise_for_status().json()
        local = attributed(row, events)
        usage = row.get("usage") or {}
        errored = (row.get("error") or {}).get("code")
        receipt["cases"].append({
            "id": name,
            "real_local_call": local,
            "exact_json_pass": local and grade((row.get("result") or {}).get("answer"), expected),
            "input_tokens": token_count(usage.get("input_tokens")),
            "output_tokens": token_count(usage.get("output_tokens")),
            "relay_error": errored if errored in ALLOWED_RELAY_ERRORS else None,
        })
        # Do not repeatedly submit if the first run never produced attributable local output.
        if not local:
            break


async def exercise_structured(gateway, receipt):
    """Check the structured tool contract separately from ordinary chat display."""
    for name, record, expected in CASES:
        budget = RunBudget(max_tokens=2048, timeout_seconds=30)
        budget.limit_calls(1)
        case = {"id": name, "real_local_call": False, "exact_json_pass": False}
        receipt["structured_cases"].append(case)
        try:
            generation = await gateway.generate(
                agent="manager", system="Extract the requested record field. Return one JSON object.",
                prompt=prompt_for(record, expected, structured=True),
                budget=budget, allow_external=False, max_output_tokens=96, json_object=True,
                requirements=RouteRequest("structured"),
            )
        except ModelError:
            case["relay_error"] = "structured_model_error"
            break
        local = (generation.model == MODEL and generation.provider == "local"
                 and generation.simulated is False and generation.estimated is False
                 and generation.cost_usd == 0 and budget.calls == 1 and budget.uncertain_calls == 0
                 and bool(token_count(generation.input_tokens)) and bool(token_count(generation.output_tokens)))
        case.update(real_local_call=local, exact_json_pass=local and grade(generation.text, expected),
                    input_tokens=token_count(generation.input_tokens), output_tokens=token_count(generation.output_tokens))
        if not local:
            break


def require_fresh_protocol():
    from scripts.fresh_evaluation import HISTORICAL_BLOCKER, published

    # The original public fixture is pinned by this CI protocol. Substituting
    # another task would change the meaning of its receipt.
    if published(historical_prompts()):
        raise Blocked(HISTORICAL_BLOCKER)


async def measure(receipt):
    require_fresh_protocol()
    async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False) as provider:
        try:
            await identity(provider)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            raise Blocked("local_engine_unavailable") from None
        receipt["identity_before"] = True

        # Explicit standalone test configuration. Never read a Workbench .env or
        # inherit live credentials, integrations, external routes or a database.
        with TemporaryDirectory(prefix="relay-ci-model-") as directory:
            token = secrets.token_urlsafe(32)
            app = create_app({
                "DATA_DIR": directory,
                "ADMIN_TOKEN": token,
                "OPERATOR_TOKEN": secrets.token_urlsafe(32),
                "VIEWER_TOKEN": secrets.token_urlsafe(32),
                "RELAY_AUTOMATIONS_DISABLED": "1",
                "MODEL_PROVIDER": "local",
                "MODEL_CLOUD_MODE": "local-only",
                "MODEL_LOCAL_NAME": MODEL,
                "MODEL_LOCAL_URL": ORIGIN + "/v1",
                "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1",
                "MODEL_TIMEOUT_SECONDS": "30",
                "TASK_TIMEOUT_SECONDS": "40",
                "TASK_TOKENS": "2048",
                "TASK_ACTIVE": "1",
                "MODEL_LOCAL_CATALOG": json.dumps({
                    "version": 1, "models": [{
                        "name": MODEL, "engine": "ollama", "available": True,
                        "capabilities": ["conversation", "structured"],
                        "context_tokens": 4096, "memory_mib": 2400,
                        "quality": None, "latency_ms": None, "priority": 1,
                    }],
                }),
            })
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                headers={"Authorization": "Bearer " + token}, trust_env=False, timeout=10,
            ) as client:
                await exercise(client, receipt)
                if len(receipt["cases"]) == len(CASES) and all(row["real_local_call"] for row in receipt["cases"]):
                    await exercise_structured(app.state.engine.gateway, receipt)
        try:
            await identity(provider)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            raise Blocked("local_engine_identity_unavailable_after") from None
        receipt["identity_after"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh path for the sanitized receipt")
    parser.add_argument("--preflight-only", action="store_true",
                        help="Report a blocked protocol before provisioning the engine or weights")
    args = parser.parse_args()
    receipt = {
        "schema": 1, "suite": "small-model-smoke", "quality_qualified": False,
        "status": "blocked", "reason": "preflight_incomplete", "revision": None,
        "engine_version": ENGINE, "model": MODEL, "model_manifest_sha256": MODEL_DIGEST,
        "identity_before": False, "identity_after": False, "cases": [], "structured_cases": [],
    }
    try:
        receipt["revision"], dirty = revision()
        if dirty or not re.fullmatch("[0-9a-f]{40}", receipt["revision"]):
            raise Blocked("clean_revision_required")
        if args.preflight_only:
            require_fresh_protocol()
            return 0  # No grade or passing receipt until the actual smoke test runs.
        asyncio.run(measure(receipt))
    except Blocked as error:
        receipt["reason"] = str(error)
    except TimeoutError:
        receipt.update(status="failed", reason="relay_deadline")
    except Exception:
        # Public artifacts must never contain exceptions, output text or headers.
        receipt.update(status="failed", reason="relay_or_receipt_error")
    else:
        # Unconstrained chat remains a diagnostic; never mark its raw JSON as passing when it did not.
        passed = (len(receipt["cases"]) == len(CASES) and all(row["real_local_call"] for row in receipt["cases"])
                  and len(receipt["structured_cases"]) == len(CASES)
                  and all(row["exact_json_pass"] for row in receipt["structured_cases"]))
        receipt.update(status="passed" if passed else "failed", reason=None if passed else "smoke_checks_failed")
    write_receipt(args.output, receipt)
    print("Relay small-model smoke:", receipt["status"])
    return {"passed": 0, "failed": 1, "blocked": 2}[receipt["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
