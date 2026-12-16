"""Source policy for model-proposed incremental edits. Inspection never imports project code."""

import ast
from dataclasses import dataclass
from graphlib import TopologicalSorter
import keyword
import math
from pathlib import PurePosixPath
import re
import sys

from .protocol import (
    ExecutionError, MAX_CHANGE_BYTES, MAX_FILES, MAX_PROJECT_BYTES, digest, source_path, validate_tree_paths,
)


MAX_EDITS = 24
MAX_MODULE_BYTES = 32_000
MAX_NODES = 1_600
READABLE_SUFFIXES = (".py", ".js", ".mjs", ".ts", ".jsx", ".tsx", ".html", ".css")
AMBIGUOUS_EDIT = re.compile(
    r"Ambiguous exact edit in (\S{1,180}) \(([a-f0-9]{64})\)\. "
    r"Found ([2-4]|5\+) matches at character offsets ([0-9]{1,6}(?:, [0-9]{1,6}){1,3})\."
)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
PROTECTED = {
    "acceptance", "agent", "agents", "alembic", "answer", "answers", "approval", "approvals", "auth",
    "benchmark", "benchmarks", "check", "checks", "ci", "config", "configuration", "conftest", "contract",
    "contracts", "credential", "credentials", "dataset", "datasets", "deploy", "deployment",
    "eval", "evaluation", "evaluations", "fixture", "fixtures", "grade", "grader", "grading", "guard",
    "harness", "heldout", "hidden", "infra", "infrastructure", "instruction", "instructions",
    "key", "keys", "lab", "migration", "migrations", "oracle", "oracles", "permission",
    "permissions", "policies", "policy", "private", "prompt", "prompts", "protected",
    "release", "rubric", "runner", "sandbox", "scoring", "scripts", "secret", "secrets",
    "security", "settings", "setup", "solution", "solutions", "spec", "specs", "test", "tests", "token",
    "tokens", "validation", "verifier", "verify", "vendor", "workflow", "workflows",
    "sitecustomize", "usercustomize", "pytest", "setuptools", "tox", "noxfile",
}
BUILTINS = frozenset("""
    abs all any bool dict enumerate float int len list max min range reversed round set
    sorted str sum tuple zip
""".split())
METHODS = frozenset("""
    capitalize casefold count endswith find get index isalnum isalpha isdigit islower
    isspace isupper items join keys lower lstrip partition removeprefix removesuffix
    replace rfind rpartition rsplit rstrip split splitlines startswith strip swapcase
    title upper values
""".split())
MUTATING_METHODS = frozenset("""
    add append clear difference_update discard extend insert intersection_update pop popitem
    remove reverse setdefault sort symmetric_difference_update update
""".split())
ANNOTATIONS = {"bool", "dict", "float", "int", "list", "set", "str", "tuple"}
NODES = (
    ast.Return, ast.Assign, ast.AugAssign, ast.If, ast.For, ast.Break, ast.Continue, ast.Pass, ast.Raise,
    ast.Expr, ast.Name, ast.Constant, ast.JoinedStr, ast.FormattedValue, ast.Call, ast.keyword,
    ast.Attribute, ast.Load, ast.Store,
    ast.IfExp, ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.Compare, ast.Subscript, ast.Slice,
    ast.Tuple, ast.List, ast.Set, ast.Dict, ast.ListComp, ast.DictComp, ast.SetComp,
    ast.GeneratorExp, ast.comprehension, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv,
    ast.Mod, ast.UAdd, ast.USub, ast.Not, ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt,
    ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)
LITERAL_INTEGER_FORMAT = re.compile(r"(?:0?(?:[1-9]|1[0-2]))?d\Z")


def _integer_format(spec):
    return (isinstance(spec, ast.JoinedStr) and len(spec.values) == 1
            and isinstance(spec.values[0], ast.Constant) and isinstance(spec.values[0].value, str)
            and LITERAL_INTEGER_FORMAT.fullmatch(spec.values[0].value))


SOURCE_PROFILE_DIAGNOSTICS = {
    "python_syntax": "The edited Python source is not syntactically valid.",
    "python_import": "A proposed Python import is outside the approved local dependency profile.",
    "python_call": "A proposed Python function call is outside the approved builtins and local helpers.",
    "python_range": "Use direct iteration, zip or enumerate instead of a variable range bound.",
    "python_mutation": "Container writes and mutating methods are forbidden, including on a new local collection.",
    "python_format": "Use a literal integer f-string format with a bounded width, without conversions.",
    "no_change": "At least one edited file has the same bytes as the base after applying the ordered changes.",
}
SOURCE_PROFILE_ERROR = "Edits must produce valid, bounded application source"


