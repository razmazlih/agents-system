"""Evaluator-side Auto trials. The caller owns private criteria, grading and the terminal ledger entry."""

import re
import secrets
from time import monotonic

import httpx

from scripts.accept_repository_model import observe_run, require
from scripts.execution_observations import inference_trace, summarize_events
from scripts.fresh_evaluation import SubmissionGuard
from scripts.relay_next_page import download_verified


async def observe_fresh(api, publication, ticket, prompts, inventory, receipt, *, strength="medium", timeout=540):
    """Use a fresh project from accept_development.services and an evaluator-owned broker.

    An already-reserved task can include intentional follow-ups. Check every delivered snapshot
    before the service closes. Returns private material to the caller, never to the next prompt.
    """
    require(0 < len(prompts) <= 10 and 0 < timeout <= 600, "invalid_trial_bounds")
    require(publication.publish_count == 0, "trial_publication_not_clean")
    base = "/api/projects/default/conversations"
    current = (await api.get(base)).raise_for_status().json()
    require(current == [], "trial_conversation_not_clean")
    conversation = (await api.post(base, json={"title": "Local evaluation"})).raise_for_status().json()
    chat = base + "/" + conversation["id"]
    guard = SubmissionGuard(ticket, prompts)
    api.event_hooks["request"].append(guard)
    turns = receipt["turns"] = []
    evidence = []
    try:
        for prompt in prompts:
            row = {}
            turns.append(row)
            request_id = secrets.token_hex(16)
            before = publication.publish_count
            publication.observations.reset()
            start = monotonic()
            try:
                response = await api.post(chat + "/messages", timeout=timeout, json={
                    "prompt": prompt, "request_id": request_id, "mode": "auto", "strength": strength,
                })
                row["http"] = response.status_code
                if response.status_code != 202:
                    row["seconds"] = round(monotonic() - start, 3)
                    code = response.json().get("code")
                    row["terminal_code"] = code if re.fullmatch(r"[a-z_]{1,64}", str(code or "")) else "submission_failed"
                    break
                run_id = response.json()["id"]
            except httpx.TransportError:
                # Never retry an ambiguous write or spend a second evaluation exposure.
                lookup = await api.get(chat + "/messages/receipts/" + request_id)
                run_id = lookup.raise_for_status().json().get("run_id")
                require(run_id, "trial_submission_unknown")
                row["reconciled"] = True
            run, events = await observe_run(api, chat + "/runs/" + run_id, timeout=timeout, receipt=row)
            row.update(seconds=round(monotonic() - start, 3), strategy=run.get("strategy"),
                       broker=publication.observations.summary(), observations=summarize_events(events),
                       inference=inference_trace(events, run["usage"], inventory))
            result = run.get("result") or {}
            row["simulated"] = result.get("simulated")
            issued = result.get("delivery")
            row["source_method"] = (result.get("engineering") or {}).get("source_method")
            row["build_path"] = (result.get("engineering") or {}).get("build_path")
            row["publications"] = publication.publish_count - before
            require(row["publications"] == int(bool(issued)) and (not issued or run["status"] == "completed"),
                    "trial_publication_mismatch")
            archive, files = None, None
            if issued:
                archive, files = await download_verified(issued, publication.last_url)
                row["artifact"] = {key: issued[key] for key in ("sha256", "source_sha256", "bytes")}
            evidence.append((run, events, archive, files))
            if run["status"] != "completed":
                break
    finally:
        api.event_hooks["request"].remove(guard)
    return evidence


def require_local_turns(receipt, count):
    """Passing this check establishes provenance only. External grading is still required."""
    turns = receipt["turns"]
    require(len(turns) == count > 0 and all(
        row.get("terminal_state") == "completed" and row.get("simulated") is False
        and row["accounting"].get("cost_usd") == 0
        and row["accounting"].get("uncertain_calls") == 0 and row["inference"]["accounted"]
        and row["inference"]["models_confirmed"] for row in turns
    ), "trial_unconfirmed_local_inference")
