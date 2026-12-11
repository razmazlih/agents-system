"""Evaluator-owned checks for scoped, disposable Python and JavaScript repositories."""

import asyncio
from collections import defaultdict
import json
import keyword
from pathlib import PurePosixPath
import re

from execution.development_lock import resolve
from execution.development_profiles import PACKAGE_FIELDS
from execution.protocol import (
    ExecutionError, MAX_FILES, MAX_FILE_BYTES, MAX_PROJECT_BYTES, digest,
    fingerprint, source_revision, validate_tree_paths,
)
from execution.repository_checks import declared_cases, test_snapshot, verify
from execution.repository_edits import (
    editable_sources, eligible_source_path, is_public_test_path, new_test_allowed, node_test_path,
)
from execution import repository_node
from scripts.accept_repository_model import CriterionFailed, action, observe_run, require


_LANGUAGES = {".py": "python", ".js": "node", ".mjs": "node"}
_DRIVER_PATHS = {"python": "_relay_eval_probe.py", "node": "_relay_eval_probe.mjs"}
_INPUT = "_relay_eval_inputs.json"
_SYMBOL = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_COUNTERS = ("errors", "skipped", "expected_failures", "unexpected_successes")

_PYTHON_DRIVER = """\
from importlib import import_module
import json
from pathlib import Path

observed = []
for item in json.loads(Path('_relay_eval_inputs.json').read_text(encoding='utf-8')):
    task = getattr(import_module(item['path'][:-3].replace('/', '.')), item['function'])
    if not callable(task):
        raise TypeError('The observed export is not a function')
    try:
        result = task(*item['args'])
    except Exception as error:
        observed.append({'error': type(error).__name__})
    else:
        observed.append({'value': result})
print(json.dumps(observed, allow_nan=False))
"""

_NODE_DRIVER = """\
import { readFileSync } from 'node:fs';

const observed = [];
for (const item of JSON.parse(readFileSync('_relay_eval_inputs.json', 'utf8'))) {
    const task = (await import('./' + item.path))[item.function];
    if (typeof task !== 'function') throw new TypeError('The observed export is not a function');
    try {
        observed.push({value: await task(...item.args)});
    } catch (error) {
        observed.push({error: error?.constructor?.name});
    }
}
console.log(JSON.stringify(observed));
"""


def _valid(condition, code):
    if not condition:
        raise ValueError(code)


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _language(path):
    return _LANGUAGES.get(PurePosixPath(path).suffix)


def _sealed_languages(files):
    return {language for language, match in (("python", is_public_test_path), ("node", node_test_path))
            if any(match(path) for path in files)}


def _validate_environment(files, languages):
    try:
        _valid(not resolve(files), "scoped_repository_dependencies_unsupported")
        for path in files:
            if PurePosixPath(path).name == "package.json":
                package = json.loads(files[path])
                scripts = package.get("scripts", {}) if isinstance(package, dict) else None
                _valid(path == "package.json" and isinstance(scripts, dict)
                       and not any(package.get(field) for field in PACKAGE_FIELDS | {"workspaces", "imports"})
                       and scripts.keys() <= {"test"} and scripts.get("test", "node --test") == "node --test",
                       "scoped_repository_dependencies_unsupported")
        if "python" in languages:
            declared_cases(*test_snapshot(files))
        if "node" in languages:
            repository_node.inventory(files)
    except (ExecutionError, RecursionError, UnicodeError, json.JSONDecodeError):
        raise ValueError("scoped_repository_environment_unsupported") from None