class _SourceProfileViolation(ValueError):
    """Carries a fixed diagnostic code without exposing candidate source."""


def _reject(diagnostic=None):
    raise _SourceProfileViolation(diagnostic)


def _name(value):
    return isinstance(value, str) and IDENT.fullmatch(value) and not keyword.iskeyword(value) and "__" not in value


def _path_parts(path, suffixes=(".py",)):
    source_path(path)
    p = PurePosixPath(path)
    return (*p.parts[:-1], p.stem) if p.suffix in suffixes else ()


def _public_components(parts):
    for part in parts:
        if not _name(part) or part.startswith("_") or part.lower() in sys.stdlib_module_names:
            return False
        words = re.sub(r"([a-z])([A-Z])", r"\1_\2", part).lower().split("_")
        if PROTECTED.intersection(words):
            return False
    return bool(parts)


def eligible_source_path(path):
    """Structural path check. Trusted caller scope and validated source are also required."""
    try:
        parts = _path_parts(path, (".py", ".js", ".mjs", ".ts"))
    except ExecutionError:
        return False
    return _public_components(parts) and not parts[-1].casefold().startswith("test")


def readable_sources(files):
    """Read-only evidence in the operator's imported or selected project snapshot."""
    visible = {}
    for path, content in sorted(files.items()):
        try:
            parts = _path_parts(path, READABLE_SUFFIXES)
            if (not _public_components(parts) or parts[-1].casefold().startswith("test")
                    or len(content) > MAX_MODULE_BYTES or b"\0" in content):
                continue
            content.decode("utf-8")
        except (ExecutionError, UnicodeError):
            continue
        visible[path] = content
    return visible


def is_public_test_path(path):
    """Name check for conventional operator-supplied tests kept outside the editable surface."""
    try:
        parts = list(_path_parts(path))
    except ExecutionError:
        return False
    if not parts or not parts[-1].startswith("test_"):
        return False
    if len(parts) > 1 and parts[0] not in {"test", "tests"}:
        return False
    if len(parts) > 1:
        parts = parts[1:]
    parts[-1] = parts[-1][5:]
    return _public_components(parts)


NODE_SUFFIXES = (".js", ".mjs", ".ts")


def node_test_path(path):
    """The operator's sealed, conventionally named ES module tests."""
    name = PurePosixPath(path)
    if name.suffix not in {".js", ".mjs"} or not name.stem.endswith(".test"):
        return False
    parent = list(name.parts[:-1])
    if parent[:1] in (["test"], ["tests"]):
        parent.pop(0)
    return _public_components([*parent, name.stem[:-5]])


def node_source_paths(files):
    if not any(node_test_path(name) for name in files):
        return set()
    result = set()
    for path, data in files.items():
        if path.endswith(NODE_SUFFIXES) and eligible_source_path(path) and len(data) <= MAX_MODULE_BYTES:
            try:
                text = data.decode("utf-8")
            except UnicodeError:
                continue
            if "\x00" not in text:
                result.add(path)
    return result


def new_test_allowed(path, original):
    if path in original:
        return False
    if node_test_path(path):
        return any(node_test_path(name) for name in original)
    if is_public_test_path(path):
        return any(is_public_test_path(name) for name in original)
    return False


def validate_added_python_test(data, candidate, *, enrolled=None):
    """Supplemental source may only call public functions with data and assert literal outputs."""
    _static_assertions(data, candidate, enrolled=enrolled)


def _literal_arguments(args, *, frozen):
    # Only existing checks may supply positional data as one small literal tuple.
    if frozen and len(args) == 1 and isinstance(args[0], ast.Starred):
        values = args[0].value
        return isinstance(values, ast.Tuple) and len(values.elts) <= 8 and _literal(values)
    return all(_literal(item) for item in args)


