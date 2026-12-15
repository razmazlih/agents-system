"""Bounded duration hints for full gates. No cached result is a test result."""

import json
import math
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
import time

from scripts.regression.inputs import digest
from scripts.regression.schedule import MAX_AGE
from scripts.regression.worker import _unique
from scripts.validation_evidence import TIMEOUTS


TIERS = ("integration", "browser", "oci")
# One bounded, printable GitHub job output per tier, below Linux's
# single-environment-variable limit. Keep the workflow in sync.
MAX_BYTES = 110_000
INVALID = (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError)


def _inputs(tier, files):
    from scripts.regression.verification import timing_inputs
    common = ("requirements", "scripts/regression/parallel.py", "scripts/test_offline.py",
              "scripts/regression/hosted_timings.py", "scripts/setup")
    locks = {key: value[1] for key, value in files.items() if key.startswith(common)}
    return digest([1, tier, platform.system(), platform.machine(), list(sys.version_info[:3]),
                   timing_inputs(tier, files), locks])


def _key(tier, files, case):
    from scripts.regression.verification import _module_input
    # The browser fingerprint covers its full fixture directory, including
    # the second invocation of application.js with a distinct logical ID.
    if tier == "browser":
        return digest(case)
    module = case.rsplit(".", 2)[0]
    stamp = _module_input(module, files)
    # Integration modules are indivisible. One mean per module scales with
    # the number of fixtures, even when thousands of methods are added.
    owner = module if tier == "integration" else case
    return digest([owner, stamp]) if stamp else None


def _duration(tier, value):
    if type(value) not in (float, int) or not 0 <= value <= TIMEOUTS[tier] or not math.isfinite(value):
        raise ValueError("Invalid hosted duration")
    return value


def encode(tier, files, seconds, previous, now):
    """Refresh only observed IDs. A new observation carries half the weight."""
    totals, counts = {}, {}
    for case, value in seconds.items():
        key = _key(tier, files, case)
        if key is not None:
            current = _duration(tier, value)
            prior = _duration(tier, previous.get(case, current))
            totals[key] = totals.get(key, 0) + (prior + current) / 2
            counts[key] = counts.get(key, 0) + 1
    samples = {key: round(total / counts[key], 6) for key, total in totals.items()}
    return dict(observed=now, inputs=_inputs(tier, files), seconds=samples)


def decode(data, tier, files, ids, now):
    if not isinstance(data, dict) or set(data) != {"observed", "inputs", "seconds"}:
        raise ValueError("Unexpected timing schema")
    if (type(data["observed"]) is not int or not 0 <= now - data["observed"] <= MAX_AGE
            or data["inputs"] != _inputs(tier, files)):
        return {}
    samples = data["seconds"]
    if not isinstance(samples, dict) or len(samples) > 100_000:
        raise ValueError("Invalid sample count")
    for key, value in samples.items():
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("Invalid timing key")
        _duration(tier, value)
    return {case: samples[key] for case in ids if (key := _key(tier, files, case)) in samples}


def read(path, tier, files, ids, now):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return {}
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) <= MAX_BYTES:
            return decode(json.loads(raw, object_pairs_hook=_unique), tier, files, ids, now)
    except INVALID:
        pass
    return {}


def publish(path, receipt, state, env):
    """Called only with the live supervisor's receipt after independent reconciliation."""
    tier = receipt["suite"]
    v = receipt.get("verification", {})
    if (tier not in TIERS or env.get("GITHUB_REPOSITORY") != "razmazlih/agents-system"
            or env.get("GITHUB_EVENT_NAME") != "push" or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_SHA") != state.head or receipt["commit_sha"] != state.head
            or receipt["status"] != "VERIFIED" or receipt["executed"] is not True
            or receipt["dirty_before"] is not False or receipt["dirty_after"] is not False
            or receipt["exit_code"] != 0 or v.get("stage") != "branch_tip" or v.get("reused") != 0
            or v.get("tree") != state.tree or v.get("invalid") or v.get("first_nonpass") is not None):
        return False
    cases = v["cases"]
    if (not cases or len(cases) != v["required"] or digest(sorted(cases)) != v["inventory"]
            or any(row[0] != "passed" for row in cases.values())):
        return False
    now = int(time.time())
    previous = read(path, tier, state.files, cases, now)
    data = encode(tier, state.files, {case: row[1] for case, row in cases.items()}, previous, now)
    raw = json.dumps(data, separators=(",", ":")).encode()
    if not data["seconds"] or len(raw) > MAX_BYTES or path.is_symlink():
        return False
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write(raw)
            stream.flush()
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
    return True


def refresh(receipt):
    """A storage or snapshot failure must never change the validation exit code."""
    from scripts.regression.verification import STORAGE_ERRORS, snapshot
    try:
        path = Path(os.environ["RUNNER_TEMP"]) / f"relay-timings-{receipt['suite']}.json"
        if publish(path, receipt, snapshot("HEAD"), os.environ):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
                print("timings_ready=true", file=output)
            print("Updated hosted duration estimates")
    except INVALID + STORAGE_ERRORS:
        print("Hosted timing update unavailable")
