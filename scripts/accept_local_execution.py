"""Check one pinned local model on disposable Relay chat and optional software work."""

import argparse
import asyncio
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import platform
import re
import secrets
import stat
from tempfile import TemporaryDirectory
from time import monotonic

import httpx

from backend.app import create_app
from backend.runtime import INSTANCE_LOCK
from execution.protocol import fingerprint
from execution.sandbox import ContainerSandbox, SandboxError
from models import Gateway
from models.hardware import NativeHardwareProbe
from scripts import accept_expenses as expenses
from scripts import fresh_evaluation as fresh
from scripts import accept_repository_model as repository, accept_website as website
from scripts.acceptance_profile import AcceptanceProfile
from scripts.intelligence_trial import deny_integration, host_gate, inventory
from scripts.local_runtime import model_preflight, runtime_environment
from scripts.validation_evidence import revision, write_receipt


CHAT_GOAL = "What is the capital city of Japan? Answer with the city name only."
REPAIR_PROMPT = "Fix the invoice bug in this repository. " + repository.REPAIR
CAPS = {
    "chat": (60, 8_000, 3),
    "repository": (180, 24_000, 10),
    "website": (180, 24_000, 10),
    "expenses": (240, 36_000, 12),
}


class Blocked(RuntimeError):
    """A sanitized prerequisite identifier."""


@contextmanager
def idle_workbench(root):
    """Guard the identified live data directory without creating or changing its files."""
    try:
        fd = os.open(Path(root) / INSTANCE_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        yield
        return
    except OSError:
        raise Blocked("workbench_lock_unreadable") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Blocked("workbench_lock_unreadable")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("workbench_active") from None
        yield
    finally:
        os.close(fd)


def settings(profile, context, lane):
    seconds, tokens, calls = CAPS[lane]
    return {
        **profile.settings(),
        "MODEL_CONTEXT_TOKENS": str(context),
        "MODEL_LOCAL_ENGINE": "ollama",
        "MODEL_HARDWARE_MODE": "eco",
        "MODEL_LOCAL_MAX_PARALLEL": "1",
        "MODEL_ENGINE_PARALLEL": "1",
        "MODEL_TIMEOUT_SECONDS": str(min(120 if lane == "expenses" else 60, seconds)),
        "RELAY_LOCAL_REQUIRE_KEY": "1",
        "RELAY_AUTOMATIONS_DISABLED": "1",
        "RELAY_CHAT_MODEL_CALL_LIMIT": str(calls),
        "TASK_ACTIVE": "1",
        "TASK_QUEUED": "1",
        "TASK_TIMEOUT_SECONDS": str(seconds),
        "TASK_TOKENS": str(tokens),
    }


async def ready_model(profile, context, pin, state):
    async def check(client):
        installed, warm = await inventory(client, profile.model)
        if "sha256:" + installed["digest"].removeprefix("sha256:") != pin:
            raise Blocked("selected_model_digest_changed")
        response = await client.get("/api/ps")
        response.raise_for_status()
        if any(item["name"] != profile.model for item in response.json()["models"]):
            raise Blocked("other_model_resident")
        hardware = await asyncio.to_thread(NativeHardwareProbe())
        try:
            host_gate(hardware, installed, warm)
        except RuntimeError:
            raise Blocked("host_resource_guard") from None
        gateway = Gateway.from_env(settings(profile, context, "chat"), selection_path=state)
        selected = await gateway.verify_runtime_model(profile.model)
        if not selected or selected[0] != profile.model:
            raise Blocked("unverified_effective_model_context")
        return {"effective_context_tokens": selected[1], "residency": "warm" if warm else "cold",
                "available_ram_mib": hardware.ram_available_mib,
                "thermal": hardware.thermal, "memory_pressure": hardware.pressure}
    try:
        async with asyncio.timeout(10):
            async with httpx.AsyncClient(base_url=profile.endpoint.removesuffix("/v1"), timeout=4,
                                         trust_env=False, follow_redirects=False) as client:
                return await check(client)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, TimeoutError):
        raise Blocked("local_model_readiness_failed") from None