def _static_assertions(data, candidate, *, enrolled=None, checked=None):
    """A frozen original may also call its one source through a qualified name."""
    checked_path, checked_functions = checked or (None, ())
    try:
        tree = ast.parse(data.decode("utf-8"))
        if len(list(ast.walk(tree))) > 512:
            _reject()
        imported = set()
        test_module = False
        qualified = None
        seen_class = False
        for node in tree.body:
            if isinstance(node, ast.Import) and not seen_class:
                if len(node.names) != 1 or node.names[0].asname:
                    _reject()
                name = node.names[0].name
                if name == "unittest" and not test_module:
                    test_module = True
                elif name + ".py" == checked_path and not qualified and name not in imported | {"self"}:
                    qualified = name
                else:
                    _reject()
            elif isinstance(node, ast.ImportFrom) and not seen_class:
                mod = (node.module or "").replace(".", "/") + ".py"
                if node.level:
                    _reject()
                if checked:
                    if mod != checked_path:
                        _reject()
                    funcs = checked_functions
                elif enrolled and mod == enrolled.path:
                    funcs = {enrolled.symbol}
                elif mod in visible_sources(candidate):
                    funcs = {fn.name for fn in ast.parse(candidate[mod]).body if isinstance(fn, ast.FunctionDef)}
                else:
                    _reject()
                for alias in node.names:
                    if alias.name not in funcs or alias.asname or alias.name in imported | {"unittest", "self", qualified}:
                        _reject()
                    imported.add(alias.name)
            elif isinstance(node, ast.ClassDef):
                if (not test_module or seen_class or not _name(node.name) or node.name in imported | {"unittest"}
                        or node.decorator_list or node.keywords or node.type_params or len(node.bases) != 1
                        or ast.unparse(node.bases[0]) != "unittest.TestCase"):
                    _reject()
                if checked and (node.name in {qualified, "load_tests"} or "load_tests" in imported
                                or len({getattr(fn, "name", None) for fn in node.body}) != len(node.body)):
                    _reject()
                seen_class = True
                for fn in node.body:
                    if (not isinstance(fn, ast.FunctionDef) or not _name(fn.name) or not fn.name.startswith("test_")
                            or fn.decorator_list or fn.type_params or fn.returns or ast.unparse(fn.args) != "self"):
                        _reject()
                    for statement in fn.body:
                        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
                            _reject()
                        assertion = statement.value
                        if (not isinstance(assertion.func, ast.Attribute) or ast.unparse(assertion.func) != "self.assertEqual"
                                or assertion.keywords or len(assertion.args) != 2):
                            _reject()
                        actual, expected = assertion.args
                        if (not isinstance(actual, ast.Call) or actual.keywords or not _literal(expected)
                                or not _literal_arguments(actual.args, frozen=checked is not None)):
                            _reject()
                        target = actual.func
                        if isinstance(target, ast.Name) and target.id in imported:
                            continue
                        if not (qualified and isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                                and target.value.id == qualified and target.attr in checked_functions):
                            _reject()
            else:
                _reject()
        if not seen_class:
            _reject()
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        raise ExecutionError("policy_denied", "New regression tests require static assertions on reviewed functions", category="test_profile") from None


def _constant(node):
    if not isinstance(node, ast.Constant):
        return False
    value = node.value
    return (value is None or isinstance(value, bool)
            or isinstance(value, str) and len(value) <= 4096
            or isinstance(value, int) and value.bit_length() <= 32
            or isinstance(value, float) and math.isfinite(value) and abs(value) <= 1e12)


def _literal(node):
    if _constant(node):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_literal(value) for value in node.elts)
    if isinstance(node, ast.Dict):
        return all(_literal(value) for value in [*node.keys, *node.values])
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _constant(node.operand) and isinstance(node.operand.value, (int, float))
    return False


def _annotation(node):
    if node is None or isinstance(node, ast.Constant) and node.value is None:
        return True
    if isinstance(node, ast.Name):
        return node.id in ANNOTATIONS
    if isinstance(node, ast.Tuple):
        return all(_annotation(item) for item in node.elts)
    if isinstance(node, ast.Subscript):
        return isinstance(node.value, ast.Name) and node.value.id in ANNOTATIONS and _annotation(node.slice)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _annotation(node.left) and _annotation(node.right)
    return False


@dataclass
class Module:
    functions: dict[str, set[str]]
    imports: dict[str, tuple[str, str]]
    constants: set[str]
    repair_only: bool = False
    unused_import: str | None = None
    conversion: bool = False


