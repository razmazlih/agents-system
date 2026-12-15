"""Keep OCI modules together except independent preview cases."""

import unittest

from scripts.regression import parallel
from scripts.regression.verification import finish, plan
from scripts.regression.worker import TimedResult
from scripts.test_offline import cases


_PREVIEW = "tests.test_execution_delivery.PreviewBrowserOCITests."
_OCI_INPUTS = ("RELAY_TEST_DOCKER_SOCKET", "RELAY_TEST_PARSER_IMAGE", "RELAY_LAB_TEST_IMAGE",
               "RELAY_DYNAMIC_TEST_IMAGE", "RELAY_LEARNING_ARTIFACT_IMAGE",
               "RELAY_TEST_PRIVATE_SERVICE_IMAGE", "RELAY_TEST_PRIVATE_SERVICE_SOCKET")


def _groups(suite):
    groups = {}
    for case in cases(suite):
        name = case.id()
        # Only these independent preview methods can cross fixture boundaries.
        key = name if name.startswith(_PREVIEW) else case.__class__.__module__
        groups.setdefault(key, []).append(name)
    return groups


def run(suite):
    groups = _groups(suite)
    execution = plan("oci", groups, workers=2, setup=1.0)
    if len(execution.bins) == 1:
        by_id = {case.id(): case for case in cases(suite)}
        ordered = unittest.TestSuite(by_id[name] for key in execution.bins[0] for name in groups[key])
        result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(ordered)
        if not finish(execution, result.records) and result.wasSuccessful() and not result.skipped:
            raise ValueError("Inconsistent serial OCI result")
        return result

    return parallel.run(execution)