def provenance(run, events, model):
    """Attribute the result without prescribing a graph or counting estimates as measurements."""
    usage = run.get("usage") or {}
    calls = [event["detail"] for event in events if event["kind"] in {"model.call", "intent.classified"}]
    repository.require((run.get("result") or {}).get("simulated") is False
                       and type(usage.get("cost_usd")) in (int, float) and usage["cost_usd"] == 0
                       and type(usage.get("calls")) is int and usage["calls"] >= len(calls) > 0
                       and all(call.get("provider") == call.get("transport") == "local"
                               and call.get("model") == model and call.get("simulated") is False for call in calls),
                       "local_model_provenance")
    return {"confirmed_model_events": len(calls)}


@asynccontextmanager
async def chat_api(root, model_settings, *, model=None):
    roles = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    app = create_app({**model_settings, **roles, "DATA_DIR": str(root)}, pinned_model=model,
                     integration_transport=httpx.MockTransport(deny_integration))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", trust_env=False,
            headers={"Authorization": "Bearer " + roles["OPERATOR_TOKEN"]}) as client:
        yield client


async def brief_chat(root, model_settings, model, observation):
    async with chat_api(root, model_settings, model=model) as api:
        (await api.get("/api/readiness")).raise_for_status()
        base = "/api/projects/default/conversations"
        chat = (await api.post(base, json={"title": "Local execution smoke"})).raise_for_status().json()["id"]
        url = f"{base}/{chat}"
        response = await api.post(url + "/messages", json={"prompt": CHAT_GOAL})
        run_id = response.raise_for_status().json()["id"]
        observation["submitted"] = True
        row, events = await repository.observe_run(api, f"{url}/runs/{run_id}",
                                                   timeout=CAPS["chat"][0] + 5, receipt=observation)
        repository.require(row["status"] == "completed", "chat_not_completed")
        proof = provenance(row, events, model)
        repository.require(row["result"]["answer"].strip().casefold().rstrip(".") == "tokyo", "chat_answer_incorrect")
        return {**proof, "verified_checks": 1}


async def small_repair(root, sandbox, model_settings, model, observation):
    roles = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    async with repository.repository_api(root, sandbox, {**model_settings, **roles}, pinned_model=model) as api:
        (await api.get("/api/readiness")).raise_for_status()
        url = await repository.seed(api)
        original = await repository.action(api, "terminal.run", {"argv": list(repository.CHECK)})
        repository.require(original["exit_code"] == 1 and "Ran 2 tests" in original["stderr"]
                           and "FAILED (failures=2)" in original["stderr"], "original_tests_did_not_fail")
        response = await api.post(url + "/messages", json={
            "prompt": REPAIR_PROMPT,
        }, headers={"Authorization": "Bearer " + roles["OPERATOR_TOKEN"]})
        job = response.raise_for_status().json()
        observation["submitted"] = True
        repository.require(job["strategy"] == "repository", "goal_not_routed_to_repository")
        row, events = await repository.observe_run(api, f"{url}/runs/{job['id']}",
                                                   timeout=CAPS["repository"][0] + 5, receipt=observation)
        repository.require(row["status"] == "completed", "repository_not_completed")
        proof = provenance(row, events, model)
        adoption = row["result"]["repository"]["adoption"]
        # Only the evaluator approves adoption, only into this disposable project.
        await repository.action(api, "repository.adopt", adoption, approved=True)
        files = await repository.snapshot(api)
        repository.require(files["test_invoice.py"] == repository.FILES["test_invoice.py"].encode(),
                           "original_tests_changed")
        observation["artifact"] = {"source_sha256": fingerprint(files),
                                   "candidate_revision": adoption["candidate_revision"]}
        graded = await asyncio.to_thread(repository.grade, sandbox, files, feature=False)
        return {**proof, "verified_checks": graded}