def _index_loop(node, nodes):
    """Recognize an existing sequence traversal, never a general dynamic range."""
    if node.keywords or not 1 <= len(node.args) <= 2:
        return False
    if len(node.args) == 2:
        start = node.args[0]
        if not _constant(start) or type(start.value) is not int or not 0 <= start.value <= 4096:
            return False
    stop = node.args[-1]
    return (isinstance(stop, ast.Call) and isinstance(stop.func, ast.Name) and stop.func.id == "len"
            and not stop.keywords and len(stop.args) == 1 and isinstance(stop.args[0], ast.Name)
            and any(isinstance(parent, (ast.For, ast.comprehension)) and parent.iter is node for parent in nodes))


def _parameter_conversion(node, params):
    """Recognize a conversion over an input parameter, only for inert source inspection."""
    if node.keywords or len(node.args) != 2:
        return False
    cast, values = node.args
    if not isinstance(cast, ast.Name) or cast.id not in {"int", "float", "str"}:
        return False
    if isinstance(values, ast.Call):
        if (not isinstance(values.func, ast.Attribute) or values.func.attr not in {"split", "rsplit", "splitlines"}
                or values.keywords or not all(_constant(arg) for arg in values.args)):
            return False
        values = values.func.value
    return isinstance(values, ast.Name) and any(arg.arg == values.id for arg in params)


def _inspect_function(fn, module, instance_fields=frozenset(), *, utf8_methods=False, allow_conversion=False):
    args = fn.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if (fn.decorator_list or getattr(fn, "type_params", ()) or args.vararg or args.kwarg
            or not _annotation(fn.returns) or not all(_annotation(arg.annotation) for arg in params)
            or not all(_literal(default) for default in [*args.defaults, *args.kw_defaults] if default is not None)):
        _reject()
    nodes = [node for statement in fn.body for node in ast.walk(statement)]
    locals_ = {arg.arg for arg in params} | {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    globals_ = BUILTINS | module.functions.keys() | module.imports.keys() | module.constants
    if locals_ & (globals_ | {"ValueError"}) or not all(_name(name) for name in locals_):
        _reject()
    direct = {node.func for node in nodes if isinstance(node, ast.Call)}
    allowed_raises = set()
    for node in nodes:
        if isinstance(node, ast.Raise):
            cause = node.exc
            if (node.cause is not None or not isinstance(cause, ast.Call)
                    or not isinstance(cause.func, ast.Name) or cause.func.id != "ValueError"
                    or len(cause.args) != 1 or cause.keywords
                    or not isinstance(cause.args[0], ast.Constant) or not isinstance(cause.args[0].value, str)):
                _reject()
            allowed_raises.add(cause)
    calls = set()
    allowed_methods = METHODS | {"encode", "decode"} if utf8_methods else METHODS
    for node in nodes:
        if not isinstance(node, NODES):
            _reject()
        if isinstance(node, ast.Constant) and not _constant(node):
            _reject()
        if isinstance(node, ast.FormattedValue) and (
            node.conversion != -1 or node.format_spec is not None and not _integer_format(node.format_spec)
        ):
            _reject("python_format")
        if isinstance(node, ast.Name) and node not in direct and node.id not in locals_ | module.constants:
            _reject()
        if isinstance(node, ast.Attribute):
            field_read = (node not in direct and isinstance(node.ctx, ast.Load)
                          and isinstance(node.value, ast.Name) and node.value.id == "self" and node.attr in instance_fields)
            if not field_read and (node not in direct or node.attr not in allowed_methods):
                _reject()
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            _reject("python_mutation")
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            _reject()
        if ((isinstance(node, ast.comprehension) and node.is_async)
                or (isinstance(node, ast.keyword) and node.arg is None)):
            _reject()
        if isinstance(node, ast.Call):
            if node in allowed_raises:
                continue
            if isinstance(node.func, ast.Name):
                target = node.func.id
                if (allow_conversion and target == "map" and target not in locals_ | globals_
                        and _parameter_conversion(node, params)):
                    # This one callback may appear as a value in the old text.
                    # Ordinary source, framework and class validation never opt in.
                    direct.add(node.args[0])
                    module.conversion = True
                    continue
                if target not in BUILTINS | module.functions.keys() | module.imports.keys():
                    _reject("python_call")
                if target == "range" and (not 1 <= len(node.args) <= 3 or node.keywords or not all(
                    _constant(arg) and type(arg.value) is int and abs(arg.value) <= 4096 for arg in node.args
                )):
                    if not _index_loop(node, nodes):
                        _reject("python_range")
                    module.repair_only = True
                calls.add(target)
            elif isinstance(node.func, ast.Attribute) and node.func.attr in MUTATING_METHODS:
                _reject("python_mutation")
            elif not isinstance(node.func, ast.Attribute) or node.func.attr not in allowed_methods:
                _reject()
            elif node.func.attr in {"encode", "decode"}:
                if (len(node.args) != 1 or not isinstance(node.args[0], ast.Constant) or node.args[0].value != "utf-8"
                        or any(k.arg != "errors" or not isinstance(k.value, ast.Constant)
                               or k.value.value not in ("strict", "ignore", "replace") for k in node.keywords)):
                    _reject()
    return calls


def _inspect_class(definition, module):
    """Plain data classes have literal structure and may read only their own initialized fields."""
    if definition.bases or definition.keywords or definition.decorator_list or definition.type_params:
        _reject()
    methods = {}
    for method in definition.body:
        if isinstance(method, ast.Expr) and isinstance(method.value, ast.Constant) and isinstance(method.value.value, str):
            continue
        if (not isinstance(method, ast.FunctionDef) or method.name in methods
                or method.name != "__init__" and (not _name(method.name) or method.name in METHODS)
                or not method.args.args or method.args.args[0].arg != "self"):
            _reject()
        methods[method.name] = method
    constructor = methods.pop("__init__", None)
    if not constructor or not methods:
        _reject()
    params = {arg.arg for arg in constructor.args.args[1:]}
    if (constructor.decorator_list or constructor.type_params or constructor.args.vararg or constructor.args.kwarg
            or constructor.args.posonlyargs or constructor.args.kwonlyargs or not _annotation(constructor.returns)
            or not all(_name(arg.arg) and _annotation(arg.annotation) for arg in constructor.args.args)
            or not all(_literal(item) for item in constructor.args.defaults)):
        _reject()
    fields = set()
    for statement in constructor.body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            _reject()
        target = statement.targets[0]
        if (not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Name)
                or target.value.id != "self" or not _name(target.attr) or target.attr in fields | methods.keys()
                or not (_literal(statement.value) or isinstance(statement.value, ast.Name) and statement.value.id in params)):
            _reject()
        fields.add(target.attr)
    calls = set()
    for method in methods.values():
        calls.update(_inspect_function(method, module, fields))
    return calls


