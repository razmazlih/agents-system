"""Short-lived operator attestations for an exact push to Relay."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

REPO = "razmazlih/agents-system"
TIERS = ("unit", "integration", "browser")
NAMESPACE = "relay-mac-checks-v2"
MAX_TIPS = 64
POLICY_PATHS = (".github/workflows", ".python-version", "compose.yaml", "infrastructure",
                "lab", "ops", "requirements.txt", "requirements-postgres.txt", "scripts", "tests")


def inputs(sha):
    # Tree entries bind all nested files, additions, deletions and modes. The signed
    # policy must match both the installed runner and CI's independent main checkout.
    if sha != "HEAD" and not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("Expected a full revision")
    tree = subprocess.check_output(["git", "--no-replace-objects", "ls-tree", "--full-tree", "-z", sha,
                                    "--", *POLICY_PATHS], timeout=15)
    return hashlib.sha256(tree).hexdigest()


def message(sha, image, timestamp, policy):
    if not re.fullmatch("[a-f0-9]{40}", sha) or not re.fullmatch("[a-f0-9]{64}", policy):
        raise ValueError("Invalid commit or policy digest")
    return json.dumps(dict(repository=REPO, commit_sha=sha, image=image, passed=TIERS,
                           timestamp=timestamp, policy=policy, version=2), sort_keys=True).encode()


def sign(key, sha, image, policy):
    stamp = int(time.time())
    signature = subprocess.check_output(
        ["ssh-keygen", "-Y", "sign", "-q", "-n", NAMESPACE, "-f", str(key)],
        input=message(sha, image, stamp, policy), timeout=15)
    return f"{stamp}:" + base64.b64encode(signature).decode()


def verified(receipt, trust, sha, policy):
    try:
        if len(receipt) > 1024 or len(trust) > 512:
            return False
        image, public = trust.split(" ", 1)
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image) or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+", public):
            return False
        stamp, signature = receipt.split(":", 1)
        if not re.fullmatch(r"[0-9]{10}", stamp) or not 0 <= time.time() - int(stamp) <= 3600:
            return False
        with tempfile.TemporaryDirectory() as directory:
            allowed = Path(directory) / "allowed"
            allowed.write_text(f"operator {public}\n")
            path = Path(directory) / "signature"
            path.write_bytes(base64.b64decode(signature, validate=True))
            result = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-q", "-n", NAMESPACE, "-f", allowed,
                 "-I", "operator", "-s", path], input=message(sha, image, int(stamp), policy),
                capture_output=True, timeout=10)
            return result.returncode == 0
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def for_tip(value, sha):
    """A single push can update several branches. Each proof is independently signed."""
    if len(value) > 48 * 1024:
        return ""
    if not value.startswith("["):
        return value
    try:
        entries = json.loads(value)
        if not 1 <= len(entries) <= MAX_TIPS:
            return ""
        proofs = {}
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 2:
                return ""
            revision, proof = entry
            if not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{40}", revision):
                return ""
            if revision in proofs or not isinstance(proof, str):
                return ""
            proofs[revision] = proof
        return proofs.get(sha, "")
    except (ValueError, RecursionError):
        return ""


def main():
    env = os.environ
    tier, sha = env["TIER"], env["GITHUB_SHA"]
    if (env["GITHUB_EVENT_NAME"] != "push" or env["GITHUB_REPOSITORY"] != REPO
            or not env["GITHUB_REF"].startswith("refs/heads/") or env["GITHUB_REF"] == "refs/heads/main"
            or tier not in TIERS):
        return
    receipt = for_tip(env.get("MAC_RECEIPT", ""), sha)
    trust = env.get("MAC_TRUST", "")
    policy = inputs("HEAD")
    if verified(receipt, trust, sha, policy):
        path = Path(env["RUNNER_TEMP"]) / f"relay-{tier}.json"
        path.write_text(json.dumps(dict(suite=tier, commit_sha=sha, status="VERIFIED",
                                        evidence_class="Signed operator Docker Desktop run",
                                        execution="reused", policy=policy, receipt=receipt, trust=trust)))
        print(f"Verified Mac signature for {tier} at {sha}")
        with open(env["GITHUB_OUTPUT"], "a") as output:
            print("reuse=true", file=output)


if __name__ == "__main__":
    main()
