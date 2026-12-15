"""Compare private development reports and hosted receipts offline. No approval path."""

import argparse
import json
from pathlib import Path
import re

from scripts.regression.inputs import digest
from scripts.regression.worker import _unique


def scope(report):
    if report.get("status") == "passed":
        stage = "development"
        sha = report["commit"]
        tree, environment = report["tree"], report["environment"]
        cases = {key for key, row in report["results"].items() if row["outcome"] == "passed"}
        runtime = None
    elif report.get("status") == "VERIFIED" and report["executed"] is True:
        details = report["verification"]
        sha, stage = report["commit_sha"], details["stage"]
        tree, environment = details["tree"], details["environment"]
        cases = set(details["cases"])
        if (details["required"] != len(cases) or details["inventory"] != digest(sorted(cases))
                or any(row[0] != "passed" for row in details["cases"].values())):
            raise ValueError("Incomplete receipt")
        runtime = [report.get("runtime"), report.get("image_id")]
    else:
        raise ValueError("Only completed observations can be compared")
    if (not cases or stage not in {"development", "local", "branch_tip", "earlier_push", "manual", "merge_tree"}
            or not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", sha)
            or any(not re.fullmatch("[0-9a-f]{64}", value) for value in (tree, environment))):
        raise ValueError("Invalid comparison identity")
    return stage, sha, tree, environment, cases, runtime


def compare_work(first, second):
    a, b = scope(first), scope(second)
    return {"stages": [a[0], b[0]], "same_sha": a[1] == b[1], "same_tree": a[2] == b[2],
            "same_environment": a[3] == b[3], "common_executed_ids": len(a[4] & b[4]),
            "same_inventory": a[4] == b[4], "same_runtime": a[5] == b[5] if a[5] and b[5] else None,
            "action": "observe_only"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs=2)
    args = parser.parse_args()
    try:
        rows = []
        for path in args.reports:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 32_000_000:
                raise ValueError("Missing or oversized input")
            rows.append(json.loads(path.read_bytes(), object_pairs_hook=_unique))
        print(json.dumps(compare_work(*rows)))
    except (TypeError, ValueError, OSError, IndexError, KeyError, AttributeError, RecursionError):
        parser.error("Two completed reports with execution inventories are required")


if __name__ == "__main__":
    main()