def _import_path(path, node):
    if node.level not in (0, 1) or not node.module:
        _reject()
    parts = node.module.split(".")
    if not all(_name(part) for part in parts) or parts[0] in sys.stdlib_module_names:
        _reject("python_import")
    base = PurePosixPath(path).parent if node.level else PurePosixPath()
    return str(base.joinpath(*parts).with_suffix(".py"))


def _inspect(path, data, *, allow_repair=False):
    if not isinstance(data, bytes) or len(data) > MAX_MODULE_BYTES:
        _reject()
    # Parse text as UTF-8 irrespective of encoding cookies. Compile without executing
    # to reject context-invalid syntax such as a continue outside a loop.
    text = data.decode("utf-8")
    if re.search(br"coding[:=]\s*[-\w.]+", b"\n".join(data.split(b"\n", 2)[:2])):
        _reject()
    tree = ast.parse(text)
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        _reject()
    compile(tree, "<candidate>", "exec", dont_inherit=True)
    module = Module({}, {}, set())
    functions = []
    classes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            names = [node.name]
            functions.append(node)
        elif isinstance(node, ast.ClassDef):
            names = [node.name]
            classes.append(node)
        elif isinstance(node, ast.Import):
            # Permit identification only, never execution, of one redundant
            # numerical standard-library import in a self-contained module.
            if (not allow_repair or module.unused_import or len(node.names) != 1
                    or node.names[0].asname or node.names[0].name not in {"math", "statistics"}):
                _reject("python_import")
            module.unused_import = node.names[0].name
            continue
        elif isinstance(node, ast.ImportFrom):
            destination = _import_path(path, node)
            names = [alias.asname or alias.name for alias in node.names]
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and _literal(node.value)):
            names = [node.targets[0].id]
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        else:
            _reject()
        if (not all(_name(name) for name in names) or len(set(names)) != len(names)
                or set(names) & (BUILTINS | module.functions.keys() | module.imports.keys() | module.constants | {"ValueError"})):
            _reject()
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            module.functions[node.name] = set()
        elif isinstance(node, ast.ImportFrom):
            for alias, name in zip(node.names, names):
                if not _name(alias.name):
                    _reject()
                module.imports[name] = (destination, alias.name)
        else:
            module.constants.update(names)
    for fn in functions:
        module.functions[fn.name] = _inspect_function(
            fn, module, allow_conversion=allow_repair and len(tree.body) == 1 and fn.name != "map")
    for definition in classes:
        module.functions[definition.name] = _inspect_class(definition, module)
    if module.conversion:
        if module.repair_only:
            _reject("python_range")
        module.repair_only = True
    if module.unused_import:
        name = module.unused_import
        if (module.repair_only or module.imports or classes or not functions or name in module.functions
                or re.search(r"#\s*type\s*:", text)
                or any((isinstance(node, ast.Name) and node.id == name)
                       or (isinstance(node, ast.arg) and node.arg == name) for node in ast.walk(tree))):
            _reject("python_import")
        module.repair_only = True
    if module.repair_only and not allow_repair:
        _reject("python_range")
    graph = {name: calls & module.functions.keys() for name, calls in module.functions.items()}
    tuple(TopologicalSorter(graph).static_order())
    return module


