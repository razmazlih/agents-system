import unittest

from lab.dynamic.cohort import canonical, digest
from lab.learning.contracts import LearningError
from lab.learning.protocol import (
    STEPS,
    DEFAULT,
    batch,
    compare,
    new_plan,
    stages,
    variant,
)
from lab.learning.research import preregistration


class LearningProtocolTests(unittest.TestCase):
    def test_preregistered_groups_are_disjoint_and_batch_has_public_fields_only(self):
        experiment = {
            "id": "1" * 32,
            "plan": new_plan(adaptive={"repair_image": None}),
            "baseline": DEFAULT,
            "candidate": variant("model"),
        }
        plan = experiment["plan"]
        plan["preregistration"] = preregistration(plan, DEFAULT, experiment["candidate"])
        groups = [
            set(digest(case.public.inputs) for case in stages(experiment["plan"], name))
            for name in ("diagnostic", "reference", "development", "fresh", "regressions")
        ]
        self.assertEqual([len(group) for group in groups], [6, 6, 30, 30, 6])
        self.assertEqual(len(set.union(*groups)), 78)
        self.assertEqual(len(STEPS), 156)
        first, oracle = batch(experiment, 0)
        self.assertEqual(set(first["cases"][0]), {"id", "prompt", "inputs", "language", "lane"})
        self.assertEqual(first["cohort_digest"], digest(first["cases"]))
        self.assertNotIn(canonical(oracle[0].expected), canonical(first))
        experiment["plan"]["commitments"]["development"] = "0" * 64
        with self.assertRaisesRegex(LearningError, "conflict"):
            batch(experiment, 0)

    def test_partial_learning_metrics_identify_planned_cases_and_provider_coverage(self):
        plan = new_plan(adaptive={"repair_image": None})
        candidate = variant("model")
        plan["preregistration"] = preregistration(plan, DEFAULT, candidate)
        trial = {"id": "1" * 32, "plan": plan, "baseline": DEFAULT, "candidate": candidate}
        case = {"id": "diagnostic-fixture", "family": 1, "difficulty": "easy", "language": "en",
                "passed": False, "tokens": 40, "calls": 1, "elapsed_ms": 15, "mode": None,
                "security": 0, "outcome": "timeout", "measured_tokens": 0, "measured_calls": 0}
        rows = []
        for arm in ("baseline", "candidate"):
            step = next(i for i, slot in enumerate(STEPS) if slot[:2] == ("diagnostic", arm))
            score = case if arm == "baseline" else dict(case, passed=True, mode="model", tokens=10,
                                                      outcome="answered", measured_tokens=10, measured_calls=1)
            rows.append({"step": step, "result": {"scores": [score]}})
        state, _, metrics = compare(rows, trial, partial=True)
        self.assertIsNone(state)
        self.assertEqual((metrics["diagnostic"]["paired"], metrics["diagnostic"]["planned_pairs"]), (1, 6))
        for arm, measured, charged in (("baseline", 0, 40), ("candidate", 1, 10)):
            self.assertEqual(metrics["diagnostic"][f"{arm}_measured_calls"], measured)
            self.assertEqual(metrics["diagnostic"][f"{arm}_tokens"], charged)
