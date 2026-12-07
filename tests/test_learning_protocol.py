import unittest

from lab.dynamic.cohort import canonical, digest
from lab.learning.contracts import LearningError
from lab.learning.protocol import (
    STEPS,
    DEFAULT,
    batch,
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
