import unittest
from copy import deepcopy

from lab.learning import research
from lab.learning.contracts import LearningError
from lab.learning.protocol import (
    DEFAULT,
    batch,
    compare,
    STEPS,
    new_plan,
    stages,
    variant,
)

MODEL = {"name": "synthetic", "digest": "a" * 64}


class AdaptivePlanTests(unittest.TestCase):
    def test_calibration_cannot_change_registered_proof_or_count_as_a_proven_gain(self):
        scope = research.scope("a" * 40, {"os": "test"}, "balanced", MODEL)
        one = new_plan(adaptive=scope)
        history = [
            {"id": f"receipt-{i}", "family": 2, "language": "en", "difficulty": "medium", "passed": False}
            for i in range(3)
        ]
        two = new_plan(adaptive=scope, observations=history, changed_paths=["lab/dynamic/reasoning.py"])
        self.assertEqual(
            [case.public.id for case in stages(one, "reference")],
            [case.public.id for case in stages(two, "reference")],
        )
        self.assertNotEqual(one["diagnostic"]["slots"], two["diagnostic"]["slots"])
        experiment = {"id": "a" * 32, "plan": one, "baseline": DEFAULT, "candidate": variant("model")}
        one["preregistration"] = research.preregistration(one, DEFAULT, experiment["candidate"])
        receipts = []
        for step, (phase, arm, _) in enumerate(STEPS[:24]):
            payload, (case,) = batch(experiment, step)
            score = {
                "id": case.public.id,
                "family": case.family.number,
                "difficulty": case.difficulty,
                "language": case.public.language,
                "passed": phase == "reference" or arm == "candidate",
                "outcome": "answered",
                "tokens": 10,
                "calls": 1,
                "elapsed_ms": 1,
                "mode": "dynamic",
                "security": 0,
            }
            receipts.append({"step": step, "result": {"scores": [score], "versions": payload["versions"]}})
        state, _, metrics = compare(receipts, experiment, partial=True)
        self.assertIsNone(state)
        self.assertEqual(metrics["diagnostic"]["gains"], 6)
        self.assertIsNone(metrics["diagnostic"]["exact_mcnemar_p"])
        self.assertEqual(metrics["development"]["paired"], 0)
        with self.assertRaisesRegex(LearningError, "conflict"):
            compare(receipts + receipts[:2], experiment, partial=True)
        tampered = deepcopy(experiment)
        tampered["plan"]["rule"]["alpha"] = 1.0
        with self.assertRaisesRegex(LearningError, "conflict"):
            batch(tampered, 0)

    def test_hypotheses_require_compatible_observations_and_stop_at_exhaustion(self):
        candidate, _ = research.choose_hypothesis(DEFAULT, [], [], has_repair=False)
        self.assertEqual(candidate[2]["mode"], "model")
        wrong = [{"reason": "missing_fields", "passed": False}] * 3
        candidate, _ = research.choose_hypothesis(DEFAULT, [], wrong, has_repair=False)
        self.assertEqual(candidate[2]["mode"], "dynamic")
        failed = [{"reason": "environment_blocked", "passed": False}] * 3
        self.assertEqual(
            research.choose_hypothesis(DEFAULT, [], failed, has_repair=False),
            (None, "resolve_execution_conditions"),
        )
        history = []
        for _ in range(5):
            candidate, _ = research.choose_hypothesis(DEFAULT, history, [], has_repair=False)
            self.assertIsNotNone(candidate)
            history.append({"baseline": DEFAULT, "candidate": candidate[2]})
        self.assertEqual(
            research.choose_hypothesis(DEFAULT, history, [], has_repair=False),
            (None, "strategy_catalog_exhausted"),
        )
