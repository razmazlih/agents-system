"""Relay development checks. Explicit lanes and CI remain independent full gates."""

import argparse
import json
from pathlib import Path
import sys

from scripts.regression.engine import run
from scripts.regression.evidence import Session
from scripts.validation_evidence import write_receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", default="run",
                        choices=["plan", "run", "full", "shadow", "watch", "registry", "audit", "incident"])
    parser.add_argument("--base", default="HEAD", help="exact comparison ref including worktree edits")
    parser.add_argument("--output", type=Path, help="fresh JSON path, otherwise print summary")
    parser.add_argument("--contract")
    args = parser.parse_args(argv)
    if args.mode == "incident" and not args.contract:
        parser.error("incident requires --contract")
    if args.output and (args.output.exists() or args.output.is_symlink() or args.mode == "watch"):
        parser.error("use a fresh output path with a single run")
    session = Session()
    while True:
        try:
            report = run("run" if args.mode == "watch" else args.mode, args.base,
                         session=session, contract=args.contract)
        except KeyboardInterrupt:
            report = {"status": "cancelled", "delivery": "blocked"}
        except Exception as error:
            # Neither arbitrary exception messages nor test logs belong in receipts.
            report = {"status": "blocked", "delivery": "blocked", "reason": type(error).__name__}
            print("Check discovery and prerequisites. Full fallback: python -m scripts.test_offline all --with-postgres",
                  file=sys.stderr)
        if args.output:
            write_receipt(args.output, report)
        if args.output or args.mode in {"run", "full", "shadow", "watch"}:
            summary = {k: report[k] for k in ("status", "risk", "executed", "seconds", "reason",
                                               "shadow", "expanded", "delivery", "history") if k in report}
            summary["reused"] = len(report.get("reusable", []))
            print(json.dumps(summary), flush=True)
        else:
            print(json.dumps(report, indent=2))
        if args.mode != "watch" or report.get("status") in ("cancelled", "blocked"):
            break
        print("Press Enter after editing to recheck, or EOF to finish.", file=sys.stderr)
        if not sys.stdin.readline():
            break
    return {"failed": 1, "blocked": 2, "cancelled": 130}.get(report.get("status"), 0)


if __name__ == "__main__":
    raise SystemExit(main())
