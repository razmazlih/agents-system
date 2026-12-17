"""Bounded, public examples from the current request. Never execute prompt text.

The caller supplies data only. The broker resolves symbols in the approved
source projection, runs a fixed reader inside OCI, and grades outside OCI.
"""
import ast
import json
import re

from pydantic import Field

from .framework_profile import BehaviorCase, encoded
from .protocol import ExecutionError, digest
from .repository_edits import visible_sources


class Example(BehaviorCase):
    symbol: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def commitment(examples):
    return digest(encoded(examples).encode())


def validate_examples(examples):
    try:
        if (not 1 <= len(examples) <= 8 or len(encoded(examples)) > 4096
                or any("__" in item["symbol"] for item in examples)
                or len({(item["symbol"], encoded(item["args"])) for item in examples}) != len(examples)):
            raise ValueError
    except (ValueError, RecursionError):
        raise ExecutionError("checks_unavailable", "Provide up to eight distinct, finite input examples") from None


def requested_examples(goal):
    """Accept only standalone positive equalities on literal positional data."""
    examples = []
    for line in goal.splitlines():
        line = line.strip()
        if not re.match(r"(?:assert\s+)?[A-Za-z]\w{0,63}\s*\(", line) or "==" not in line:
            continue
        try:
            if len(line) > 512:
                raise ValueError
            expression = re.sub(r"^assert\s+", "", line)
            tree = ast.parse(expression, mode="eval").body
            if (not isinstance(tree, ast.Compare) or len(tree.ops) != 1 or not isinstance(tree.ops[0], ast.Eq)
                    or not isinstance(tree.left, ast.Call) or not isinstance(tree.left.func, ast.Name)
                    or tree.left.keywords or len(list(ast.walk(tree))) > 64
                    or ast.get_source_segment(expression, tree) != expression):
                raise ValueError
            # Do not silently discard duplicate or unpacked keys in an expectation.
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict) and (any(not isinstance(k, ast.Constant) or type(k.value) is not str
                                                       for k in node.keys)
                                                  or len({k.value for k in node.keys}) != len(node.keys)):
                    raise ValueError
            case = Example(symbol=tree.left.func.id, args=[ast.literal_eval(a) for a in tree.left.args],
                           expected=ast.literal_eval(tree.comparators[0]))
            examples.append(case.model_dump())
        except (TypeError, ValueError, SyntaxError, RecursionError, OverflowError):
            raise ExecutionError("checks_unavailable", "Use a function call with literal arguments and an exact expected value") from None
    if examples:
        validate_examples(examples)
    return examples


def valid_evidence(data, examples, base, revision, ok):
    total = len(examples)
    if (type(data) is not dict or set(data) != {"base_revision", "candidate_revision", "commitment",
                                              "total", "parent_passed", "passed", "failed"}
            or data["base_revision"] != base or data["candidate_revision"] != revision
            or data["commitment"] != commitment(examples) or type(data["total"]) is not int or data["total"] != total):
        return False
    parent, passed, failed = data["parent_passed"], data["passed"], data["failed"]
    if parent is not None and (type(parent) is not int or not 0 <= parent <= total):
        return False
    if passed is None:
        return failed is None and not ok
    return (type(passed) is int and type(failed) is list and len(failed) <= total
            and all(type(i) is int and 1 <= i <= total for i in failed)
            and failed == sorted(set(failed)) and passed == total - len(failed) and ok == (passed == total))


# The probe is not placed in the workspace or available as a model command.
# Stage no tests, expected values or user scripts with the checked sources.
_DRIVER = b"""import importlib, json, pathlib
def json_value(value):
    if type(value) is list:
        return all(json_value(v) for v in value)
    if type(value) is dict:
        return all(type(k) is str and json_value(v) for k, v in value.items())
    return value is None or type(value) in (int, float, bool, str)

calls = json.loads(pathlib.Path("relay_cases.json").read_text())
values = []
for name, symbol, args in calls:
    module = importlib.import_module(name)
    path = pathlib.Path(name.replace(".", "/") + ".py").resolve()
    fn = vars(module)[symbol]
    if pathlib.Path(module.__file__).resolve() != path or pathlib.Path(fn.__code__.co_filename).resolve() != path:
        raise RuntimeError
    result = fn(*args)
    if not json_value(result):
        raise ValueError
    # A later call may mutate the same object. Capture this return now.
    values.append(json.dumps(result, allow_nan=False))
print("[" + ",".join(values) + "]")
"""


def _measure(sandbox, files, calls, examples, wheels, cancel):
    if not calls or any(path not in files for path, _, _ in calls):
        return None
    data = [[path[:-3].replace("/", "."), name, args] for path, name, args in calls]
    staged = {**files, "relay_probe.py": _DRIVER, "relay_cases.json": encoded(data).encode()}
    run = sandbox.run(staged, ("python", "relay_probe.py"), timeout=10, artifacts=(), wheels=wheels or None, cancel=cancel)
    if run.exit_code != 0 or len(run.stdout) > 16384:
        return None
    try:
        rows = json.loads(run.stdout)
        if type(rows) is not list or len(rows) != len(examples):
            return None
        return [i for i, (actual, case) in enumerate(zip(rows, examples), 1)
                if encoded(actual) != encoded(case["expected"])]
    except (ValueError, RecursionError):
        return None


def compare(sandbox, original, candidate, allowed, examples, base, revision, wheels, cancel):
    def sources(snapshot):
        if "relay_probe.py" in snapshot or "relay_cases.json" in snapshot:
            raise ExecutionError("checks_unavailable", "The example driver would mask a project file")
        return {p: b for p, b in visible_sources(snapshot).items() if p.endswith(".py")}

    after = sources(candidate)
    locations = {}
    for path in after.keys() & allowed:
        for node in ast.parse(after[path]).body:
            if isinstance(node, ast.FunctionDef):
                locations.setdefault(node.name, []).append(path)
    calls = []
    for item in examples:
        name = item["symbol"]
        matches = locations.get(name, [])
        if len(matches) != 1:
            raise ExecutionError("checks_unavailable", "Example requires a unique public function in the selected source")
        calls.append((matches[0], name, item["args"]))
    before = _measure(sandbox, sources(original), calls, examples, wheels, cancel)
    failed = _measure(sandbox, after, calls, examples, wheels, cancel)
    total = len(examples)
    return {"base_revision": base, "candidate_revision": revision, "commitment": commitment(examples),
            "total": total, "parent_passed": None if before is None else total - len(before),
            "passed": None if failed is None else total - len(failed), "failed": failed}