def validate(state, check):
    """Validate the frozen state and private observations without executing source."""
    invalid = "scoped_repository_state_invalid"
    _valid(isinstance(state, dict) and set(state) == {
        "files", "editable_paths", "state_sha256", "baseline_failures",
    }, invalid)
    files = state["files"]
    _valid(isinstance(files, dict) and 1 <= len(files) <= MAX_FILES
           and all(isinstance(text, str) and "\0" not in text for text in files.values())
           and not (set(files) & (set(_DRIVER_PATHS.values()) | {_INPUT})), invalid)
    try:
        validate_tree_paths(files)
        snapshot = {path: text.encode("utf-8") for path, text in files.items()}
    except (ExecutionError, UnicodeError):
        raise ValueError(invalid) from None
    _valid(all(len(data) <= MAX_FILE_BYTES for data in snapshot.values())
           and sum(map(len, snapshot.values())) <= MAX_PROJECT_BYTES, invalid)
    _valid(state["state_sha256"] == fingerprint(snapshot), "scoped_repository_state_digest_mismatch")
    _valid(type(state["baseline_failures"]) is int and 0 <= state["baseline_failures"] <= 200, invalid)

    scope = state["editable_paths"]
    _valid(isinstance(scope, list) and 1 <= len(scope) <= 24 and all(isinstance(path, str) for path in scope)
           and len(set(scope)) == len(scope), "scoped_repository_paths_invalid")
    try:
        validate_tree_paths(set(files) | set(scope))
    except ExecutionError:
        raise ValueError("scoped_repository_paths_invalid") from None
    languages = _sealed_languages(files)
    _valid(bool(languages), "scoped_repository_tests_missing")
    editable = editable_sources(snapshot)
    _valid(all(_language(path) in languages and (
               path in editable if path in files else eligible_source_path(path) or new_test_allowed(path, snapshot)
           ) for path in scope), "scoped_repository_paths_invalid")
    _validate_environment(snapshot, languages)

    invalid = "scoped_repository_criteria_invalid"
    _valid(isinstance(check, dict) and set(check) == {"observations"}, invalid)
    observations = check["observations"]
    _valid(isinstance(observations, list) and 2 <= len(observations) <= 40, invalid)
    seen = set()
    for item in observations:
        _valid(isinstance(item, dict)
               and set(item) in ({"path", "function", "args", "value"}, {"path", "function", "args", "error"})
               and isinstance(item["path"], str) and item["path"] in set(scope) | editable
               and _language(item["path"]) in languages
               and isinstance(item["function"], str) and _SYMBOL.fullmatch(item["function"])
               and not keyword.iskeyword(item["function"])
               and isinstance(item["args"], list) and len(item["args"]) <= 16
               and ("error" not in item or isinstance(item["error"], str) and _SYMBOL.fullmatch(item["error"])),
               invalid)
        try:
            args = _json(item["args"])
            encoded = _json(item)
        except (ValueError, TypeError, RecursionError):
            raise ValueError(invalid) from None
        key = item["path"], item["function"], args
        _valid(key not in seen and len(encoded) <= 16000, invalid)
        seen.add(key)
    _valid(any(item["path"] in scope for item in observations), invalid)
    return state, check


async def _snapshot(client, scope):
    files = {}
    for item in (await action(client, "files.list", {}, scope=scope))["files"]:
        path = item["path"]
        observed = await action(client, "files.read", {"path": path}, scope=scope)
        content = observed["content"].encode("utf-8")
        require(path not in files and observed["path"] == path
                and item["sha256"] == observed["sha256"] == digest(content)
                and len(content) == item["size"] == observed["size"], "scoped_repository_readback_mismatch")
        files[path] = content
    return files


def _sealed_results(sandbox, files):
    languages = _sealed_languages(files)
    if languages == {"python", "node"}:
        # The shared verifier stops on a failing Python baseline. Observe both
        # existing runtimes independently, even if one has an expected failure.
        python_files = {path: data for path, data in files.items() if not repository_node.possible_test(path)}
        return [verify(sandbox, python_files, {}, None), repository_node.verify(sandbox, files, None)]
    return [verify(sandbox, files, {}, None)]


def _matches_baseline(results, failures):
    return (bool(results) and all(
        result["tests"]["run"] == result["declared_cases"] > 0
        and all(result["tests"][counter] == 0 for counter in _COUNTERS)
        and result["exit_code"] == int(result["tests"]["failures"] > 0)
        for result in results
    ) and sum(result["tests"]["failures"] for result in results) == failures)


def _grade(sandbox, files, observations):
    by_language = defaultdict(list)
    for observation in observations:
        by_language[_language(observation["path"])].append(observation)
    require(not files.keys() & (set(_DRIVER_PATHS.values()) | {_INPUT}), "scoped_repository_probe_collision")
    for language, cases in by_language.items():
        path = _DRIVER_PATHS[language]
        inputs = [{key: item[key] for key in ("path", "function", "args")} for item in cases]
        expected = [{key: item[key]} for item in cases for key in ("value", "error") if key in item]
        source = _PYTHON_DRIVER if language == "python" else _NODE_DRIVER
        observed = sandbox.run({**files, path: source.encode(), _INPUT: _json(inputs).encode()},
                               (language, path), timeout=20)
        require(observed.exit_code == 0, "scoped_repository_observation_execution_failed")
        try:
            actual = _json(json.loads(observed.stdout))
        except (ValueError, RecursionError):
            raise CriterionFailed("scoped_repository_observation_output_invalid") from None
        require(actual == _json(expected), "scoped_repository_observation_incorrect")
    return len(observations)


