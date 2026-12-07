"""Broker-owned verifier for the registered family-12 diagnostic."""

from dataclasses import asdict
from functools import lru_cache
import os
from threading import BoundedSemaphore
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field

from execution.protocol import ExecutionError, Strict
from execution.sandbox import ContainerSandbox, SandboxError
from lab.dynamic.artifacts.verify import verify_artifact
from lab.dynamic.cohort import GENERATOR_VERSION, canonical, digest, generate_case
from lab.dynamic.contract import AdapterUnavailable
from lab.learning.artifacts import GRADE_SECONDS, IMAGE, is_public_repair
from lab.learning.receipts import MAX_ANSWER_BYTES


class RepairTrial(Strict):
    generator: Literal["relay-dynamic-v1"]
    stage: Literal["diagnostic"]
    slot: Annotated[int, Field(ge=0, lt=6)]
    draw: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    language: Literal["en", "he"]
    difficulty: Literal["easy", "medium", "hard"]
    case_id: Annotated[str, Field(pattern=r"^d12-[0-9a-f]{20}$")]
    public_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    oracle_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    image: Annotated[str, Field(pattern=r"^sha256:[a-f0-9]{64}$")]
    source: Annotated[str, Field(min_length=1, max_length=MAX_ANSWER_BYTES)]


_SLOT = BoundedSemaphore(1)


@lru_cache(maxsize=2)
def _preflight(sandbox, minute):
    try:
        sandbox.check_available()
    except SandboxError:
        return None
    return sandbox.image


def dispatch(project, operation, args, sandbox, cancel):
    trial = None
    if operation == "learning.repair_probe":
        if args:
            raise ExecutionError("invalid_arguments", "The repair probe takes no arguments")
    else:
        trial = RepairTrial.model_validate(args)
    pin = os.environ.get("RELAY_LEARNING_ARTIFACT_IMAGE", "")
    if sandbox is None or not IMAGE.fullmatch(pin) or pin != sandbox.image:
        if trial is None:
            return {"image": None}
        raise ExecutionError("capability_denied", "Learning repair is disabled on this broker")
    if trial is None:
        return {"image": _preflight(sandbox, int(monotonic() // 60))}
    if trial.image != pin or trial.generator != GENERATOR_VERSION:
        raise ExecutionError("conflict", "The repair verifier configuration changed")
    if len(trial.source.encode()) > MAX_ANSWER_BYTES or not trial.source.strip():
        raise ExecutionError("invalid_arguments", "Invalid single-file repair")
    case = generate_case(12, trial.draw, trial.slot, trial.difficulty, trial.language)
    public = asdict(case.public)
    if (
        trial.case_id != public["id"]
        or trial.public_digest != digest(public)
        or trial.oracle_digest != digest([case.expected, case.rubric])
        or not is_public_repair(public)
    ):
        raise ExecutionError("conflict", "Diagnostic registration does not match the local verifier")
    (path,) = public["inputs"]["editable_files"]
    files = {path: trial.source}
    # Only one verifier across projects. Keep the tighter Python profile even
    # when the full broker uses a web image with a larger process/memory limit.
    if not _SLOT.acquire(blocking=False):
        raise ExecutionError("capacity", "The isolated repair verifier is busy")
    try:
        python = (
            sandbox
            if sandbox.profile == "python"
            else ContainerSandbox(
                image=pin,
                engine=sandbox.engine,
                profile="python",
                socket_path=sandbox.socket_path,
            )
        )
        checks = verify_artifact(
            case, canonical({"files": files}), python, timeout=GRADE_SECONDS, cancel=cancel
        )
    except (SandboxError, AdapterUnavailable):
        raise ExecutionError("sandbox_unavailable", "Isolated repair verification is unavailable") from None
    except TimeoutError:
        raise ExecutionError("sandbox_timeout", "The isolated repair observation expired") from None
    finally:
        _SLOT.release()
    return {"checks": checks, "request_digest": digest([project, args]), "source_sha256": digest(files)}
