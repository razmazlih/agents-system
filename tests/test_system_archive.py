"""Cold recovery boundaries for disposable service and evaluator state."""

from contextlib import closing, redirect_stderr
import io
from pathlib import Path
import os
import sqlite3
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution.app_runtime import CATALOG
from execution.broker import Broker, broker_lease
from execution.delivery import DeliveryService
from execution.engineering_revisions import EngineeringRevision, EngineeringRevisions
from execution.protocol import ExecutionError, digest
from execution.repository_adoption import _SCHEMA, _PENDING_SCHEMA
from memory.store import Store
from scripts import lab_archive, system_archive
from scripts.accept_system_restore import evaluator_rehearsal


class SystemRecoveryTests(unittest.TestCase):
    def setUp(self):
        if sys.platform != "linux":
            # Exercise portable archive logic using an explicit Linux mount-inventory fixture.
            # A separate test checks the actual unsupported-host CLI result without the fixture.
            self.enterContext(patch.object(system_archive, "HOST_PLATFORM", "linux"))
            self.enterContext(patch("scripts.system_archive.open", side_effect=lambda *_:
                                    io.BytesIO(b"11 5 8:1 / / rw - ext4 /dev/device rw\n")))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve(strict=True)
        self.data = self.root / "data"
        self.broker = self.root / "broker"
        self.data.mkdir(0o700)
        self.broker.mkdir(0o700)
        Store(self.data / "workbench.sqlite3").close()
        self.bundle = self.root / "backup"
        self.target = self.root / "restored"

    def backup(self):
        return system_archive.backup(self.data, self.broker, self.bundle)["manifest_sha256"]

    def test_tampered_content_digest_and_changed_modes_refuse_atomic_restore(self):
        cache = self.broker / "dependencies"
        cache.mkdir(0o700)
        source = cache / "fixture"
        source.write_bytes(b"offline wheel fixture")
        source.chmod(0o700)
        pin = self.backup()
        archived = self.bundle / "broker/dependencies/fixture"
        self.assertEqual(archived.stat().st_mode & 0o777, 0o700)
        archived.chmod(0o600)
        with self.assertRaises(ValueError):
            system_archive.verify(self.bundle, pin)
        archived.chmod(0o700)
        archived.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            system_archive.restore(self.bundle, self.target, pin)
        self.assertFalse(self.target.exists())
        self.assertEqual(source.read_bytes(), b"offline wheel fixture")

    def test_fresh_targets_links_and_cross_plane_paths(self):
        confidential = self.root / "independent"
        confidential.mkdir(0o700)
        (confidential / "lab.sqlite3").touch(mode=0o600)
        cache = self.broker / "dependencies"
        cache.symlink_to(confidential, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            self.backup()
        self.assertFalse(self.bundle.exists())
        cache.unlink()
        with self.assertRaises(ValueError):
            system_archive.backup(self.data, self.broker, confidential / "archive")
        pin = self.backup()
        with self.assertRaises(ValueError):
            system_archive.restore(self.bundle, self.data / "derived", pin)
        with self.assertRaises(ValueError):
            system_archive.restore(self.bundle, confidential / "new", pin)
        self.target.mkdir(0o700)
        (self.target / "owner.txt").write_text("keep me")
        with self.assertRaises(FileExistsError):
            system_archive.restore(self.bundle, self.target, pin)
        self.assertEqual((self.target / "owner.txt").read_text(), "keep me")

    def test_foreign_mount_below_service_rejected_even_on_same_filesystem(self):
        nested = self.data / "workspace/private records"
        escaped = str(nested).replace(" ", r"\040")
        mountinfo = f"11 5 8:1 / / rw - ext4 /dev/x rw\n12 11 8:1 /other {escaped} rw - ext4 /dev/x rw\n"
        with patch("scripts.system_archive.open", return_value=io.BytesIO(mountinfo.encode())):
            with self.assertRaisesRegex(ValueError, "nested mounts"):
                self.backup()
        self.assertFalse(self.bundle.exists())
        vault = str(self.data / "integration-credentials")
        with patch("scripts.system_archive.open", return_value=io.BytesIO(mountinfo.replace(escaped, vault).encode())):
            system_archive._no_nested_mounts(self.data, {"workspace", "workbench.sqlite3"})

    def test_copied_workbench_verified_again_before_publication(self):
        pin = self.backup()
        original = system_archive.archive.restore
        def replace_binding(bundle, target):
            manifest = original(bundle, target)
            return dict(manifest, schema=0)
        with patch.object(system_archive.archive, "restore", replace_binding), self.assertRaises(ValueError):
            system_archive.restore(self.bundle, self.target, pin)
        self.assertFalse(self.target.exists())

    def test_retains_immutable_delivery_with_workbench_state(self):
        history = EngineeringRevisions(self.broker)
        chat = "1" * 32
        sources = {"index.html": b"<h1>Stock</h1>"}
        release = EngineeringRevision(sources, sources, "index.html", None,
                                      {"browser": None, "cli": None, "build_outputs": []}, None)
        revision = history.retain("inventory", chat, release)
        pin = self.backup()
        system_archive.restore(self.bundle, self.target, pin)
        restored = EngineeringRevisions(self.target / "broker")
        self.assertEqual(restored.read("inventory", chat, revision), release)
        self.assertEqual(restored.database.stat().st_mode & 0o777, 0o600)

    def _service_fixture(self):
        history = EngineeringRevisions(self.broker)
        files = {"main.py": b"print('fixture')\n"}
        identity = ("inventory", "1" * 32)
        revision = history.retain(*identity, EngineeringRevision(
            files, files, None, None, {"build_outputs": []}, None))
        return history, (*identity, revision)

    def test_preserves_port_and_checkpoint_but_never_transfers_a_service_lease(self):
        history, keys = self._service_fixture()
        port = self.broker / "preview-port"
        with patch("execution.delivery._Listener") as listener:
            listener.return_value.server_port = 41234
            DeliveryService(port_file=port)._start_listener()
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE items(value TEXT)")
            checkpoint = db.serialize()
        lease = history.claim_service(*keys)
        try:
            history.save_service_state(*keys, checkpoint)
            with self.assertRaisesRegex(RuntimeError, "live private service"):
                self.backup()
            self.assertFalse(self.bundle.exists())
        finally:
            os.close(lease)
        pin = self.backup()
        self.assertEqual(system_archive.restore(self.bundle, self.target, pin)["services"], "stopped")
        self.assertEqual(len(list(self.broker.glob("service-lease-*"))), 1)
        self.assertEqual(port.read_bytes(), b"41234\n")
        for broker in (self.bundle / "broker", self.target / "broker"):
            self.assertEqual(list(broker.glob("service-lease-*")), [])
            self.assertEqual((broker / port.name).read_bytes(), port.read_bytes())
            self.assertEqual((broker / port.name).stat().st_mode & 0o777, 0o600)
        restored = EngineeringRevisions(self.target / "broker")
        self.assertEqual(restored.read_service_state(*keys), checkpoint)
        os.close(restored.claim_service(*keys))
        with patch("execution.delivery._Listener") as listener:
            reopened = DeliveryService(port_file=self.target / "broker" / port.name)
            reopened._start_listener()
            listener.assert_called_once_with(reopened, 41234)

    def test_cold_recovery_excludes_even_a_first_deferred_service_claim(self):
        history, keys = self._service_fixture()
        with broker_lease(self.broker, offline=True):
            with self.assertRaisesRegex(ExecutionError, "cold recovery"):
                os.close(history.claim_service(*keys))
            self.assertFalse(list(self.broker.glob("service-lease-*")))
        with broker_lease(self.broker):
            lease = history.claim_service(*keys)
            try:
                with self.assertRaisesRegex(ExecutionError, "already has a live service"):
                    os.close(history.claim_service(*keys))
            finally:
                os.close(lease)
            with self.assertRaisesRegex(RuntimeError, "storage is in use"):
                self.backup()

    def test_refuses_malformed_ports_and_unrecognized_or_nonempty_leases(self):
        history, keys = self._service_fixture()
        os.close(history.claim_service(*keys))
        lease = next(self.broker.glob("service-lease-*"))
        for name, values in (
            ("preview-port", (b"", b"0\n", b"01\n", b"65536\n", b"42", b"42\nextra")),
            ("service-lease-" + "f" * 64, (b"",)),
            (lease.name + ".tmp", (b"",)),
            (lease.name, (b"data",)),
        ):
            for content in values:
                with self.subTest(name=name, content=content):
                    path = self.broker / name
                    path.touch(mode=0o600)
                    path.write_bytes(content)
                    with self.assertRaises(ValueError):
                        self.backup()
                    self.assertFalse(self.bundle.exists())
                    path.unlink()

    def test_rejects_special_linked_or_nonprivate_broker_markers(self):
        history, keys = self._service_fixture()
        os.close(history.claim_service(*keys))
        lease = next(self.broker.glob("service-lease-*"))
        lease.unlink()
        for path, content in ((self.broker / "preview-port", b"41234\n"), (lease, b"")):
            original = self.root / path.name
            original.touch(mode=0o600)
            original.write_bytes(content)
            for kind in ("symlink", "hardlink", "fifo", "mode"):
                with self.subTest(marker=path.name, kind=kind):
                    if kind == "symlink":
                        path.symlink_to(original)
                    elif kind == "hardlink":
                        os.link(original, path)
                    elif kind == "fifo":
                        os.mkfifo(path, 0o600)
                    else:
                        path.touch(mode=0o700)
                        path.write_bytes(content)
                    with self.assertRaises((ValueError, OSError)):
                        self.backup()
                    self.assertFalse(self.bundle.exists())
                    self.assertEqual(original.read_bytes(), content)
                    path.unlink()

    def test_rejects_foreign_owner_and_marker_replacement_during_backup(self):
        port = self.broker / "preview-port"
        port.touch(mode=0o600)
        port.write_bytes(b"41234\n")
        read_markers = system_archive._broker_markers
        with patch("scripts.system_archive.os.getuid", return_value=os.getuid() + 1):
            with self.assertRaisesRegex(PermissionError, "private owner"):
                read_markers(self.broker, self.root)

        def replace_port(source, target):
            markers = read_markers(source, target)
            replacement = self.root / "replacement"
            replacement.touch(mode=0o600)
            replacement.write_bytes(b"41235\n")
            replacement.replace(port)
            return markers

        with patch.object(system_archive, "_broker_markers", replace_port):
            with self.assertRaisesRegex(ValueError, "marker changed"):
                self.backup()
        self.assertFalse(self.bundle.exists())

    def test_orphan_session_refuses_backup_and_pending_review_is_not_transferred(self):
        apps = self.broker / "applications"
        apps.mkdir(0o700)
        catalog = apps / "catalog.sqlite"
        catalog.touch(0o600)
        with closing(sqlite3.connect(catalog)) as db, db:
            db.executescript(CATALOG)
            db.execute("INSERT INTO sessions VALUES ('p','g','r','o',1,'i',1,1,'synthetic-preview','pw',1)")
        with self.assertRaisesRegex(RuntimeError, "reconcile"):
            self.backup()
        self.assertFalse(self.bundle.exists())
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("DELETE FROM sessions")
            db.execute("INSERT INTO candidates VALUES ('p','b','r','synthetic-review','{}',1)")
        project = self.broker / "projects" / ("a" * 64)
        project.mkdir(mode=0o700, parents=True)
        journal = project / "repository-adoption.sqlite3"
        journal.touch(0o600)
        with closing(sqlite3.connect(journal)) as db, db:
            db.execute(_SCHEMA)
            db.execute(_PENDING_SCHEMA)
            db.execute("INSERT INTO verification VALUES ('id','b','c','f','t','synthetic-edit',1)")
        pin = self.backup()
        system_archive.restore(self.bundle, self.target, pin)
        copied = self.target / "broker/applications/catalog.sqlite"
        self.assertNotIn(b"synthetic-preview", copied.read_bytes())
        self.assertNotIn(b"synthetic-review", copied.read_bytes())
        with closing(sqlite3.connect(self.target / "broker/projects" / project.name / journal.name)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM verification").fetchone()[0], 0)
        with closing(sqlite3.connect(journal)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM verification").fetchone()[0], 1)

    def test_links_inside_project_and_unrecognized_broker_storage_refused(self):
        cache = self.broker / "development-dependencies"
        cache.mkdir(0o700)
        link = cache / "wheel"
        os.link(self.data / "workbench.sqlite3", link)
        with self.assertRaises(ValueError):
            self.backup()
        link.unlink()
        link.symlink_to(self.data / "workbench.sqlite3")
        with self.assertRaises((ValueError, OSError)):
            self.backup()
        link.unlink()
        (self.broker / ".env").touch()
        with self.assertRaises(ValueError):
            self.backup()
        self.assertFalse(self.bundle.exists())

    @unittest.skipUnless(shutil.which("git"), "requires local Git")
    def test_checkout_recovery_rebinds_independent_mirror_and_removes_pending_proofs(self):
        from types import SimpleNamespace

        repo = self.root / "seed"
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@localhost",
                                           *args], cwd=repo, stderr=subprocess.DEVNULL).decode().strip()
        git("init", "--quiet", "--initial-branch=main")
        (repo / "price.py").write_text("def price():\n    return 1\n")
        (repo / "test_price.py").write_text("import unittest\nfrom price import price\n"
            "class Price(unittest.TestCase):\n    def test_price(self):\n        self.assertEqual(price(), 2)\n")
        git("add", "--all")
        git("commit", "-qm", "fixture")
        commit = git("rev-parse", "HEAD")
        catalog = self.root / "catalog"
        mirror = catalog / "project/code.git"
        mirror.parent.mkdir(parents=True)
        git("clone", "--quiet", "--bare", "--no-local", ".", str(mirror))
        backup = self.root / "source.bundle"
        git("--git-dir", str(mirror), "bundle", "create", str(backup), "refs/heads/main")
        def sandbox_job(_files, _argv, *, batches, **kwargs):
            list(batches)
            return SimpleNamespace(stdout="", stderr="-" * 70 + "\nRan 1 test in 0.001s\n\nOK\n",
                                   exit_code=0, duration_ms=1)
        sandbox = SimpleNamespace(run_checkout=sandbox_job)
        live = Broker(self.broker, sandbox, None, repository_catalog=catalog)
        def call(op, args):
            return live.dispatch("project", op, args)
        source = {"commit": commit, "source": "code"}
        call("checkout.attach", source)
        call("checkout.materialize", {"commit": commit, "paths": ["price.py", "test_price.py"]})
        def prepare(old, new):
            base = call("repository.inspect", {})["base"]
            return call("repository.verify", {"base": base, "editable_paths": ["price.py"],
                "edits": [{"path": "price.py", "search": old, "replacement": new}]})["adoption"]
        adopted = prepare("return 1", "return 2")
        call("repository.adopt", adopted)
        pending = prepare("return 2", "return 2 + 0")
        pin = self.backup()
        system_archive.restore(self.bundle, self.target, pin)
        restored_catalog = self.root / "restored-catalog"
        restored = Broker(self.target / "broker", sandbox, None, repository_catalog=restored_catalog)
        # The broker archive contains the index and projection; its source mirror is independent.
        with self.assertRaises(ExecutionError):
            restored.dispatch("project", "checkout.attach", source)
        target_mirror = restored_catalog / "project/code.git"
        target_mirror.parent.mkdir(parents=True)
        git("clone", "--quiet", "--bare", str(backup), str(target_mirror))
        resumed = restored.dispatch("project", "checkout.attach", source)
        self.assertTrue(resumed["materialized"])
        self.assertEqual(restored.dispatch("project", "repository.inspect", {})["base"], adopted["candidate_revision"])
        exported = restored.dispatch("project", "checkout.export_adopted", {"commit": commit, **adopted})
        self.assertEqual(exported["files"][0]["content"], "def price():\n    return 2\n")
        with self.assertRaises(ExecutionError):
            restored.dispatch("project", "repository.adopt", pending)
        index = self.target / "broker/projects" / digest(b"project") / "checkout.sqlite3"
        with closing(sqlite3.connect(index)) as db:
            self.assertEqual(db.execute("SELECT candidate_id FROM full_checks").fetchall(), [(adopted["candidate_id"],)])

    def test_independent_lab_history_and_recovery_quarantine(self):
        self.assertEqual(evaluator_rehearsal(self.root)["held_requests"], 1)
        with self.assertRaises(ValueError):
            lab_archive.restore(self.root / "protected-bundle", self.data / "lab", "0" * 64)


class ArchivePlatformTests(unittest.TestCase):
    def test_combined_and_evaluator_clis_deny_unavailable_mount_inventory(self):
        for platform, raw in (("darwin", b""), ("linux", b""), ("linux", b"malformed mount line")):
            for cli in (system_archive.main, lab_archive.main):
                with self.subTest(platform=platform, cli=cli.__module__, inventory=raw):
                    error = io.StringIO()
                    with (patch.object(system_archive, "HOST_PLATFORM", platform),
                          patch("scripts.system_archive.open", return_value=io.BytesIO(raw)),
                          redirect_stderr(error), self.assertRaises(SystemExit) as stopped):
                        cli(["verify", "/unopened-source", "--manifest-sha256", "a" * 64])
                    self.assertEqual(stopped.exception.code, 2)
                    self.assertIn("require Linux with a readable /proc/self/mountinfo", error.getvalue())
        with (patch.object(system_archive, "HOST_PLATFORM", "linux"),
              patch("scripts.system_archive.open", side_effect=FileNotFoundError),
              self.assertRaisesRegex(system_archive.ArchivePlatformError, "require Linux")):
            system_archive._mount_points()