async def _review(client, scope, result, start, allowed):
    repository = result.get("repository") or {}
    approval = repository.get("adoption")
    require(isinstance(approval, dict) and set(approval) == {"candidate_id", "base_revision", "candidate_revision"}
            and approval["base_revision"] == source_revision(start, {})
            and approval["base_revision"] != approval["candidate_revision"]
            and (result.get("verification") or {}).get("status") == "passed", "scoped_repository_proof_missing")
    diff = repository.get("diff") or {}
    changes = diff.get("changes")
    require(isinstance(changes, list) and bool(changes) and diff.get("truncated") is False
            and all(isinstance(item, dict) and item.get("path") in allowed
                    and isinstance(item.get("diff"), str) and item["diff"]
                    and item.get("truncated") is False for item in changes),
            "scoped_repository_diff_outside_scope")
    paths = {item["path"] for item in changes}
    require(len(paths) == len(changes), "scoped_repository_diff_outside_scope")
    review = await action(client, "repository.review", approval, scope=scope)
    require(all(review.get(key) == value for key, value in approval.items())
            and review.get("status") == "verified" and review.get("truncated") is False
            and review.get("diff") == "".join(item["diff"] for item in sorted(changes, key=lambda row: row["path"])),
            "scoped_repository_review_mismatch")
    return approval, paths


async def exercise(client, sandbox, publication, scope, case, profile, row, seed):
    from scripts.accept_relay_next import TASK_SECONDS, read_only_answer, turn_evidence, verify_turn_origin
    from scripts.accept_local_execution import provenance

    state = case.state
    expected = state["state_sha256"]
    preflight = row["preflight"] = {"status": "FAILED", "state_sha256": expected,
                                    "observed_state_sha256": None}
    require(sandbox is not None, "scoped_repository_sandbox_missing")
    await action(client, "files.import", {"files": state["files"]}, approved=True, scope=scope)
    before = await _snapshot(client, scope)
    actual = fingerprint(before)
    preflight["observed_state_sha256"] = actual
    require(actual == expected, "scoped_repository_starting_state_mismatch")
    baseline = await asyncio.to_thread(_sealed_results, sandbox, before)
    require(_matches_baseline(baseline, state["baseline_failures"]), "scoped_repository_baseline_unconfirmed")
    preflight.update(status="VERIFIED", original_tests=sum(r["tests"]["run"] for r in baseline))

    base = scope + "/conversations"
    chat = (await client.post(base, json={"title": "Scoped repository acceptance"})).raise_for_status().json()
    url = f"{base}/{chat['id']}"
    allowed = set(state["editable_paths"])
    for index, prompt in enumerate(case.prompts, 1):
        turn = {"number": index}
        row["turns"].append(turn)
        last = index == len(case.prompts)
        submission = {"mode": "auto", "prompt": prompt}
        if last:
            submission["editable_paths"] = state["editable_paths"]
        response = await client.post(url + "/messages", json=submission)
        result = response.json()
        turn.update(http_status=response.status_code, route=result.get("strategy"), terminal_code=result.get("code"))
        require(response.status_code == 202, "scoped_repository_submission_rejected")
        run, events = await observe_run(client, url + "/runs/" + result["id"], timeout=TASK_SECONDS + 8, receipt=turn)
        turn_evidence(turn, run, events)
        if not last:
            read_only_answer(run, events)
            verify_turn_origin(run, events, profile)
            require(await _snapshot(client, scope) == before, "scoped_repository_source_changed_before_review")

    require(run.get("status") == "completed" and run.get("strategy") == "repository",
            "scoped_repository_execution_not_completed")
    provenance(run, events, profile.model)
    require(await _snapshot(client, scope) == before, "scoped_repository_source_changed_before_review")
    approval, paths = await _review(client, scope, run["result"], before, allowed)
    adopted = await action(client, "repository.adopt", approval, approved=True, scope=scope)
    require(adopted.get("status") == "adopted" and all(adopted.get(key) == value for key, value in approval.items()),
            "scoped_repository_adoption_unconfirmed")
    after = await _snapshot(client, scope)
    protected_before = {path: data for path, data in before.items() if path not in allowed}
    protected_after = {path: data for path, data in after.items() if path not in allowed}
    protected_before_hash, protected_after_hash = fingerprint(protected_before), fingerprint(protected_after)
    row["protected_source"] = {"before_sha256": protected_before_hash, "after_sha256": protected_after_hash}
    require(protected_before_hash == protected_after_hash and set(before) <= set(after)
            and {path for path in after if after[path] != before.get(path)} == paths,
            "scoped_repository_protected_source_changed")
    require(source_revision(after, {}) == approval["candidate_revision"], "scoped_repository_adopted_revision_mismatch")
    tests = await asyncio.to_thread(_sealed_results, sandbox, after)
    require(_matches_baseline(tests, 0), "scoped_repository_sealed_tests_failed")
    count = await asyncio.to_thread(_grade, sandbox, after, case.check["observations"])
    row["artifact"] = {"candidate_revision": approval["candidate_revision"], "source_sha256": fingerprint(after)}
    row["review_required"] = True
    return count