async def run_lane(root, lane, sandbox, profile, context, observation):
    prompts = {"chat": (CHAT_GOAL,), "repository": (REPAIR_PROMPT,), "website": (website.GOAL,),
               "expenses": (expenses.BUILD, expenses.FOLLOW_UP)}
    if fresh.published(prompts[lane]):
        raise Blocked(fresh.HISTORICAL_BLOCKER)
    model_settings = settings(profile, context, lane)
    if lane == "chat":
        return await brief_chat(root, model_settings, profile.model, observation)
    if lane == "repository":
        return await small_repair(root, sandbox, model_settings, profile.model, observation)
    if lane == "expenses":
        return await expenses.attempt(root, sandbox, model_settings, profile.model, observation,
                                      provenance=provenance, run_seconds=CAPS[lane][0] + 5)
    return await website.attempt(root, sandbox, model=profile.model, endpoint=profile.endpoint,
                                 model_settings=model_settings, run_seconds=CAPS[lane][0] + 5,
                                 observation=observation, provenance=provenance)


async def detect_profile(runtime, endpoint, expected_digest):
    """Pick a verification candidate from local inventory without loading weights."""
    AcceptanceProfile(endpoint=endpoint, expected_digest=expected_digest)
    result = await model_preflight({**runtime, "MODEL_LOCAL_URL": endpoint})
    if result["model_state"] == "installed":
        return AcceptanceProfile(result["model"], endpoint, expected_digest), "installed"
    reason = {"unknown": "endpoint_unavailable", "missing": "model_missing"}[result["model_state"]]
    return None, reason


