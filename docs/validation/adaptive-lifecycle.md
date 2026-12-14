# Regression review and consolidation record

Use an affected contract from the registry to start triage. Check the full registry for related tests when the symbol has no exact match.

```sh
.venv/bin/python -m scripts.regression incident --contract orchestration.local_page_intent.local_page_intent
.venv/bin/python -m scripts.regression audit
```

The read-only [review API](../../scripts/regression/lifecycle.py) returns leads. A matching import alone cannot prove coverage. Reproduce the incident against the existing test, strengthen a partial assertion, or parameterize variants of one fault. Add a separate case for a new behavior or a distinct fixture boundary. Require the test to fail on the fault and pass on the repair.

The explicit audit indexes Python assertions within a fixture class and lane. Repeated observed calls with identical assertions may have distinct setups. Matching whole bodies include decorators and literal values. The report highlights slower copies only with at least two observations per copy, no recorded failures, a passing latest observation and no protected member. These means can be noisy. A mock-call-only check may be essential to verify a denied effect. Unresolved, generated or unsupported tests remain unassessed. No audit result can remove a test, suppress execution, or approve a change.

Before consolidation, record the old and new IDs, contract, evidence on valid and faulty behavior, lost or retained controls and rationale in version control. Check external selectors. Require independent review of any coverage change, especially for permissions, isolation, data integrity, false success and evaluator gates. Keep protected criteria and evaluator inputs outside the proposing agent's authority.

## Page action routing, 2026-12-14

Codex authored and exercised this unit-only change in Cloud with Python 3.12.14 on the base below. Both previous `LocalPageIntentTests` methods shared assertions on the same two production functions. The registry selector covers the whole module. No other tracked caller referenced the previous method names.

| Previous methods in [the module](../../tests/test_local_page_intent.py) | Replacement |
| --- | --- |
| `test_new_build_with_click_instructions_is_not_an_existing_page_action` and `test_explicit_archive_files_are_deliverables_not_interaction_targets` | `test_build_instructions_are_distinct_from_page_actions` |

All three build prompts with click instructions must dispatch to engineering and yield no existing-page action. The same test preserves five unresolved interactions and one valid local action. Subtests now report every unresolved mismatch. This saves duplicated assertion maintenance. No significant runtime gain is claimed here.

| Isolated control | Original module | Parameterized module |
| --- | ---: | ---: |
| Unchanged implementation | 8 passed | 7 passed |
| Lose the new-build exemption in page routing | 3 failures | 3 failures |
| Ignore the English archive manifest | 1 failure | 1 failure |
| Ignore the Hebrew archive manifest | 1 failure | 1 failure |
| Ignore the converter manifest | 1 failure | 1 failure |
| Swallow unresolved requests | 5 failures | 9 failures |

Each version caught all five faults. Failure counts include other affected subtests in the module. The last mutant previously stopped the denial loop at its first failure. This sample supports the specific consolidation only. Review remains a separate decision.

### Isolated replay

Run from the reviewed checkout. A temporary extract holds the fixed production baseline for both runs. Only the test module changes between comparisons. The replay requires no model, network or persisted Relay state.

```sh
.venv/bin/python - <<'PY'
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import sys

base = "a1916acac766f59102845024fd86215aea6c6d4f"
with TemporaryDirectory() as tmp:
    root = Path(tmp)
    archive = run(["git", "archive", base], check=True, capture_output=True)
    run(["tar", "-x", "-C", tmp], input=archive.stdout, check=True)
    page = root / "orchestration/local_page_intent.py"
    delivery = root / "orchestration/delivery_intent.py"
    tests = Path("tests/test_local_page_intent.py")
    for label in ("baseline", "candidate"):
        if label == "candidate":
            (root / tests).write_bytes(tests.read_bytes())
        for file, needle, replacement in (
            (page, "", ""),
            (page, 'if scope is None and delivery_intent(text).mode == "engineering":', 'if False:'),
            (delivery, 'if manifest:', 'if manifest and "archive" not in directive:'),
            (delivery, 'if manifest:', 'if manifest and "ארכיון" not in directive:'),
            (delivery, 'if manifest:', 'if manifest and "converter" not in directive:'),
            (page, 'return {} if has_page else None', 'return None'),
        ):
            original = file.read_text()
            assert needle in original
            file.write_text(original.replace(needle, replacement))
            result = run([sys.executable, "-B", "-m", "unittest", "tests.test_local_page_intent"],
                         cwd=tmp, text=True, capture_output=True)
            file.write_text(original)
            print(label, replacement or "clean", result.stderr.splitlines()[-1])
            assert result.returncode == int(bool(needle))
            assert "ERROR:" not in result.stderr and "errors=" not in result.stderr and "skipped" not in result.stderr
            if needle:
                assert "FAIL: " in result.stderr
PY
```
