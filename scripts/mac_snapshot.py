"""Test a committed tree in an operator-provided offline Docker Desktop image."""

import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile


CHECKS = r"""
set -eu
umask 077
test "$(playwright-cli --version)" = 0.1.25
test -x "$RELAY_TEST_PG_BIN/initdb"
cd /tmp
cat > snapshot.pack
checkout() {
    export HOME="/tmp/$2"
    mkdir "$HOME"
    cd "$HOME"
    git init -q repo
    cd repo
    git index-pack --stdin < /tmp/snapshot.pack >/dev/null
    echo "$1" > .git/shallow
    git checkout --quiet --detach "$1"
    test "$(git rev-parse HEAD)" = "$1"
}
validate() {
    python -m scripts.validation_evidence "$1" --output "$HOME/$1.json"
}
(checkout "$1" offline; validate unit; validate integration) &
offline=$!
checkout "$1" browser
node --test tests/*.test.mjs
validate browser
wait "$offline"
"""


def volume_free_image(inspect, image):
    # Docker Desktop can omit the Volumes key entirely. Dot access then
    # raises a template error. A missing Config is still an invalid result.
    template = '{{.Id}} {{if .Config}}{{json (index .Config "Volumes")}}{{end}}'
    identity = inspect("image", "inspect", "--format", template, image)
    return identity in (f"{image} null", f"{image} {{}}")


def run(sha, image):
    if sys.platform != "darwin" or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Mac validation requires macOS and a full commit SHA")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Use the full local validation image ID")

    # Keep client proxy credentials and remote Docker contexts out of the run.
    socket = Path.home() / ".docker/run/docker.sock"
    with TemporaryDirectory() as config, TemporaryFile() as pack:
        docker = ["docker", "--config", config, "--host", f"unix://{socket}"]
        env = {"PATH": os.environ["PATH"], "HOME": str(Path.home())}

        def inspect(*args):
            return subprocess.check_output([*docker, *args], env=env, text=True, timeout=15).strip()

        if inspect("info", "--format", "{{.OperatingSystem}}") != "Docker Desktop":
            raise RuntimeError("Local Docker Desktop required")
        if not volume_free_image(inspect, image):
            raise RuntimeError("Expected a local image without declared volumes")

        # Only this commit and its tree. No history, archive substitutions or working files.
        git = ["git", "--no-replace-objects"]
        objects = subprocess.check_output([*git, "rev-list", "--no-walk", "--objects",
                                           "--no-object-names", sha], timeout=30)
        subprocess.run([*git, "pack-objects", "--stdout"], input=objects, stdout=pack, check=True, timeout=60)
        pack.seek(0)
        name = "relay-check-" + secrets.token_hex(12)
        try:
            subprocess.run([
                *docker, "run", "--name", name, "--rm", "--pull=never", "-i", "--init",
                "--network=none", "--user=65532:65532", "--read-only", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=3g",
                "--shm-size=512m", "--cpus=4", "--memory=6g", "--memory-swap=6g", "--pids-limit=768",
                "--entrypoint=timeout", image, "-k", "10s", "30m", "/bin/sh", "-c", CHECKS, "checks", sha,
            ], env=env, stdin=pack, check=True, timeout=1840)
        finally:
            subprocess.run([*docker, "rm", "-f", name], env=env, timeout=20,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
