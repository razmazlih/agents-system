"""Recheck one fixed local study winner on disjoint prompts without proposing or installing anything."""

import asyncio
from hashlib import sha256
import re
from tempfile import NamedTemporaryFile

from .evaluation import evaluate_models, load_dataset, policy_binding
from .local_inventory import installed_identities, validate_inventory_target
from .model_policy import CHECKLIST, check_study_prompts, input_class, prompt_key, validate_policy
from .model_study import _assess_candidate
from .pipeline import _dataset, _failure, _report
from .state import encoded, report_directory


def _stored_dataset(ledger, digest):
    row = ledger.db.execute("SELECT source,version FROM datasets WHERE digest=?", (digest,)).fetchone()
    if not row or sha256(row["source"]).hexdigest() != digest:
        raise ValueError("Stored dataset integrity check failed")
    return row


def _original_dataset(ledger, digest):
    row = _stored_dataset(ledger, digest)
    # Use the same bounded, duplicate-rejecting fixture loader for frozen evidence.
    with NamedTemporaryFile() as frozen:
        frozen.write(row["source"])
        frozen.flush()
        original = load_dataset(frozen.name)
    if original.version != row["version"]:
        raise ValueError("Original study dataset version changed")
    return original


def _source(ledger, run, kind, model, alternate, protocol, names):
    row = ledger.inspect(run)
    inputs = row["inputs"]
    if (row["kind"] != "model-policy-study" or row["status"] != "completed"
            or inputs["model"] != model or inputs["alternative_model"] != alternate
            or inputs["model_protocol"] != protocol):
        raise ValueError("Select the original completed study, models and protocol")
    report = dict(row["result"])
    digest = report.pop("report_sha256")
    raw = (encoded(report) + "\n").encode()
    path = ledger.home / "reports" / run / "report.json"
    if (sha256(raw).hexdigest() != digest or path.is_symlink() or not path.is_file()
            or path.stat().st_size != len(raw) or path.read_bytes() != raw
            or report["run_id"] != run or report["dataset_sha256"] != row["dataset"]):
        raise ValueError("Original study report integrity check failed")
    pins = report["model_identities"]
    if (report["evidence"] != "local_model" or report["verdict"] != "qualified_for_review"
            or report["reason"] is not None or report["model_protocol"] != protocol or set(pins) != names
            or any(not re.fullmatch(r"sha256:[a-f0-9]{64}", pin) for pin in pins.values())):
        raise ValueError("A qualified local study with the same pinned models is required")
    reproduction, = [step["evidence"] for step in row["checkpoints"] if step["step"] == "reproduce"]
    issues = report["reproduced_checks"]
    if (reproduction["completed"] is not True or reproduction["evidence"] != ["local_model"] * 2
            or reproduction["checks_failed_twice"] != issues or not issues or not issues.keys() <= CHECKLIST.keys()
            or any(type(count) is not int or count < 1 for count in issues.values())):
        raise ValueError("Missing repeated local study evidence")
    matches = [entry for entry in report["candidates"] if entry["kind"] == kind]
    if len(matches) != 1:
        raise ValueError("Select a unique candidate from the source study")
    candidate = matches[0]
    comparison = candidate["comparison"]
    if (candidate["verdict"] != "qualified_for_review" or not comparison
            or comparison["evidence"] != "local_model" or comparison["comparable"] is not True
            or comparison["measured"] is not True or comparison["improved"] is not True
            or comparison["regressions"] != [] or not comparison["gains"]):
        raise ValueError("The selected policy did not qualify on measured local arms")

    policy = validate_policy(candidate["policy"], names)
    bindings = reproduction.get("policy_bindings")
    config = {"model": model, "prompt": "compact", "agent_profile": "general"}
    if (not bindings or bindings != report.get("policy_bindings")
            or bindings.get("incumbent") != policy_binding(config, {"checklist": [], "routes": {}})
            or bindings.get(kind) != policy_binding(config, policy)):
        raise ValueError("Study policy binding missing or changed")
    if kind == "prompt":
        if policy["routes"] or policy["checklist"] != sorted(issues, key=lambda key: (-issues[key], key)):
            raise ValueError("Prompt policy does not match the reproduced failures")
    elif (policy["checklist"] or alternate == model or set(policy["routes"].values()) != {alternate}
          or pins[model] == pins[alternate]):
        raise ValueError("Routing policy must select the approved distinct alternate")
    original = _original_dataset(ledger, row["dataset"])
    prompts = {case.id: case.request["prompt"] for case in original.cases
               if case.split == "heldout" and "prompt" in case.request}
    old, new = (arm["confirmed_models"] for arm in candidate["arms"])
    selected = {key: policy["routes"].get(input_class(prompt), model) for key, prompt in prompts.items()}
    if (old != dict.fromkeys(prompts, model) or new != selected or not set(comparison["gains"]) <= prompts.keys()
            or kind == "model-routing" and not any(new[key] == alternate for key in comparison["gains"])):
        raise ValueError("Original confirmed model routes do not support this policy")
    return original, digest, pins, policy, [bindings["incumbent"], bindings[kind]]


def _check_disjoint(original, future):
    seen = check_study_prompts(original)
    seen.update(prompt_key(case) for case in future.cases if case.split == "visible" and "prompt" in case.request)
    keys = [prompt_key(case) for case in future.cases if case.split == "heldout" and "prompt" in case.request]
    if not keys or not all(keys) or len(set(keys)) != len(keys) or seen.intersection(keys):
        raise ValueError("Provide distinct heldout prompts disjoint from all study and visible prompts")


