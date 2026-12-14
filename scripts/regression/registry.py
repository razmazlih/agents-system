"""Conservative file graph. Resolve package initializers, relative imports and file literals."""

import ast
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
import re

from scripts.validation_evidence import ROOT

# Crossing any of these boundaries requires the complete offline suite.
CRITICAL = re.compile(
    r"^(?:\.github/|security/|execution/|infrastructure/|tools/|lab/|models/|agents/|"
    r"scripts/(?:ci_|regression/|accept_|test_|validation|check_|mac_|fresh_|paired_|"
    r"qualify_|commit_|push_|intelligence|relay_next|setup|postgres)|"
    r"automation/|integrations/|memory/|tests/(?:browser/|test_regression|test_offline|test_validation|test_commit))"
    r"|(?:^|[/_])(?:api|app|auth\w*|permissions?|schema\w*|migrat\w*|approval\w*|sandbox|"
    r"projection|isolat\w*|policy|ingress|broker|integrity|verification|safety|acceptance|evaluation|"
    r"engine|engineering|candidate|routing|budget|gateway|release|runtime|config|settings|"
    r"security|evidence|delivery|secret\w*|execution|storage|archive)(?:[./_]|$)"
)
PURE_IMPORTS = frozenset(("__future__", "unittest", "json", "fractions", "re", "typing", "collections",
                          "math", "dataclasses",
                          "enum", "functools", "itertools", "operator", "string", "unicodedata", "decimal"))


def module(path):
    return path[:-3].replace("/", ".").removesuffix(".__init__")


def imports(node, package):
    if isinstance(node, ast.Import):
        return [item.name for item in node.names]
    if node.level > len(package):
        raise ValueError("Import outside known package")
    prefix = package[:len(package) + 1 - node.level] if node.level else []
    parent = ".".join(prefix + ([node.module] if node.module else []))
    return [parent + "." + item.name for item in node.names]


@dataclass
class Graph:
    edges: dict
    contracts: dict
    uncertain: set
    pure: set
    dynamic_imports: set

    def closure(self, path, *, explicit_only=False):
        todo, seen = [path], set()
        while todo:
            item = todo.pop()
            if item not in seen:
                seen.add(item)
                # A package initializer is still an input for exact-tree reuse.
                # Only explicit dependencies can establish purity of the test body.
                for dep in self.edges.get(item, ()):
                    if not explicit_only or not dep.endswith("/__init__.py") or module(dep) in self.contracts.get(item, ()):
                        todo.append(dep)
        return seen


def index(files):
    modules = {module(path): path for path in files if path.endswith(".py")}
    names = defaultdict(set)
    for path in files:
        names[path.rsplit("/", 1)[-1]].add(path)
    edges, symbols = defaultdict(set), defaultdict(set)
    uncertain, impure, dynamic = set(), set(), set()
    for path in modules.values():
        package = path.split("/")[:-1]
        # Importing a submodule also executes the package initializers.
        for i in range(1, len(package) + 1):
            init = "/".join(package[:i]) + "/__init__.py"
            if init in files:
                edges[path].add(init)
        try:
            tree = ast.parse((ROOT / path).read_bytes(), filename=path)
        except (ValueError, SyntaxError):
            uncertain.add(path)
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                for symbol in imports(node, package):
                    target = symbol
                    while target and target not in modules:
                        target = target.rpartition(".")[0]
                    if target:
                        edges[path].add(modules[target])
                        symbols[path].update((target, symbol))
                        if symbol.endswith(".*"):
                            uncertain.add(path)
                    elif symbol.split(".")[0] not in PURE_IMPORTS:
                        impure.add(path)
            elif isinstance(node, (ast.List, ast.Tuple)):
                # Python -m executes a package's __main__, even when the argv
                # literal lives in a helper imported by the subprocess test.
                for flag, arg in pairwise(node.elts):
                    if (isinstance(flag, ast.Constant) and flag.value == "-m"
                            and isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                        target = modules.get(arg.value + ".__main__") or modules.get(arg.value)
                        if target:
                            edges[path].add(target)
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                if isinstance(node.right, ast.Constant) and isinstance(node.right.value, str):
                    edges[path].update(names.get(node.right.value, ()))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                if value.endswith((".md", ".rst")):
                    # Generated artifacts often contain a fictitious README. Only
                    # repository path expressions are documentary dependencies.
                    continue
                if value in names and "." in value:
                    edges[path].update(names[value])
                elif value in files:
                    edges[path].add(value)
                elif "." in value and value in modules:
                    edges[path].add(modules[value])
            elif isinstance(node, ast.Call):
                verb = getattr(node.func, "id", None) or getattr(node.func, "attr", "")
                if verb in {"import_module", "__import__", "load_module", "spec_from_file_location"}:
                    dynamic.add(path)
                    uncertain.add(path)
                if verb in {"exec", "eval"}:
                    uncertain.add(path)
                if verb in {"open", "Path", "join", "joinpath"}:
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            edges[path].update(names.get(arg.value.rsplit("/", 1)[-1], ()))
                if verb in {"open", "read_text", "read_bytes", "getenv", "globals", "getattr"}:
                    impure.add(path)
    return Graph(edges, symbols, uncertain, set(modules.values()) - impure - uncertain, dynamic)


def registry(graph, manifest):
    entries, common = {}, {}
    for test_id, lane in manifest.items():
        owner = test_id.rsplit(".", 2)[0]
        path = owner.replace(".", "/") + ".py"
        if path not in common:
            closure = graph.closure(path)
            common[path] = {
                "path": path, "dependencies": sorted(closure),
                "confidence": "partial" if closure & graph.uncertain else "static",
                "protected": bool(CRITICAL.search(path)) or any(CRITICAL.search(p) for p in graph.edges.get(path, ())),
                "isolated": closure <= graph.pure,
                "stateless": graph.closure(path, explicit_only=True) <= graph.pure,
            }
        entries[test_id] = {
            **common[path], "lane": lane, "behavior": test_id.split(".")[-1],
            "contracts": sorted(graph.contracts.get(path, set()) | {test_id.rpartition(".")[0]}),
        }
    return entries


def external_inventory(files):
    """External gates are reported separately and cannot enter the offline cache."""
    from scripts.validation_evidence import EVIDENCE_CLASS
    return {
        "gates": {tier: scope for tier, scope in EVIDENCE_CLASS.items() if tier not in {"unit", "integration"}},
        "browser_inputs": sorted(p for p in files if p.startswith("tests/browser/") and p.endswith((".js", ".cjs"))),
        "node": sorted(p for p in files if p.startswith("tests/") and p.endswith(".test.mjs")),
    }