def _directly_checked(files, path, module):
    """Restrict fallback edits to a sole root source with directly related frozen checks."""
    if "/" in path:
        return False
    tests = {p: data for p, data in files.items() if p.endswith(".py") and p != path
             and not (p in {"test/__init__.py", "tests/__init__.py"} and not data.strip())}
    if (not tests or any(not is_public_test_path(p) or len(PurePosixPath(p).parts) > 2 for p in tests)
            or len({PurePosixPath(p).parent for p in tests}) != 1):
        return False
    # Accept only the bounded static assertion grammar. No test imports, content
    # or expected values enter the model context. Verification remains mandatory.
    try:
        for data in tests.values():
            if (len(data) > MAX_MODULE_BYTES
                    or re.search(br"coding[:=]\s*[-\w.]+", b"\n".join(data.split(b"\n", 2)[:2]))):
                return False
            _static_assertions(data, {}, checked=(path, module.functions))
    except ExecutionError:
        return False
    return True


def visible_sources(files: dict[str, bytes], *, diagnostics=None, repairable=None) -> dict[str, bytes]:
    """Return only executable sources. Optionally report non-executable repair targets separately."""
    if len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_PROJECT_BYTES:
        raise ExecutionError("limit", "Repository exceeds the project limits")
    # Package initialization precedes importing any nested module. Only byte-empty
    # or whitespace-only initializers can be elided from the sealed test snapshot.
    active_packages = {PurePosixPath(path).parent for path, data in files.items()
                       if PurePosixPath(path).name == "__init__.py" and data.strip()}
    modules = {}
    for path, data in files.items():
        try:
            if path.endswith(".py") and eligible_source_path(path) and not active_packages.intersection(PurePosixPath(path).parents):
                modules[path] = _inspect(path, data, allow_repair=repairable is not None)
        except _SourceProfileViolation as error:
            if diagnostics is not None and error.args[0] in SOURCE_PROFILE_DIAGNOSTICS:
                diagnostics[path] = error.args[0]
        except SyntaxError:
            if diagnostics is not None:
                diagnostics[path] = "python_syntax"
        except (ValueError, RecursionError, OverflowError, ExecutionError):
            continue
    # Resolve the import DAG starting with leaves. Missing, cyclic, or disallowed
    # dependencies stay outside the eligible edit and test set.
    approved = set()
    while True:
        ready = {path for path, module in modules.items() if path not in approved and not module.repair_only and all(
            target in approved and name in modules[target].functions for target, name in module.imports.values()
        )}
        if not ready:
            node_paths = node_source_paths(files)
            if repairable is not None:
                # A repair target must not make any other module eligible via imports.
                repairable.update(path for path, module in modules.items()
                                  if module.repair_only and not (module.unused_import or module.conversion) and all(
                                      target in approved and name in modules[target].functions
                                      for target, name in module.imports.values()))
                # Do not widen an existing scope or turn a runnable baseline into a blocked one.
                if not approved and not repairable and len(modules) == 1 and not node_paths:
                    path, module = next(iter(modules.items()))
                    if (module.unused_import or module.conversion) and _directly_checked(files, path, module):
                        repairable.add(path)
            return {path: files[path] for path in sorted(approved | node_paths)}
        approved.update(ready)


