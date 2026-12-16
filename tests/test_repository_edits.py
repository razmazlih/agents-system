import unittest

from execution.protocol import ExecutionError
from execution.repository_checks import inspect, scope_for, test_snapshot as checked_snapshot
from execution.repository_edits import (
    editable_sources, eligible_source_path, is_public_test_path, prepare_repository_edits,
    visible_sources,
)


class RepositoryEditTests(unittest.TestCase):
    def test_conversion_fallback_rejects_unknown_behaviour_and_indirect_or_foreign_tests(self):
        source = b"def measure(xs): return sum(map(int, xs))\n"
        test = (b"import unittest\nfrom roll import measure\nclass Checks(unittest.TestCase):\n"
                b"    def test_measure(self): self.assertEqual(measure(['2','3']), 5)\n")
        checked = {"test_roll.py": test}
        for cast in (b"int", b"str", b"float"):
            target = source.replace(b"int,", cast + b",")
            files = {"roll.py": target, **checked}
            self.assertEqual(inspect(files, "a" * 64, {})["repair_only"], ["roll.py"])
            self.assertNotIn("roll.py", visible_sources(files))
            self.assertNotIn("roll.py", checked_snapshot(files)[0])
        for bad in (
            source.replace(b"int,", b"eval,"), source.replace(b"int,", b"lambda x: x,"),
            source.replace(b"int,", b"int, xs,"), source.replace(b"(xs):", b"(xs, map):"),
            source.replace(b"xs))", b"xs.split(xs)))"), source.replace(b"xs))", b"range(len(xs))))"),
            source.replace(b"int,", b"int, *"), source.replace(b"xs))", b"values=xs))"),
            source.replace(b"int,", b"local,"), source.replace(b"xs))", b"xs.other()))"),
            b"import math\n" + source, source + b"def convert(xs): return 0\n",
            source.replace(b"measure", b"map"), source.replace(b"(xs):", b"(xs, int):"),
        ):
            with self.subTest(source=bad):
                self.assertNotIn("roll.py", scope_for({"roll.py": bad, **checked}, None))
        for extra in ({}, {"test_roll.py": test.replace(b"measure", b"other")},
                      {"consumer.py": b"from roll import measure\n", **checked},
                      {"test_roll.py": test.replace(b"['2','3']", b"input()")}):
            self.assertNotIn("roll.py", scope_for({"roll.py": source, **extra}, None))

    def test_unused_import_is_only_a_tested_repair_anchor_not_an_executable_dependency(self):
        original = b"def price(unit, count): return unit + count\n"
        checks = (
            b"import unittest\nfrom bill import price\nclass Charges(unittest.TestCase):\n"
            b"    def test_price(self): self.assertEqual(price(3, 5), 15)\n"
        )
        qualified = checks.replace(b"from bill import price", b"import bill").replace(b"Equal(price(", b"Equal(bill.price(")
        for name, test in [("math", checks), ("statistics", qualified)]:
            with self.subTest(name=name):
                header = f"import {name}\n"
                files = {"bill.py": header.encode() + original, "tests/test_bill.py": test}
                self.assertEqual(editable_sources({**files, "bill.py": original}), {"bill.py"})
                receipt = inspect(files, "a" * 64, {})
                self.assertEqual(receipt["editable_paths"], ["bill.py"])
                self.assertEqual(receipt["repair_only"], ["bill.py"])
                package = {**files, "tests/__init__.py": b"  \n"}
                self.assertEqual(scope_for(package, None), {"bill.py"})
                self.assertFalse(scope_for({**files, "tests/__init__.py": b"import bill\n"}, None))
                self.assertFalse(editable_sources(files))
                self.assertEqual(checked_snapshot(files)[0], {"tests/test_bill.py": test})
                patch = [self.edit("bill.py", header, ""), self.edit("bill.py", "unit + count", "unit * count")]
                candidate = prepare_repository_edits(files, patch, {"bill.py"})
                self.assertEqual(candidate, {"bill.py": original.replace(b"+", b"*"), "tests/test_bill.py": test})
                self.assertEqual(checked_snapshot(candidate)[0], candidate)
                self.assertEqual(files["bill.py"], header.encode() + original)
                with self.assertRaisesRegex(ExecutionError, "python_import"):
                    prepare_repository_edits(files, patch[1:], {"bill.py"})
                with self.assertRaisesRegex(ExecutionError, "scope"):
                    prepare_repository_edits(files, patch, set())
                with self.assertRaisesRegex(ExecutionError, "scope"):
                    prepare_repository_edits(files, [self.edit("tests/test_bill.py", "15", "8")], {"bill.py"})

    def test_import_repair_cannot_authorize_unrelated_unknown_or_referenced_dependencies(self):
        body = b"def cost(a, b): return a - b\n"
        original = b"import math\n" + body
        test = (b"import unittest\nfrom shop import cost\nclass Checks(unittest.TestCase):\n"
                b"    def test_cost(self): self.assertEqual(cost(4, 6), 10)\n")
        protected = {"test_shop.py": test}
        rejected = [
            b"import os\n" + body, b"import math as m\n" + body, b"from math import sqrt\n" + body,
            b"import math, statistics\n" + body, b"import math\nimport math\n" + body,
            original.replace(b"a - b", b"math.floor(a - b)"), original.replace(b"a - b", b"math"),
            original.replace(b"a, b", b"a: math, b"), original.replace(b"a, b", b"a, b, math"),
            original + b"math = 3\n", original + b"def math(a): return a\n", original + b"__all__ = ['math']\n",
            original + b"def bad(x): return open(x)\n", original + b"from local import helper\n",
            original.replace(b"return a - b", b"# type: (math, int) -> int\n    return a - b"),
            original.replace(b"a - b", b"sum(i for i in range(len(a)))"),
        ]
        for source in rejected:
            with self.subTest(source=source):
                files = {"shop.py": source, **protected}
                self.assertFalse(scope_for(files, None))
                with self.assertRaises(ExecutionError):
                    scope_for(files, ["shop.py"])
        for other in [
            {}, {"test_shop.py": b"import shop\n"}, {"test_shop.py": test.replace(b"cost(4, 6)", b"10")},
            {"test_shop.py": test.replace(b"cost(4, 6)", b"charge(4, 6)")},
            {"test_shop.py": test.replace(b"from shop import cost", b"from shop import math as cost")},
            {"test_shop.py": test.replace(b"from shop import cost", b"import shop").replace(b"cost(4, 6)", b"shop.math.pi")},
            {"test_shop.py": test.replace(b"def test_cost", b"@property\n    def test_cost")},
            {"test_shop.py": test.replace(b"from shop import cost", b"import shop as alias")
                                  .replace(b"cost(4, 6)", b"alias.cost(4, 6)")},
            {"test_shop.py": test + b"    def test_cost(self): self.assertEqual(cost(6, 4), 10)\n"},
            *({"test_shop.py": test.replace(b"cost(4, 6)", replacement)} for replacement in (
                b"cost(*args)", b"cost(*[4, 6])", b"cost(*(4, value))", b"cost(*(4,), *(6,))",
                b"cost(4, *(6,))", b"cost(*(4, abs(6)))", b"cost(**{'a': 4, 'b': 6})",
                b"cost(*(1, 2, 3, 4, 5, 6, 7, 8, 9))",
            )),
            {"test_shop.py": test.replace(b"cost(4, 6)", b"getattr(shop, 'cost')(4, 6)")},
            {"test_shop.py": test.replace(b"from shop import cost", b"from shop import cost, math")},
            {"test_shop.py": test.replace(b"self.assertEqual", b"self.skipTest")},
            {"test_shop.py": test.replace(b"self.assertEqual", b"cost = str; self.assertEqual")},
            {"test_shop.py": test, "tests/test_stock.py": test},
            {"test_shop.py": test + b"#" * 32000}, {"test_shop.py": b"# coding: latin-1\n" + test},
            {**protected, "export.py": b"from shop import math\n"},
            {**protected, "consumer.py": b"from shop import cost\ndef price(a,b): return cost(a,b)\n"},
            {**protected, "other.py": body},
        ]:
            with self.subTest(other=other):
                files = {"shop.py": original, **other}
                self.assertEqual(scope_for(files, None), {"other.py"} if "other.py" in files else set())
        for target in ("private/shop.py", "policy.py", "config.py", "test_shop.py", "math.py"):
            with self.subTest(target=target):
                module = target.removesuffix(".py").replace("/", ".").encode()
                self.assertNotIn(target, scope_for({"test_order.py": test.replace(b"shop", module), target: original}, None))

    def test_mutation_diagnostics_are_fixed_and_do_not_grant_writes(self):
        files = {"convert.py": b"def fresh(items):\n    return list(items)\n"}
        for statement in ("items[0] = 4", "items[0][0] += 1", "alias = items\n    alias.clear()",
                          "result = []\n    result.append(3)", "items.sort()", "items.add(3)"):
            attempt = self.edit("convert.py", "return list(items)", statement + "\n    return items")
            with self.subTest(statement=statement), self.assertRaisesRegex(ExecutionError, "python_mutation") as error:
                prepare_repository_edits(files, [attempt], {"convert.py"})
            self.assertEqual((error.exception.code, error.exception.category), ("policy_denied", "source_profile"))
            self.assertNotIn(statement, str(error.exception))
        unknown = self.edit("convert.py", "list(items)", "items.private_method()")
        with self.assertRaises(ExecutionError) as error:
            prepare_repository_edits(files, [unknown], {"convert.py"})
        self.assertNotIn("python_mutation", str(error.exception))
        self.assertNotIn("private_method", str(error.exception))
        self.assertEqual(files, {"convert.py": b"def fresh(items):\n    return list(items)\n"})

    def test_index_traversal_is_repair_input_only_with_an_ordinary_approved_result(self):
        source = "def count(xs):\n    return sum(xs[i] for i in range(1, len(xs)))\n"
        files = {"scores.py": source.encode(), "test_scores.py": b"import scores\n",
                 "consumer.py": b"from scores import count\ndef total(xs): return count(xs)\n",
                 "other.py": b"def identity(n): return n\n"}
        receipt = inspect(files, "a" * 64, {"editable_paths": ["scores.py"]})
        self.assertEqual(receipt["repair_only"], ["scores.py"])
        self.assertEqual(receipt["editable_paths"], ["scores.py"])
        self.assertEqual(editable_sources(files), {"other.py"})
        self.assertEqual(set(checked_snapshot(files)[0]), {"test_scores.py", "other.py"})
        self.assertNotIn("consumer.py", scope_for(files, None))
        self.assertNotIn("repair_only", inspect(files, "a" * 64, {"editable_paths": ["other.py"]}))
        patch = [self.edit("scores.py", "sum(xs[i] for i in range(1, len(xs)))", "sum(xs)")]
        with self.assertRaisesRegex(ExecutionError, "scope"):
            prepare_repository_edits(files, patch, {"other.py"})
        candidate = prepare_repository_edits(files, patch, {"scores.py"})
        self.assertEqual(checked_snapshot(candidate)[0]["scores.py"], b"def count(xs):\n    return sum(xs)\n")
        self.assertEqual(candidate["test_scores.py"], files["test_scores.py"])
        for replacement in ("range(len(xs))", "range(4097)", "range(len(xs) * 3)", "range(xs[0])"):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ExecutionError, "python_range"):
                prepare_repository_edits(files, [self.edit("scores.py", "range(1, len(xs))", replacement)],
                                         {"scores.py"})

    def test_repair_scope_cannot_open_protected_paths_imports_or_unbounded_expressions(self):
        loop = b"def count(xs): return sum(i for i in range(len(xs)))\n"
        files = {name: loop for name in ("private/data.py", "tests/test_data.py", "auth.py", "eval/key.py")}
        files.update({"io.py": b"import os\n" + loop, "leak.py": loop + b"def f(): return open('x')\n",
                      "cycle.py": b"from cycle import other\n" + loop,
                      "outside.py": b"from private.data import value\n" + loop,
                      "nested.py": loop.replace(b"len(xs)", b"len(range(len(xs)))"),
                      "limit.py": loop.replace(b"len(xs)", b"4097, len(xs)"),
                      "computed.py": loop.replace(b"len(xs)", b"len(xs * 100)"),
                      "unknown.py": loop.replace(b"len(xs)", b"xs"),
                      "shadow.py": loop.replace(b"count(xs)", b"count(xs, len)"),
                      "active/__init__.py": b"import os\n", "active/data.py": loop})
        self.assertFalse(scope_for(files, None))
        for path in files:
            with self.subTest(path=path), self.assertRaises(ExecutionError):
                scope_for(files, [path])
        self.assertEqual(editable_sources({"limit.py": loop.replace(b"len(xs)", b"4096")}), {"limit.py"})

    def test_value_error_and_bounded_integer_formats_within_pure_repository_scope(self):
        sources = {
            "labels.py": b"def label(value):\n    if not value:\n        raise ValueError('empty')\n    return f'{value:02d}'\n",
            "dynamic.py": b"def label(value, width):\n    return f'{value:{width}d}'\n",
            "huge.py": b"def label(value):\n    return f'{value:100000000d}'\n",
            "exception.py": b"def label(value):\n    raise value\n",
            "cause.py": b"def label(value):\n    raise ValueError('empty') from value\n",
            "shadow.py": b"def label(ValueError):\n    raise ValueError('empty')\n",
            "protected/test_labels.py": b"def label(value):\n    return f'{value:02d}'\n",
        }
        self.assertEqual(editable_sources(sources), {"labels.py"})

    def setUp(self):
        self.files = {
            "pricing.py": b"# price in cents\r\ndef net_cents(unit, quantity=1):\r\n    return unit + quantity\r\n",
            "invoice.py": b"from pricing import net_cents\n\ndef charge(unit, qty):\n    return net_cents(unit, qty) + 1\n",
            "tests/test_billing.py": b"# public operator test",
            "eval/answer.py": b"# private labels",
            "README.md": b"untrusted docs",
        }

    @staticmethod
    def edit(path, search, replacement):
        return {"path": path, "search": search, "replacement": replacement}

    def test_two_file_fix_preserves_original_bytes_and_unrelated_files(self):
        original = dict(self.files)
        candidate = prepare_repository_edits(self.files, [
            self.edit("pricing.py", "unit + quantity", "unit * quantity"),
            self.edit("invoice.py", "return net_cents(unit, qty) + 1", "return net_cents(unit, qty)"),
        ], editable_sources(self.files))
        self.assertEqual(self.files, original)
        self.assertEqual(candidate["pricing.py"], original["pricing.py"].replace(b"+", b"*"))
        self.assertEqual(candidate["invoice.py"], original["invoice.py"].replace(b" + 1", b""))
        for path in ("tests/test_billing.py", "eval/answer.py", "README.md"):
            self.assertEqual(candidate[path], original[path])
        self.assertEqual(set(visible_sources(self.files)), {"pricing.py", "invoice.py"})

    def test_coordinated_feature_can_add_approved_module_and_revise_exact_hunk(self):
        path = "labels.py"
        helper = ("def _label(name): return f'{name.strip().lower()}'\n\n"
                  "def labels(names: list[str]) -> list[str]:\n"
                  "    return sorted({_label(name) for name in names if name.strip()})\n")
        edits = [self.edit(path, "", helper),
                 self.edit("invoice.py", "from pricing import", "from labels import labels\nfrom pricing import"),
                 self.edit("invoice.py", "def charge", "def catalog(names):\n    return labels(names)\n\ndef charge"),
                 self.edit("invoice.py", "return labels(names)", "return tuple(labels(names))")]
        with self.assertRaises(ExecutionError):
            prepare_repository_edits(self.files, edits, editable_sources(self.files))
        candidate = prepare_repository_edits(self.files, edits, editable_sources(self.files) | {path})
        self.assertEqual(candidate[path], helper.encode())
        self.assertIn(b"return tuple(labels(names))", candidate["invoice.py"])
        self.assertEqual(editable_sources(candidate), {"pricing.py", "invoice.py", "labels.py"})

    def test_conflicting_late_hunk_and_nonunique_search_leave_base_intact(self):
        original = dict(self.files)
        for bad in ("missing", "unit", ""):
            edits = [self.edit("invoice.py", " + 1", ""), self.edit("pricing.py", bad, "anything")]
            with self.subTest(bad=bad), self.assertRaises(ExecutionError) as failure:
                prepare_repository_edits(self.files, edits, {"pricing.py", "invoice.py"})
            self.assertEqual(failure.exception.code, "invalid_edit")
            self.assertEqual(self.files, original)
        with self.assertRaises(ExecutionError):
            prepare_repository_edits({"m.py": b'# aaa\n'}, [self.edit("m.py", "aa", "ab")], {"m.py"})

    def test_restricted_paths_and_nonconforming_imports_are_excluded(self):
        paths = ["tests/test_api.py", "conftest.py", "protect/credentials.py", "lab/measure.py",
                 "eval/ground_truth.py", "scripts/setup.py", "policy/edges.py", "__init__.py",
                 "nested/unittest.py", "sitecustomize.py", "../other.py", ".github/check.py"]
        for path in paths:
            with self.subTest(path=path):
                self.assertFalse(eligible_source_path(path))
                with self.assertRaises(ExecutionError):
                    prepare_repository_edits({}, [self.edit(path, "", "def cost(): return 1")], {path})
        self.assertTrue(is_public_test_path("tests/test_billing.py"))
        self.assertTrue(is_public_test_path("test_billing.py"))
        for path in ("lib/test_cases.py", "tests/private/test_billing.py", "tests/test_eval.py"):
            self.assertFalse(is_public_test_path(path))
        sources = {"safe.py": b"def identity(x): return x",
                   "outer.py": b"from missing import service\ndef run(x): return service(x)",
                   "transitive.py": b"from outer import run\ndef total(x): return run(x)",
                   "pkg/__init__.py": b"import sys",
                   "pkg/util.py": b"def number(): return 2",
                   "consumer.py": b"from pkg.util import number\ndef value(): return number()"}
        self.assertNotIn("outer.py", editable_sources(sources))
        self.assertNotIn("transitive.py", editable_sources(sources))
        self.assertNotIn("pkg/util.py", editable_sources(sources))
        self.assertNotIn("consumer.py", editable_sources(sources))

    def test_forbidden_module_or_computation_fails_before_any_write(self):
        disallowed = (
            "import os\ndef price(): return 1",
            "from missing import helper\ndef price(x): return helper(x)",
            "def price(x): return getattr(x, 'value')",
            "def price(x): return x.__class__",
            "def price(callback): return callback()",
            "def price(x): return open(x)",
            "def price(x): return globals()",
            "def price(x): return x.format(x)",
            "def price(x): return price(x)",
            "def price(x): return other(x)\ndef other(x): return price(x)",
            "def price(x):\n    while x: x -= 1\n    return x",
            "def price(x): return [x for i in range(100000)]",
            "def price(x): return x ** 3000000",
            "def price(x=len([])): return x",
            "def price(x):\n    x[0] = 2\n    return x",
            "@unknown\ndef price(x): return x",
            "# coding: latin-1\ndef price(x): return x",
        )
        for source in disallowed:
            with self.subTest(source=source), self.assertRaises(ExecutionError):
                prepare_repository_edits({}, [self.edit("prices.py", "", source)], {"prices.py"})

    def test_missing_dependency_or_oversized_edit_cannot_partially_change_candidate(self):
        for edit in (self.edit("pricing.py", "def net_cents", "def renamed"),
                     self.edit("pricing.py", "+", "#" * 65_000),
                     self.edit("invoice.py", " + 1", "\ud800"),
                     {"path": "invoice.py", "replace_all": True}):
            with self.subTest(fields=list(edit)), self.assertRaises(ExecutionError):
                prepare_repository_edits(self.files, [edit], editable_sources(self.files))


