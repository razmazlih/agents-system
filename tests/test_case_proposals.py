import unittest
from unittest.mock import patch

from lab.dynamic.cohort import canonical
from lab.learning.contracts import LearningError
from lab.learning.proposal_contract import descriptor
from lab.learning.proposal_verifier import build_case, validate_descriptor

SPEC = {"family": 2, "difficulty": "hard", "variation": "partial_correction"}
NEW = {"family": "new", "difficulty": "medium", "variation": "cross_region_history"}


class ProposalControlTests(unittest.TestCase):
    def test_generator_replay_and_oracle_controls(self):
        for difficulty in ("easy", "medium", "hard"):
            for variation in ("partial_correction", "ignored_draft"):
                spec = dict(SPEC, difficulty=difficulty, variation=variation)
                result = validate_descriptor(spec)
                self.assertEqual(
                    result["checks"], dict.fromkeys(["known_good", "broken", "semantic", "cosmetic"], True)
                )
                for lang in ("en", "he"):
                    built = build_case(spec, "repeat", 0, lang)
                    self.assertEqual(built, build_case(spec, "repeat", 0, lang))
                    self.assertNotEqual(built.public.inputs, build_case(spec, "other", 0, lang).public.inputs)
                    self.assertNotIn(canonical(built.expected), canonical(built.public.inputs))
        with patch("lab.learning.proposal_verifier._resolve", return_value={"claim": "wrong"}):
            self.assertFalse(validate_descriptor(SPEC)["checks"]["known_good"])
        composite = dict(NEW, composition={"families": [3, 2], "operation": "reconcile"})
        self.assertEqual(descriptor(composite), composite)
        self.assertIsNone(validate_descriptor(composite)["verifier"])
        with self.assertRaises(LearningError):
            build_case(NEW, "unverified", 0, "en")

    def test_denies_executable_fields_spoofed_authority_and_unapproved_fields(self):
        for bad in (
            dict(SPEC, checker="code"),
            dict(SPEC, family=True),
            dict(NEW, variation="a/b"),
            dict(SPEC, variation="run_python"),
            dict(SPEC, approved=True),
            dict(SPEC, expected={}),
            dict(NEW, composition={"families": [2, 2], "operation": "compare"}),
            dict(NEW, composition={"families": [2, 31], "operation": "compare"}),
        ):
            with self.subTest(bad=bad), self.assertRaises(LearningError):
                descriptor(bad)
