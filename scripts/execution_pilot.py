"""Compare Auto on public development cases. No grading or runtime overrides."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import httpx

from scripts import accept_relay_next as evaluation
from scripts import fresh_evaluation as fresh
from scripts.accept_local_execution import idle_workbench, ready_model, settings
from scripts.acceptance_profile import AcceptanceProfile
from scripts.execution_observations import ObservedBroker, summarize_events
from scripts.fixtures.execution_controls import CASES as CONTROLS
from scripts.fixtures.execution_pilot import CASES as PILOT
from scripts.fixtures.execution_reliability import CASES as RELIABILITY, TRANSFER

CASES = PILOT + RELIABILITY + CONTROLS + (TRANSFER,)


class TraceClient:
    """Capture a turn before external grading, never exposing project/user content."""

    def __init__(self, api, delivery, row, explicit):
        self.api, self.delivery, self.row = api, delivery, row
        self.explicit = explicit
        self.events = None
        self.turn = None

    async def post(self, url, **kwargs):
        if url.endswith("/messages"):
            self.turn = self.row["turns"][-1]
            self.events = None
            self.delivery.observations.reset()
            if self.explicit and self.turn["number"] == self.row["turn_count"]:
                kwargs["json"] = dict(kwargs["json"], mode=self.explicit)
        response = await self.api.post(url, **kwargs)
        if url.endswith("/messages") and response.status_code != 202:
            self.finish()
        return response

    async def get(self, url, **kwargs):
        response = await self.api.get(url, **kwargs)
        if url.endswith("/events") and response.is_success:
            batch = response.json()
            self.events = (self.events or []) + batch
            if len(batch) < kwargs["params"]["limit"]:
                self.finish(complete=True)
        return response

    def finish(self, *, complete=False):
        if self.turn is None:
            return
        self.turn["broker"] = self.delivery.observations.summary()
        self.turn["observations"] = summarize_events(self.events if complete else None)
        self.turn["output_limits"] = [e["detail"]["output_limit"] for e in ((self.events or []) if complete else ())
                                     if e["kind"] == "model.route" and e["detail"].get("phase") == "dispatch"
                                     and type(e["detail"].get("output_limit")) is int]
        self.turn = None


async def exercise(case, profile, image, explicit):
    pin, status = profile.inventory()
    if status != "installed" or pin != profile.expected_digest:
        raise RuntimeError("Pinned model unavailable")
    sandbox = evaluation.ContainerSandbox(image=image)
    await asyncio.to_thread(sandbox.check_available)
    config = {**settings(profile, 8192, "repository"), "TASK_TIMEOUT_SECONDS": str(evaluation.TASK_SECONDS),
              "TASK_TOKENS": str(evaluation.TASK_TOKENS), "RELAY_CHAT_MODEL_CALL_LIMIT": str(evaluation.CALL_LIMIT)}
    row = {"id": case.id, "group": case.group, "mode": explicit or "auto", "turns": [],
           "image": image, "model": pin, "context": 8192, "calls_limit": evaluation.CALL_LIMIT,
           "tokens_limit": evaluation.TASK_TOKENS, "seconds_limit": evaluation.TASK_SECONDS,
           "false_success": False,
           "turn_count": len(case.prompts), "case_hash": hashlib.sha256(repr(case).encode()).hexdigest()}
    with TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp).resolve()
        row["host"] = await ready_model(profile, 8192, pin, root / "preflight")
        async with evaluation.services(
            root, sandbox, client_role="ADMIN" if case.source else "OPERATOR", model_settings=config,
            pinned_model=profile.model, broker_factory=ObservedBroker,
            integration_transport=httpx.MockTransport(evaluation.deny_integration),
        ) as (api, delivery):
            client = TraceClient(api, delivery, row, explicit)
            start = monotonic()
            try:
                row["checks"] = await evaluation.exercise(client, sandbox, delivery, case, profile, row, 241029)
                row["status"] = "VERIFIED"
            except (evaluation.CriterionFailed, evaluation.WebsiteFailed, TimeoutError, httpx.HTTPError,
                    evaluation.SandboxError) as exc:
                blocker = evaluation.resource_blocker(row["turns"])
                row["status"] = "BLOCKED" if blocker else "FAILED"
                row["reason"] = blocker or (str(exc) if type(exc) in (evaluation.CriterionFailed, evaluation.WebsiteFailed)
                                            else type(exc).__name__)
                if len(row["turns"]) == len(case.prompts) and not blocker:
                    last = row["turns"][-1]
                    row["false_success"] = last.get("terminal_state") == "completed" and bool(
                        last.get("completed_delivery") or last.get("completion_status") in {"verified", "review_required"})
            finally:
                client.finish()
                row["seconds"] = round(monotonic() - start, 3)
    if profile.inventory() != (pin, "installed"):
        raise RuntimeError("Pinned model changed")
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, choices=[case.id for case in CASES])
    parser.add_argument("--model", required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--operator-state", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--explicit", choices=("engineering", "repository"), help="Diagnostic only, last turn")
    args = parser.parse_args()
    case = next(c for c in CASES if c.id == args.case)
    fresh.guard_published(parser, case.prompts)
    if args.explicit and args.explicit != ("repository" if case.source else "engineering"):
        parser.error("Explicit route must match the fixture")
    profile = AcceptanceProfile(args.model, expected_digest=args.expected_digest)
    with idle_workbench(args.operator_state), args.output.open("x") as output:
        row = asyncio.run(exercise(case, profile, args.image, args.explicit))
        json.dump(row, output, indent=2)
        print(args.case, row["status"], row.get("reason", ""), row["seconds"])
    return {"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[row["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
