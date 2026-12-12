"""Short-lived operator attestations for an exact push to Relay."""

import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

REPO = "razmazlih/agents-system"
TIERS = ("unit", "integration", "browser")
NAMESPACE = "relay-mac-checks-v1"


def message(sha, image, timestamp):
    return json.dumps(dict(repository=REPO, commit_sha=sha, image=image, passed=TIERS,
                           timestamp=timestamp, version=1), sort_keys=True).encode()


def sign(key, sha, image):
    stamp = int(time.time())
    signature = subprocess.check_output(
        ["ssh-keygen", "-Y", "sign", "-q", "-n", NAMESPACE, "-f", str(key)],
        input=message(sha, image, stamp), timeout=15)
    return f"{stamp}:" + base64.b64encode(signature).decode()


def verified(receipt, trust, sha):
    try:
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
                 "-I", "operator", "-s", path], input=message(sha, image, int(stamp)),
                capture_output=True, timeout=10)
            return result.returncode == 0
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def main():
    env = os.environ
    tier, sha = env["TIER"], env["GITHUB_SHA"]
    if (env["GITHUB_EVENT_NAME"] != "push" or env["GITHUB_REPOSITORY"] != REPO
            or not env["GITHUB_REF"].startswith("refs/heads/") or tier not in TIERS):
        return
    receipt, trust = env.get("MAC_RECEIPT", ""), env.get("MAC_TRUST", "")
    if verified(receipt, trust, sha):
        path = Path(env["RUNNER_TEMP"]) / f"relay-{tier}.json"
        path.write_text(json.dumps(dict(suite=tier, commit_sha=sha, status="VERIFIED",
                                        evidence_class="Signed operator Docker Desktop run",
                                        receipt=receipt, trust=trust)))
        print(f"Verified Mac signature for {tier} at {sha}")
        with open(env["GITHUB_OUTPUT"], "a") as output:
            print("reuse=true", file=output)


if __name__ == "__main__":
    main()