def _paired_outcomes(reports):
    """Expose binary transitions separately from stricter criterion-level losses."""
    incumbent, candidate = reports
    by_id = {row["id"]: row for row in candidate["cases"]}
    rows = []
    for old in incumbent["cases"]:
        new = by_id[old["id"]]
        flags = old["hallucinations"], new["hallucinations"]
        rows.append({
            "id": old["id"], "before": old["correct"], "after": new["correct"],
            "lost_checks": sorted(key for key in CHECKLIST if old["checks"].get(key) is True
                                  and new["checks"].get(key) is not True),
            "flag_delta": None if None in flags else flags[1] - flags[0],
        })
    return rows


async def run_model_retest(ledger, *, source_run, kind, model, alternate, url, max_tokens, timeout,
                           dataset_path, native_ollama=False, transport=None):
    if (type(source_run) is not str or not re.fullmatch(r"[a-f0-9]{32}", source_run)
            or kind not in ("prompt", "model-routing") or type(native_ollama) is not bool or not dataset_path
            or type(model) is not str or (alternate is not None and type(alternate) is not str)):
        raise ValueError("Invalid model retest selection")
    if type(max_tokens) is not int or not 512 <= max_tokens <= 64000 or type(timeout) is not int or not 1 <= timeout <= 180:
        raise ValueError("Use 512–64000 total tokens and a 1–180 second retest deadline")
    names = {model} if alternate is None else {model, alternate}
    validate_inventory_target(url, names)
    protocol = "ollama" if native_ollama else "chat_completions"
    dataset = _dataset(ledger, dataset_path)
    inputs = {"source_run": source_run, "kind": kind, "model": model, "alternative_model": alternate,
              "model_protocol": protocol, "total_tokens": max_tokens, "wall_seconds": timeout, "max_cost_usd": 0}
    run = ledger.begin("model-policy-retest", dataset=dataset.digest, inputs=inputs)
    with report_directory(ledger.home, run) as directory:
        try:
            try:
                original, digest, pins, policy, bindings = _source(ledger, source_run, kind, model, alternate, protocol, names)
            except (KeyError, TypeError, AttributeError, IndexError):
                raise ValueError("Invalid original study evidence") from None
            # register_dataset preserves existing evidence for a digest. Check it before dispatch.
            if _stored_dataset(ledger, dataset.digest)["version"] != dataset.version:
                raise ValueError("Retest dataset version changed")
            _check_disjoint(original, dataset)
            source = {"source_run": source_run, "source_report_sha256": digest,
                      "source_dataset_sha256": original.digest, "kind": kind, "policy": policy,
                      "policy_bindings": {"incumbent": bindings[0], kind: bindings[1]}}
            ledger.checkpoint(run, "source", source)
            report = dict(source, run_id=run, dataset_sha256=dataset.digest, model_protocol=protocol,
                          model_identities={}, verdict="blocked", evidence="inventory_only",
                          comparison=None, arms=[], metrics=[], paired_outcomes=None)
            config = {"model": model, "prompt": "compact", "agent_profile": "general"}
            live = transport is None
            try:
                async with asyncio.timeout(timeout):
                    if live and await asyncio.to_thread(installed_identities, url, names) != pins:
                        report["reason"] = "model_identity_changed"
                    else:
                        report["evidence"] = "no_completed_arm" if live else "transport_fixture"
                        observed = await evaluate_models(
                            dataset, [config, config], allowed_models=names, url=url, max_tokens=max_tokens // 2,
                            timeout=timeout, max_output_tokens=160, split="heldout", transport=transport,
                            policies=[{"checklist": [], "routes": {}}, policy], native_ollama=native_ollama,
                            expected_pins=pins, expected_bindings=bindings,
                        )
                        if live:
                            # The last inventory read can fail or time out after both arms ran.
                            # Preserve measured usage only until the identity check succeeds.
                            fields = ("calls", "input_tokens", "output_tokens", "uncertain_calls",
                                      "cost_usd", "provider_usage", "median_ms", "errors")
                            report.update(evidence="unverified_local_model", metrics=[
                                {k: arm["metrics"][k] for k in fields} for arm in observed["reports"]])
                        if live and await asyncio.to_thread(installed_identities, url, names) != pins:
                            report["reason"] = "model_identity_changed"
                        else:
                            result = _assess_candidate(kind, policy, observed, pins if live else None)
                            report.update(result, evidence=observed["reports"][0]["evidence"])
                            if report["evidence"] == "local_model":
                                report["model_identities"] = pins
                                if result["comparison"]["measured"]:
                                    report["paired_outcomes"] = _paired_outcomes(observed["reports"])
            except TimeoutError:
                # A deadline inside evaluation leaves usage unknown. A deadline
                # during the final inventory read still has both usage records.
                report.update(reason="retest_deadline", metrics=report["metrics"] or None)
            report_digest = _report(directory, report)
            ledger.checkpoint(run, "verification", {"verdict": report["verdict"], "report_sha256": report_digest})
            ledger.finish(run, dict(report, report_sha256=report_digest))
            return report
        except (Exception, asyncio.CancelledError) as error:
            _failure(ledger, run, directory, error)
            raise