class ExtendedLanguageEditTests(unittest.TestCase):
    def test_data_class_methods_and_added_regression_preserve_operator_tests(self):
        source = ("class Price:\n    def __init__(self, amount: int):\n        self.amount = amount\n"
                  "    def total(self, quantity: int) -> int:\n        return self.amount + quantity\n")
        files = {"price.py": source.encode(), "test_original.py": b"# operator-owned",
                 "billing.py": b"def charge(unit, quantity): return unit * quantity\n"}
        added = ("import unittest\nfrom billing import charge\nclass BillingTests(unittest.TestCase):\n"
                 "    def test_zero(self):\n        self.assertEqual(charge(12, 0), 0)\n")
        scoped = {"price.py", "test_examples.py"}
        edits = [{"path": "price.py", "search": "self.amount +", "replacement": "self.amount *"},
                 {"path": "test_examples.py", "search": "", "replacement": added}]
        result = prepare_repository_edits(files, edits, scoped)
        self.assertEqual(result["test_original.py"], files["test_original.py"])
        self.assertEqual(result["test_examples.py"], added.encode())
        self.assertIn("price.py", editable_sources(result))
        qualified = added.replace("from billing import charge", "import billing").replace("charge(12", "billing.charge(12")
        unpacked = added.replace("charge(12, 0)", "charge(*(12, 0))")
        for bad in (qualified, unpacked, added.replace("self.assertEqual", "self.skipTest"),
                    added.replace("0), 0)", "0), open('answer'))"),
                    added.replace("import unittest", "import os"), added.replace("self):", "self=unittest):")):
            with self.subTest(bad=bad), self.assertRaises(ExecutionError):
                prepare_repository_edits(files, [{**edits[1], "replacement": bad}], scoped)
        with self.assertRaises(ExecutionError):
            prepare_repository_edits(result, [{**edits[1], "search": "12", "replacement": "13"}], scoped)

    def test_class_hooks_decorators_and_unreviewed_attributes_are_denied(self):
        source = ("class Price:\n    def __init__(self, n): self.n = n\n"
                  "    def total(self): return self.n\n")
        for bad in (source.replace("class Price:", "class Price(dict):"),
                    source.replace("def total", "def __getattr__"),
                    source.replace("return self.n", "return self.__dict__"),
                    source.replace("self.n = n", "self.n = open('file')"),
                    source.replace("class Price", "@staticmethod\nclass Price")):
            self.assertNotIn("price.py", editable_sources({"price.py": bad.encode()}))