def measure(profile, *, context, image, engine, socket, run, development, operator_state, software=False,
            model_endpoint=None, model_detection="model_missing"):
    if image is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Use a full preinstalled execution image ID")
    start, dirty = revision()
    selected = ["chat"]
    if development:
        selected.append("repository")
    if development or software:
        selected.append("website")
    if software:
        selected.append("expenses")
    execution = development or software
    report = {
        "suite": "local-execution-smoke", "version": 1, "status": "BLOCKED", "commit_sha": start,
        "dirty_before": dirty, "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": {"system": platform.system(), "arch": platform.machine()},
        "mode": "live" if run else "preflight",
        "model": {"name": profile.model if profile else None, "endpoint": profile.endpoint if profile else model_endpoint,
                  "expected_digest": profile.expected_digest if profile else None,
                  "configured_context_tokens": context, "provider": "local"},
        "sandbox": {"image_id": image, "engine": engine, "ready": False} if execution else None,
        "lanes": {name: {"status": "BLOCKED" if name in selected else "NOT_REQUESTED", "attempts": []} for name in CAPS},
        "blockers": [],
    }
    pin, state = profile.inventory() if profile else (None, model_detection)
    report["model"].update(digest=pin, inventory=state)
    if state != "installed":
        report["blockers"].append(state)
    if run and dirty:
        report["blockers"].append("checkout_dirty")
    sandbox = None
    if execution:
        try:
            sandbox = ContainerSandbox(image=image, engine=engine, socket_path=socket)
            sandbox.check_available()
            report["sandbox"]["ready"] = True
        except SandboxError as exc:
            sandbox = None
            blocker = "enforcing_engine_or_pinned_image_unavailable" if image else "preinstalled_execution_image_unselected"
            report["sandbox"].update(code=exc.code, detail=str(exc))
            for lane in selected[1:]:
                report["lanes"][lane]["blocker"] = blocker
    if not report["blockers"]:
        try:
            with idle_workbench(operator_state), TemporaryDirectory(prefix="relay-smoke-", dir="/tmp") as tmp:
                directory = Path(tmp)
                for lane in selected:
                    receipt = report["lanes"][lane]
                    if "blocker" in receipt:
                        continue
                    if profile.inventory() != (pin, "installed"):
                        receipt["blocker"] = "selected_model_digest_changed"
                        continue
                    lane_dir = directory / lane
                    lane_dir.mkdir(mode=0o700)
                    try:
                        receipt.update(asyncio.run(ready_model(profile, context, pin, lane_dir)))
                    except Blocked as exc:
                        receipt["blocker"] = str(exc)
                        continue
                    receipt["status"] = "READY"
                    if not run:
                        continue
                    seconds, tokens, calls = CAPS[lane]
                    attempt = {"number": 1, "submitted": False, "status": "FAILED",
                               "budget": {"seconds": seconds, "tokens": tokens, "model_calls": calls}}
                    receipt["attempts"].append(attempt)
                    started = monotonic()
                    try:
                        attempt.update(asyncio.run(run_lane(lane_dir, lane, sandbox, profile, context, attempt)))
                        repository.require(profile.inventory() == (pin, "installed"), "selected_model_digest_changed")
                        attempt["status"] = "VERIFIED"
                    except Blocked as exc:
                        attempt.update(status="BLOCKED", reason=str(exc))
                        receipt["blocker"] = str(exc)
                    except (repository.CriterionFailed, website.Failed) as exc:
                        attempt["reason"] = str(exc)
                    except Exception as exc:
                        attempt["reason"] = type(exc).__name__
                    finally:
                        attempt["wall_seconds"] = round(monotonic() - started, 3)
                        receipt["status"] = attempt["status"]
        except Blocked as exc:
            report["blockers"].append(str(exc))
    end, dirty_after = revision()
    report.update(end_commit_sha=end, dirty_after=dirty_after)
    statuses = {report["lanes"][lane]["status"] for lane in selected}
    if start != end or dirty != dirty_after:
        report.update(status="FAILED", reason="checkout_changed_during_gate")
    elif "FAILED" in statuses:
        report["status"] = "FAILED"
    elif statuses in ({"READY"}, {"VERIFIED"}):
        report["status"] = next(iter(statuses))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Exact installed model. Defaults to the native Relay selection or local inventory.")
    parser.add_argument("--endpoint", help="Loopback Ollama URL. Defaults to the native Relay configuration.")
    parser.add_argument("--expected-digest", help="Expected full sha256 digest for comparison with a previous run")
    parser.add_argument("--context", type=int, choices=(4096, 8192, 16384), default=8192)
    parser.add_argument("--run-local-model", action="store_true", help="Enable bounded inference after readiness checks")
    parser.add_argument("--development", action="store_true", help="Include single-attempt repository and website gates")
    parser.add_argument("--software", action="store_true", help="Include an Auto website and a two-turn expense app")
    parser.add_argument("--image", help="Fully pinned preinstalled execution image ID for development")
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("--socket", help="Absolute Docker Unix socket path if different from the native default")
    parser.add_argument("--operator-state", type=Path, help="Actual workbench data directory to check for concurrent use")
    parser.add_argument("--output", type=Path, required=True, help="Fresh path for the private JSON receipt")
    args = parser.parse_args()
    if os.path.lexists(args.output):
        parser.error("Choose an unused receipt path")
    try:
        runtime, _ = runtime_environment()
        operator_state = args.operator_state or Path(runtime["DATA_DIR"])
        endpoint = args.endpoint or runtime.get("MODEL_LOCAL_URL") or AcceptanceProfile().endpoint
        if args.model:
            profile, detection = AcceptanceProfile(args.model, endpoint, args.expected_digest), "explicit"
        else:
            profile, detection = asyncio.run(detect_profile({**runtime, "DATA_DIR": str(operator_state)},
                                                            endpoint, args.expected_digest))
        report = measure(profile, context=args.context, image=args.image or None, engine=args.engine, socket=args.socket,
                         run=args.run_local_model, development=args.development, operator_state=operator_state,
                         software=args.software, model_endpoint=endpoint, model_detection=detection)
        write_receipt(args.output, report)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(report["status"], *(f"{name}={row['status']}" for name, row in report["lanes"].items()))
    return {"READY": 0, "VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