def editable_sources(files: dict[str, bytes]) -> set[str]:
    return set(visible_sources(files))


def _exact_start(path, current, before):
    start = current.find(before) if before else -1
    if start < 0:
        raise ExecutionError("invalid_edit", "The edit requires a unique exact changed source range")
    positions = [start]
    while len(positions) < 5:
        match = current.find(before, positions[-1] + 1)
        if match < 0:
            break
        positions.append(match)
    if len(positions) > 1:
        count = "5+" if len(positions) == 5 else len(positions)
        offsets = ", ".join(str(len(current[:position].decode("utf-8"))) for position in positions[:4])
        raise ExecutionError("invalid_edit", f"Ambiguous exact edit in {path} ({digest(current)}). "
                             f"Found {count} matches at character offsets {offsets}.")
    return start


def prepare_repository_edits(snapshot: dict[str, bytes], edits: list[dict],
                             editable_paths: set[str] | frozenset[str], *, framework=None) -> dict[str, bytes]:
    """Apply ordered exact hunks in memory. The caller binds the base fingerprint and scope."""
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise ExecutionError("invalid_source", "A bounded nonempty list of repository edits is required")
    if not isinstance(editable_paths, (set, frozenset)):
        raise ExecutionError("scope_denied", "An explicit set of permitted paths is required")
    repairable = set()
    original = set(visible_sources(snapshot, repairable=repairable))
    if framework and framework.path in snapshot:
        original.add(framework.path)
    candidate = dict(snapshot)
    touched = set()
    total = 0
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"path", "search", "replacement"}:
            raise ExecutionError("invalid_source", "Expected an exact path, search and replacement")
        path, search, replacement = edit["path"], edit["search"], edit["replacement"]
        if (not isinstance(path, str) or path not in editable_paths
                or path in snapshot and path not in original and path not in repairable
                or not (eligible_source_path(path) or new_test_allowed(path, snapshot)
                        or framework and path in framework.new_tests and path not in snapshot)):
            raise ExecutionError("policy_denied", "Path is outside the approved repository edit scope", category="edit_scope")
        if not isinstance(search, str) or not isinstance(replacement, str):
            raise ExecutionError("invalid_source", "Expected UTF-8 text for the edit")
        if len(search) + len(replacement) > MAX_CHANGE_BYTES:
            raise ExecutionError("limit", "Repository edit input exceeds source limits")
        try:
            before, after = search.encode("utf-8"), replacement.encode("utf-8")
        except UnicodeError:
            raise ExecutionError("invalid_source", "Invalid Unicode in source edit") from None
        total += len(before) + len(after)
        if total > MAX_CHANGE_BYTES or b"\x00" in before + after:
            raise ExecutionError("limit", "Repository edit input exceeds source limits")
        if path in candidate:
            current = candidate[path]
            if before == after:
                raise ExecutionError("invalid_edit", "The edit requires a unique exact changed source range")
            start = _exact_start(path, current, before)
            updated = current[:start] + after + current[start + len(before):]
        elif before or not after:
            raise ExecutionError("invalid_edit", "New files require empty search and nonempty replacement")
        else:
            updated = after
        if len(updated) > MAX_MODULE_BYTES:
            raise ExecutionError("limit", "Edited module exceeds the source limit")
        touched.add(path)
        candidate[path] = updated
    validate_tree_paths(candidate)
    supplemental = {path for path in touched if new_test_allowed(path, snapshot)
                    or framework and path in framework.new_tests and path not in snapshot}
    for path in supplemental:
        if is_public_test_path(path):
            validate_added_python_test(candidate[path], candidate, enrolled=framework)
    diagnostics = {}
    approved = set(visible_sources(candidate, diagnostics=diagnostics))
    if framework and framework.path in original:
        if framework.path in touched:
            framework.validate(snapshot[framework.path], candidate[framework.path])
        approved.add(framework.path)
    unchanged = any(candidate[path] == snapshot.get(path) for path in touched)
    if unchanged or not (original | (touched - supplemental)) <= approved:
        kinds = {diagnostics[path] for path in touched if path in diagnostics}
        diagnostic = "no_change" if unchanged else next(iter(kinds)) if len(kinds) == 1 else None
        message = f"{SOURCE_PROFILE_ERROR} ({diagnostic})" if diagnostic else SOURCE_PROFILE_ERROR
        raise ExecutionError("policy_denied", message, category="source_profile")
    return candidate
