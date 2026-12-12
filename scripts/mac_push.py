"""Install and run independent local hooks in one Apple Silicon checkout."""

import fcntl
import hashlib
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import mac_receipt
import mac_snapshot


def publish(name, value):
    subprocess.run(["gh", "variable", "set", "RELAY_MAC_" + name, "--repo", mac_receipt.REPO,
                    "--body", value], check=True, timeout=30)


def inputs(sha):
    # Bind the installed runner and dependency locks to the revision it can test.
    paths = ["requirements.txt", "requirements-postgres.txt", "infrastructure/pip-bootstrap.txt",
             "tests/browser/package.json", "tests/browser/package-lock.json",
             "infrastructure/MacChecks.Dockerfile", "infrastructure/MacChecks.Dockerfile.dockerignore",
             "scripts/mac_push.py", "scripts/mac_snapshot.py", "scripts/mac_receipt.py"]
    tree = subprocess.check_output(["git", "--no-replace-objects", "ls-tree", sha, "--", *paths])
    return hashlib.sha256(tree).hexdigest()


def install(image):
    import commit_checks

    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        sys.exit("Expected a full local Docker image ID")
    if subprocess.run(["git", "config", "--get", "core.hooksPath"]).returncode == 0:
        sys.exit("Existing custom hooks directory preserved")
    hooks = Path(subprocess.check_output(["git", "rev-parse", "--git-path", "hooks"], text=True).strip()).resolve()
    state = hooks.parent / "relay-mac"
    state.mkdir(mode=0o700, exist_ok=True)
    hooks.mkdir(exist_ok=True)
    commands = {}
    for name in ("pre-push", "post-commit", "post-merge"):
        path = hooks / name
        command = shlex.join([sys.executable, "-I", str(state / "mac_push.py"), name])
        commands[path] = f'#!/bin/sh\nexec {command} "$@"\n'
        permitted = [commands[path]]
        if name != "pre-push":
            permitted.append(commit_checks.HOOK)
        if path.is_symlink() or (path.exists() and path.read_text() not in permitted):
            sys.exit(f"Existing hook preserved at {path}")
    key = state / "signing"
    if not key.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    public = subprocess.check_output(["ssh-keygen", "-y", "-f", str(key)], text=True)
    trust = image + " " + " ".join(public.split()[:2])
    publish("TRUST", trust)
    (state / "trust").write_text(trust)
    (state / "inputs").write_text(inputs("HEAD"))
    for module in ("mac_push.py", "mac_snapshot.py", "mac_receipt.py"):
        shutil.copyfile(ROOT / module, state / module)
    for path, content in commands.items():
        path.write_text(content)
        path.chmod(0o700)
    print(f"Enabled Relay pre-push checks. Background output: {state / 'checks.log'}")


def validate(sha):
    if inputs(sha) != (ROOT / "inputs").read_text():
        print("Validation inputs changed. Using hosted checks. Rebuild with ./scripts/enable-mac-checks.")
        return None
    trust = (ROOT / "trust").read_text()
    image = trust.split()[0]
    cache = ROOT / (sha + ".receipt")
    with (ROOT / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if cache.is_file():
            receipt = cache.read_text()
            if mac_receipt.verified(receipt, trust, sha):
                return receipt
        print(f"Validating {sha} on Docker Desktop", flush=True)
        mac_snapshot.run(sha, image)
        receipt = mac_receipt.sign(ROOT / "signing", sha, image)
        cache.write_text(receipt)
        return receipt


def push(remote, lines):
    if remote.removesuffix(".git") not in {f"https://github.com/{mac_receipt.REPO}",
                                           f"git@github.com:{mac_receipt.REPO}",
                                           f"ssh://git@github.com/{mac_receipt.REPO}"}:
        return
    tips = set()
    for line in lines:
        _, sha, ref, _ = line.split()
        if ref.startswith("refs/heads/") and sha != "0" * 40:
            tips.add(sha)
    for sha in sorted(tips):
        receipt = validate(sha)
        if receipt is None:
            continue
        try:
            publish("RECEIPT", receipt)
        except (OSError, subprocess.SubprocessError):
            print("Could not publish validation. Hosted checks remain enabled.", file=sys.stderr)


def main():
    if sys.platform != "darwin" or platform.machine() != "arm64":
        sys.exit("Mac push checks require Apple Silicon")
    action = sys.argv[1]
    if action == "install":
        install(sys.argv[2])
    elif action == "pre-push":
        push(sys.argv[3], sys.stdin)
    elif action == "check":
        validate(sys.argv[2])
    elif action in ("post-commit", "post-merge"):
        if action == "post-merge" and sys.argv[2:] == ["1"]:
            return
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        with (ROOT / "checks.log").open("w") as log:
            subprocess.Popen([sys.executable, "-I", __file__, "check", sha], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log)


if __name__ == "__main__":
    main()
