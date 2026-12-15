from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts import commit_checks, validation_evidence


class LocalCommitChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "work tree"
        self.root.mkdir()
        self.env = {**validation_evidence.gate_environment(), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull, "HOME": temporary.name}
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@localhost")
        scripts = self.root / "scripts"
        scripts.mkdir()
        for module in (commit_checks, validation_evidence):
            shutil.copy(module.__file__, scripts)
        (scripts / "__init__.py").touch()
        shutil.copytree(Path(validation_evidence.__file__).parent / "regression", scripts / "regression",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (scripts / "test_offline.py").write_text(
            "from pathlib import Path\nimport os, subprocess, sys, unittest\n"
            "class Snapshot(unittest.TestCase):\n"
            "    def test_committed_tree(self):\n"
            "        assert sys.argv[1:] in (['unit'], ['integration', '--with-postgres'])\n"
            "        assert 'ADMIN_TOKEN' not in os.environ\n"
            "        assert not Path('untracked').exists()\n"
            "        assert Path('content').read_text() == 'committed'\n"
            # A hard-linked clone depends on a shared filesystem. Check the loose
            # fixture blob even on hosts where the two temp dirs use one device.
            "        blob = subprocess.check_output(['git', 'rev-parse', 'HEAD:content'], text=True).strip()\n"
            "        obj = Path('.git/objects') / blob[:2] / blob[2:]\n"
            f"        assert not obj.exists() or not obj.samefile(Path({str(self.root)!r}) / obj)\n"
            "    def id(self): return 'tests.test_snapshot.Snapshot.test_' + self.tier\n"
            "def cases(suite): return iter(suite)\n"
            "def discover_lanes():\n"
            "    lanes = {}\n"
            "    for tier in ('unit', 'integration'):\n"
            "        case = Snapshot('test_committed_tree')\n"
            "        case.tier = tier\n"
            "        lanes[tier] = unittest.TestSuite([case])\n"
            "    return lanes\n"
            "if __name__ == '__main__':\n"
            "    from scripts.regression.verification import run_offline\n"
            "    tier = sys.argv[1]\n"
            "    result = run_offline(discover_lanes()[tier], tier)\n"
            "    sys.exit(int(not result.wasSuccessful()))\n"
        )
        (self.root / "content").write_text("committed")
        (self.root / "message").touch()
        (self.root / ".gitignore").write_text("__pycache__/\n")
        self.git("add", "scripts", "content", "message", ".gitignore")
        self.git("commit", "-qm", "initial")
        bin_dir = self.root / ".venv/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "python").symlink_to(sys.executable)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True).stdout

    def install(self):
        return subprocess.check_output([sys.executable, "-m", "scripts.commit_checks", "--install"],
                                       cwd=self.root, env=self.env, text=True)

    def test_partial_commit_checks_exact_tree_and_reports_a_broken_revision(self):
        self.install()
        self.install()
        # git commit --only supplies a temporary index. Also leave a different
        # staged version, an untracked file and a service credential in the caller.
        self.env["ADMIN_TOKEN"] = "synthetic-fixture"
        (self.root / "scripts/commit_checks.py").unlink()
        (self.root / "scripts/validation_evidence.py").write_text("raise RuntimeError()")
        (self.root / "content").write_text("broken")
        self.git("add", "content")
        (self.root / "untracked").touch()
        (self.root / "message").write_text("selected")
        output = self.git("commit", "-qm", "selected", "--only", "message")
        self.assertIn(self.git("rev-parse", "HEAD").strip(), output)
        self.assertIn("unit VERIFIED", output)
        if sys.platform.startswith("linux"):
            self.assertIn("integration VERIFIED", output)
        self.assertEqual(self.git("diff", "--cached", "--name-only").strip(), "content")
        self.assertTrue((self.root / "untracked").exists())
        output = self.git("commit", "-qm", "include the broken change")
        self.assertIn("FAILED for " + self.git("rev-parse", "HEAD").strip(), output)
        self.assertNotIn("VERIFIED", output)

    def test_merge_commit_also_runs_checks(self):
        self.git("switch", "-qc", "topic")
        (self.root / "message").write_text("topic")
        self.git("commit", "-qam", "topic")
        self.git("switch", "-q", "-")
        self.install()
        output = self.git("merge", "--no-ff", "-m", "merge topic", "topic")
        self.assertIn("unit VERIFIED for " + self.git("rev-parse", "HEAD").strip(), output)

    def test_install_preserves_existing_hook_and_custom_directory(self):
        hook = self.root / ".git/hooks/post-commit"
        hook.write_text("# operator hook\n")
        self.assertIn("Existing post-commit hook preserved", self.install())
        self.assertEqual(hook.read_text(), "# operator hook\n")
        hook.unlink()
        self.git("config", "core.hooksPath", "team-hooks")
        self.assertIn("Custom Git hooks directory", self.install())
        self.assertFalse(hook.exists())
        self.assertFalse((self.root / "team-hooks").exists())

    def test_mac_identity_uses_the_committed_policy_including_new_tests(self):
        from scripts import mac_receipt

        with chdir(self.root):
            policy = mac_receipt.inputs("HEAD")
            (self.root / "content").write_text("application-only change")
            self.git("commit", "-qam", "application")
            self.assertEqual(policy, mac_receipt.inputs("HEAD"))
            for name in ("tests/test_new.py", "scripts/regression/rules.py", "requirements.txt",
                         ".github/workflows/checks.yml", "lab/grader.py"):
                path = self.root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("changed")
                self.assertEqual(policy, mac_receipt.inputs("HEAD"))
                self.git("add", name)
                self.git("commit", "-qm", "policy")
                changed = mac_receipt.inputs("HEAD")
                self.assertNotEqual(policy, changed, name)
                policy = changed


class MacPushChecks(unittest.TestCase):
    def test_desktop_omitted_volumes_still_requires_image_identity_and_valid_config(self):
        from scripts.mac_snapshot import volume_free_image

        image = "sha256:" + "d" * 64
        for data, allowed in ((image + " null", True), (image + " {}", True), (image, False),
                              (image + ' {"/mnt":{}}', False), (image + " false", False),
                              ("sha256:" + "e" * 64 + " null", False)):
            with self.subTest(data=data):
                self.assertEqual(volume_free_image(lambda *args: data, image), allowed)

    def test_signed_result_is_bound_to_commit_image_expiry_and_operator(self):
        from scripts import mac_receipt as receipt
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            sha, image = "a" * 40, "sha256:" + "b" * 64
            trust = image + " " + " ".join(key.with_suffix(".pub").read_text().split()[:2])
            policy = "e" * 64
            signed = receipt.sign(key, sha, image, policy)
            self.assertTrue(receipt.verified(signed, trust, sha, policy))
            self.assertFalse(receipt.verified(signed, trust, "c" * 40, policy))
            self.assertFalse(receipt.verified(signed, trust, sha, "a" * 64))
            self.assertFalse(receipt.verified(signed, trust.replace(image, "sha256:" + "c" * 64), sha, policy))
            self.assertFalse(receipt.verified(signed, trust + "\nother", sha, policy))
            self.assertFalse(receipt.verified(signed[:-5], trust, sha, policy))
            for offset in (-1, 3601):
                with patch("time.time", return_value=int(signed.split(":")[0]) + offset):
                    self.assertFalse(receipt.verified(signed, trust, sha, policy))

            # The bundle is only a lookup aid. A signed result for another revision
            # cannot be relabelled or override a duplicate.
            other = "c" * 40
            batch = json.dumps([[other, signed], [sha, signed]])
            self.assertTrue(receipt.verified(receipt.for_tip(batch, sha), trust, sha, policy))
            self.assertFalse(receipt.verified(receipt.for_tip(batch, other), trust, other, policy))
            for value in ("[bad", "[null]", json.dumps([[sha, signed], [sha, signed]])):
                self.assertFalse(receipt.for_tip(value, sha))

    def test_mac_gate_reuses_success_and_never_publishes_failed_checks(self):
        from scripts import mac_push as hook
        from unittest.mock import patch

        sha = "a" * 40
        remote = "git@github.com:razmazlih/agents-system.git"
        branch = f"HEAD {sha} refs/heads/main {'0' * 40}"
        with tempfile.TemporaryDirectory() as tmp, patch.object(hook, "ROOT", Path(tmp)), \
                patch.object(hook.mac_snapshot, "run") as run, patch.object(hook, "publish") as publish, \
                patch.object(hook.mac_receipt, "sign", return_value="signed"), \
                patch.object(hook.mac_receipt, "verified", return_value=True):
            (Path(tmp) / "inputs").write_text("fixture")
            mock_inputs = patch.object(hook, "inputs", return_value="fixture")
            installed = self.enterContext(mock_inputs)
            (Path(tmp) / "trust").write_text("image key")
            hook.push(remote, [branch.replace(sha, "0" * 40)])
            hook.push("other", [branch])
            run.assert_not_called()
            run.side_effect = RuntimeError("failed")
            with self.assertRaises(RuntimeError):
                hook.push(remote, [branch])
            publish.assert_not_called()
            run.side_effect = None
            hook.validate(sha)
            hook.push(remote, [branch])
            self.assertEqual(run.call_count, 2)
            publish.assert_called_once_with("RECEIPT", "signed")
            second = "b" * 40
            hook.push(remote, [branch, branch.replace(sha, second)])
            self.assertEqual(json.loads(publish.call_args.args[1]), [[sha, "signed"], [second, "signed"]])
            installed.return_value = "new policy"
            hook.push(remote, [branch])
            self.assertEqual(publish.call_count, 2)
            self.assertEqual(run.call_count, 3)

    def test_mac_only_reuses_the_three_signed_push_tiers(self):
        from scripts import mac_receipt
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp, patch.object(mac_receipt, "verified", return_value=True), \
                patch.object(mac_receipt, "inputs", return_value="e" * 64):
            output = Path(tmp) / "out"
            env = dict(GITHUB_REPOSITORY=mac_receipt.REPO, GITHUB_SHA="a" * 40, GITHUB_OUTPUT=str(output),
                       GITHUB_REF="refs/heads/dev", RUNNER_TEMP=tmp)
            for event, tier in (("pull_request", "unit"), ("push", "oci"), ("push", "container"),
                                ("workflow_dispatch", "browser")):
                with patch.dict(os.environ, **env, GITHUB_EVENT_NAME=event, TIER=tier):
                    mac_receipt.main()
                self.assertFalse(output.exists())
            with patch.dict(os.environ, **(env | {"GITHUB_REF": "refs/heads/main"}), GITHUB_EVENT_NAME="push", TIER="unit"):
                mac_receipt.main()
            self.assertFalse(output.exists())
            for tier in mac_receipt.TIERS:
                with patch.dict(os.environ, **env, GITHUB_EVENT_NAME="push", TIER=tier):
                    mac_receipt.main()
                receipt = json.loads((Path(tmp) / f"relay-{tier}.json").read_text())
                self.assertEqual(receipt["execution"], "reused")
            self.assertEqual(output.read_text().splitlines(), ["reuse=true"] * 3)