class FrameworkFunctionTests(unittest.TestCase):
    def setUp(self):
        from execution.framework_profile import FrameworkBehavior
        self.profile = FrameworkBehavior(path="items/core.py", symbol="charge", cases=[
            {"args":[2], "expected":4}, {"args":[0], "expected":0}])
        self.original = b"import math\n\ndef untouched(x): return math.floor(x)\n\ndef charge(x: int) -> int:\n    return x + 2\n"

    def test_function_enrollment_grants_no_repair_only_execution_exception(self):
        for body in (b"sum(i for i in range(len(x)))", b"sum(map(int, x))"):
            with self.subTest(body=body), self.assertRaises(ExecutionError):
                self.profile.validate(self.original, self.original.replace(b"x + 2", body))

    def test_all_surrounding_bytes_and_the_signature_stay_pinned(self):
        valid = self.original.replace(b"x + 2", b"x * 2")
        self.profile.validate(self.original, valid)
        for bad in [valid.replace(b"math.floor", b"math.ceil"), valid.replace(b"x: int", b"x: str"),
                    valid.replace(b"x * 2", b"untouched(x)"), valid.replace(b"x * 2", b"open('state')"),
                    valid + b"print(123)\n", valid.replace(b"x * 2", b"x.encode('custom-codec')")]:
            with self.subTest(bad=bad), self.assertRaises(ExecutionError):
                self.profile.validate(self.original, bad)

    def test_protected_grade_requires_exact_scalar_types_full_rows_and_success(self):
        from types import SimpleNamespace
        for stdout, status in [("[4,0]",0), ("[4,false]",0), ("[4]",0), ("[4,0]",1), ("message\n[4,0]",0)]:
            self.assertEqual(self.profile.grade(SimpleNamespace(stdout=stdout, exit_code=status)),
                             stdout == "[4,0]" and status == 0)
