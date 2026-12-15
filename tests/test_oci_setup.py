"""Exercise the hosted OCI join with disposable command stand-ins."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/prepare_oci_checks"


class OCISetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "output"
        self.output.touch()
        for file, body in {
            "docker": """
                [[ "$1" == build ]] || exit 0
                [[ "$4" == --iidfile ]]
                echo "$IMAGE" > "$5"
                for i in {1..100}; do
                    if [[ -e composing ]]; then touch joined; exit "$BUILD"; fi
                    sleep 0.02
                done
                exit 9
            """,
            ".venv/bin/python": """
                [[ "$*" == "-m scripts.test_compose_lifecycle" ]]
                touch composing
                for i in {1..100}; do
                    if [[ -e joined ]]; then exit "$COMPOSE"; fi
                    sleep 0.02
                done
                exit 10
            """,
        }.items():
            path = self.root / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('#!/bin/bash\nset -eu\n[[ "$DOCKER_HOST" == unix:///rootless ]]\n' + body)
            path.chmod(0o700)

    def prepare(self, build=0, compose=0, image="sha256:" + "a" * 64):
        result = subprocess.run(
            ["bash", SCRIPT], cwd=self.root, capture_output=True, text=True, timeout=8,
            env={"PATH": f"{self.root}:{os.defpath}", "RUNNER_TEMP": str(self.root),
                 "GITHUB_ENV": str(self.output), "RELAY_OCI_DOCKER_HOST": "unix:///rootless",
                 "BUILD": str(build), "COMPOSE": str(compose), "IMAGE": image},
        )
        self.assertTrue((self.root / "joined").exists(), result.stderr)
        self.assertFalse(list(self.root.glob("relay-image.*")))
        return result.returncode

    def test_join_exports_only_the_immutable_image(self):
        self.assertEqual(self.prepare(), 0)
        self.assertEqual(self.output.read_text(), "RELAY_EXECUTION_IMAGE=sha256:" + "a" * 64 + "\n")

    def test_failed_build_is_not_hidden(self):
        self.assertNotEqual(self.prepare(build=1), 0)
        self.assertFalse(self.output.read_text())

    def test_interrupted_compose_is_not_hidden(self):
        self.assertNotEqual(self.prepare(compose=143), 0)
        self.assertFalse(self.output.read_text())

    def test_invalid_image_blocks_export(self):
        self.assertNotEqual(self.prepare(image="latest"), 0)
        self.assertFalse(self.output.read_text())
