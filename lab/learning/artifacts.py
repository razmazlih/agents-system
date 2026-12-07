"""Public learning repair contract and client for the isolated execution broker."""

import asyncio
from dataclasses import asdict
import re

from execution.protocol import ExecutionError
from lab.dynamic.cohort import GENERATOR_VERSION, digest
from lab.dynamic.grading import Grade, checks_grade, object_reply
from .contracts import LearningError
from .receipts import MAX_ANSWER_BYTES


GRADE_SECONDS = 12
IMAGE = re.compile(r"sha256:[a-f0-9]{64}")


def is_public_repair(public):
    """Allow the model to receive bounded source text for a single synthetic module."""
    if (
        type(public) is not dict
        or set(public) != {"id", "prompt", "inputs", "language", "lane"}
        or public["language"] not in ("en", "he")
        or type(public["prompt"]) is not str
        or not 0 < len(public["prompt"]) <= 4000
        or public["lane"] != "artifact"
        or not isinstance(public.get("id"), str)
        or not re.fullmatch(r"d12-[a-f0-9]{20}", public["id"])
    ):
        return False
    inputs = public.get("inputs")
    if (
        type(inputs) is not dict
        or set(inputs)
        != {"editable_files", "starter_files", "browser_contract", "browser_files", "runner", "example"}
        or inputs["runner"] != "command"
        or inputs["browser_files"] != {}
        or inputs["browser_contract"] is not None
    ):
        return False
    paths = inputs["editable_files"]
    if (
        type(paths) is not list
        or len(paths) != 1
        or type(paths[0]) is not str
        or not re.fullmatch(r"ship_[0-9]{4}/rules\.py", paths[0])
    ):
        return False
    files = inputs["starter_files"]
    if (
        type(files) is not dict
        or set(files) != {"solution.py", paths[0]}
        or any(type(body) is not str or not 0 < len(body) <= 1024 for body in files.values())
    ):
        return False
    example = inputs["example"]
    if type(example) is not dict or set(example) != {"orders"}:
        return False
    orders = example["orders"]
    schemas = ({"weight", "rate"}, {"start", "end"}, {"count", "cents"})
    return (
        type(orders) is list
        and len(orders) == 2
        and all(
            type(row) is dict
            and set(row) in schemas
            and all(type(value) is int and 0 <= value <= 1440 for value in row.values())
            for row in orders
        )
    )


async def repair_image(broker, project):
    if broker is None:
        return None
    try:
        async with asyncio.timeout(12):
            response = await broker.call(project, "learning.repair_probe")
        image = response.get("image")
        return (
            image
            if set(response) == {"image"} and isinstance(image, str) and IMAGE.fullmatch(image)
            else None
        )
    except (ExecutionError, TimeoutError):
        return None


async def observe_repair(broker, project, experiment, step, case, answer):
    """Bind a single submitted edit to the registered case and independent broker observation."""
    from .protocol import STEPS

    plan = experiment["plan"]
    stage, _, offset = STEPS[step]
    public = asdict(case.public)
    if stage != "diagnostic" or case.family.number != 12 or not is_public_repair(public):
        raise LearningError("invalid_input")
    slot = plan["diagnostic"]["slots"][offset]
    if (
        slot["family"] != 12
        or slot["case_id"] != public["id"]
        or slot["input_digest"] != digest(public["inputs"])
        or "proposal" in slot
    ):
        raise LearningError("conflict")
    image = plan["scope"]["repair_image"]
    receipt = {
        "image": image,
        "checks_total": len(case.rubric),
        "checks_passed": 0,
        "source_sha256": None,
        "status": "invalid_submission",
    }
    (path,) = public["inputs"]["editable_files"]
    try:
        submitted = (
            object_reply(answer) if type(answer) is str and len(answer.encode()) <= MAX_ANSWER_BYTES else {}
        )
        files = submitted.get("files")
        valid = (
            set(submitted) == {"files"}
            and type(files) is dict
            and set(files) == {path}
            and type(files[path]) is str
            and files[path].strip()
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        valid = False
    if not valid:
        return Grade(False, {}, "invalid_artifact_submission"), receipt
    receipt.update(source_sha256=digest(files), status="unavailable")
    if broker is None or not isinstance(image, str) or not IMAGE.fullmatch(image):
        return None, receipt
    request = {
        "generator": GENERATOR_VERSION,
        "stage": stage,
        "slot": offset,
        "draw": slot["seed"],
        "language": slot["language"],
        "difficulty": slot["difficulty"],
        "case_id": public["id"],
        "public_digest": digest(public),
        "oracle_digest": digest([case.expected, case.rubric]),
        "image": image,
        "source": files[path],
    }
    try:
        async with asyncio.timeout(GRADE_SECONDS + 4):
            observed = await broker.call(project, "learning.repair_grade", request)
    except TimeoutError:
        return None, {**receipt, "status": "timeout"}
    except ExecutionError as error:
        if error.code == "capacity":
            raise LearningError("capacity") from None
        return None, {**receipt, "status": "timeout" if error.code == "sandbox_timeout" else "unavailable"}
    if (
        set(observed) != {"request_digest", "source_sha256", "checks"}
        or observed["request_digest"] != digest([project, request])
        or observed["source_sha256"] != receipt["source_sha256"]
    ):
        raise LearningError("invalid_input")
    try:
        grade = checks_grade(case, observed["checks"])
    except (TypeError, ValueError, AttributeError):
        raise LearningError("invalid_input") from None
    return grade, {
        **receipt,
        "status": "passed" if grade.passed else "failed",
        "checks_passed": sum(observed["checks"].values()),
    }
