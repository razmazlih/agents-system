"""Transport, least-privilege knowledge reads and historical archive recovery."""

import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from backend.shared_knowledge import SharedKnowledge
from memory.postgres import KnowledgeDatabase, SharedDatabaseError, connection_options
from memory.service import MemoryService
from memory.store import Store
from scripts.shared_archive import backup, restore


def disposable_dsn(variable, name):
    value = os.environ.get(variable, "")
    address = urlsplit(value)
    if address.hostname in {"127.0.0.1", "::1"} and address.path == "/" + name:
        return value
    if value:
        raise ValueError("Shared storage tests require disposable loopback databases")


DSN = disposable_dsn("RELAY_SHARED_TEST_DSN", "relay_shared_test")
TARGET = disposable_dsn("RELAY_SHARED_RESTORE_TEST_DSN", "relay_shared_restore_test")
ENV = {"RELAY_CLUSTER_LOCAL_DEV": "1", "RELAY_CLUSTER_PG_BIN": os.environ.get("RELAY_TEST_PG_BIN", "")}


class ConnectionPolicyTests(unittest.TestCase):
    def test_provider_identity_and_url_policy(self):
        options = connection_options("postgresql://sample@pg.example.org/shared?sslmode=require", {})
        self.assertEqual(options["sslmode"], "verify-full")
        self.assertEqual(options["ssl_min_protocol_version"], "TLSv1.2")
        offline = connection_options("postgres://test@127.0.0.1/db", {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        self.assertEqual(offline["sslmode"], "disable")
        explicit = connection_options("postgres://test@127.0.0.1/db?sslmode=verify-full", {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        self.assertEqual(explicit["sslmode"], "verify-full")
        for dsn in ("postgres://test@pg.example.org/db?sslmode=disable",
                    "postgres://test@pg.example.org/db?host=127.0.0.1",
                    "postgres://test@pg.example.org/db?options=modified",
                    "postgres://test@pg.example.org,127.0.0.1/db",
                    "postgres://test@pg.example.org:0/db",
                    "postgres://test@pg.example.org/db#fragment"):
            with self.subTest(dsn=dsn), self.assertRaisesRegex(SharedDatabaseError, "invalid_configuration"):
                connection_options(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})

    def test_render_private_requires_matching_profile_and_uses_tls(self):
        dsn = "postgresql://sample@dpg-synthetic-a/workbench"
        env = {"RELAY_CLUSTER_DB_TRANSPORT": "render-private",
               "RELAY_CLUSTER_EXPECTED_DB_HOST": "dpg-synthetic-a", "RELAY_CLUSTER_EXPECTED_DB_NAME": "workbench"}
        self.assertEqual(connection_options(dsn, env)["sslmode"], "require")
        self.assertEqual(connection_options(dsn, {})["sslmode"], "verify-full")
        for url in (dsn + "?sslmode=disable", dsn.replace("workbench", "another"),
                    dsn.replace("dpg-synthetic-a", "dpg-synthetic-a.example.org")):
            with self.assertRaisesRegex(SharedDatabaseError, "invalid_configuration"):
                connection_options(url, env)

    def test_single_machine_shared_database_stays_optional_and_redacts_bad_config(self):
        self.assertEqual(SharedKnowledge.from_env({}).status()["state"], "disabled")
        missing = SharedKnowledge.from_env({"RELAY_SHARED_KNOWLEDGE_PROJECTS": "fixture"})
        self.assertEqual(missing.status()["code"], "database_url_missing")
        self.assertEqual(missing.lookup("foreign", "shared knowledge"), ([], None))
        invalid = SharedKnowledge.from_env({"DATABASE_URL": "secret-invalid-database-url"})
        self.assertEqual(invalid.status()["code"], "invalid_configuration")
        self.assertNotIn("secret", str(invalid.status()))
        scope = SharedKnowledge.from_env({"RELAY_SHARED_KNOWLEDGE_PROJECTS": "fixture,bad scope"})
        self.assertEqual(scope.status()["code"], "invalid_project_scope")
        self.assertFalse(scope.includes("fixture"))


@unittest.skipUnless(DSN, "requires disposable PostgreSQL from scripts.postgres_test_database")
class SharedPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        cls.owner = psycopg.connect(DSN, sslmode="disable", autocommit=True)
        cls.addClassCleanup(cls.owner.close)
        cls.owner.execute("""
            CREATE SCHEMA relay_cluster;
            CREATE TABLE relay_cluster.schema_version (version integer PRIMARY KEY);
            INSERT INTO relay_cluster.schema_version VALUES (10);
            CREATE TABLE relay_cluster.knowledge (
                project text, id text, version integer, body jsonb, updated_at timestamptz DEFAULT now(),
                PRIMARY KEY (project, id)
            );
            CREATE TABLE relay_cluster.learning_experiments (
                id text PRIMARY KEY, project text NOT NULL, model text, area text, reason text, state text,
                created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
                plan jsonb, metrics jsonb
            );
            CREATE TABLE relay_cluster.tasks (
                id text PRIMARY KEY, status text, lease_hash text, lease_until timestamptz, error text,
                updated_at timestamptz
            );
            CREATE TABLE relay_cluster.workers (id text PRIMARY KEY, active boolean, last_seen timestamptz,
                                               credential_hash text NOT NULL);
            CREATE TABLE relay_cluster.cluster_members (revoked_at timestamptz);
            CREATE TABLE relay_cluster.cluster_invitations (revoked_at timestamptz);
            CREATE TABLE relay_cluster.control_users (credential_hash text);
            CREATE TABLE relay_cluster.personal_learning_controllers (running boolean);
            CREATE TABLE relay_cluster.learning_policies (enabled boolean, generation int);
            CREATE TABLE relay_cluster.learning_runtime_policies (state text);
            CREATE TABLE relay_cluster.audit (action text NOT NULL);
        """)

    def setUp(self):
        self.project = "shared-" + uuid4().hex[:12]
        self.foreign = "foreign-" + uuid4().hex[:12]
        for project, item, verification, word in (
            (self.project, "lesson", "verified", "QUARTZ"),
            (self.project, "unverified", "unverified", "RUBY"),
            (self.foreign, "foreign-lesson", "verified", "DIAMOND"),
        ):
            record = {"kind": "lesson", "verification": verification, "title": "Validation",
                      "body": f"Checkpoint codename {word}.", "scope": "One cohort and revision",
                      "provenance": {"source": "lab-lesson", "source_id": "1"*32, "digest": "a"*64,
                                     "observed_at": "2026-12-01T12:00:00Z", "revision": "b"*40}}
            self.owner.execute("INSERT INTO relay_cluster.knowledge(project,id,version,body) VALUES (%s,%s,1,%s)",
                               (project, item, json.dumps(record)))

    def test_local_chat_uses_only_authorized_verified_current_shared_evidence(self):
        from psycopg import sql

        name = "relay_reader_" + uuid4().hex[:16]
        role, password = sql.Identifier(name), uuid4().hex
        dsn = urlsplit(DSN)
        user_dsn = urlunsplit(dsn._replace(netloc=f"{name}:{password}@{dsn.hostname}:{dsn.port}"))
        with self.owner.transaction():
            self.owner.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
            self.owner.execute(sql.SQL("GRANT USAGE ON SCHEMA relay_cluster TO {}").format(role))
            self.owner.execute(sql.SQL("GRANT SELECT ON relay_cluster.schema_version TO {}").format(role))

        environment = {"DATABASE_URL": user_dsn, "RELAY_CLUSTER_LOCAL_DEV": "1",
                       "RELAY_SHARED_KNOWLEDGE_PROJECTS": self.project}
        reader = SharedKnowledge.from_env(environment)
        try:
            status = reader.status()
            self.assertEqual(status["code"], "shared_access_denied")
            self.assertEqual(status["permissions"], {"schema": True, "version": True, "knowledge": False})
            with self.owner.transaction():
                self.owner.execute(sql.SQL("GRANT SELECT ON relay_cluster.knowledge TO {}").format(role))
            with patch("backend.shared_knowledge.monotonic", return_value=reader._checked_at + 11):
                self.assertEqual(reader.status()["state"], "ready")
            with reader._db.transaction() as conn:
                self.assertEqual(conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"], "on")

            with self.assertRaises(SharedDatabaseError), reader._db.transaction() as conn:
                conn.execute("CREATE TABLE relay_cluster.forbidden (id int)")

            with TemporaryDirectory() as directory:
                store = Store(Path(directory) / "workbench.sqlite3")
                try:
                    for project in self.project, self.foreign:
                        store.conversations.create_project(project, project, actor="admin")
                    memory = MemoryService(store, {}, None, shared_knowledge=reader)

                    def evidence(project, shared_query):
                        return asyncio.run(memory.evidence(project, "Earlier private message", 2200,
                                                           shared_query=shared_query))

                    goal = "Use shared knowledge to give the checkpoint codename"
                    matched = evidence(self.project, goal)
                    self.assertEqual([row["excerpt"] for row in matched["items"]], ["Checkpoint codename QUARTZ."])
                    self.assertEqual(matched["items"][0]["reference"], "shared:lesson@1")
                    self.assertEqual(evidence(self.foreign, goal)["items"], [])
                    self.assertEqual(evidence(self.project, "What is the checkpoint codename?")["items"], [])
                    self.owner.execute("UPDATE relay_cluster.knowledge SET body=NULL,version=2 WHERE project=%s AND id='lesson'", (self.project,))
                    self.assertEqual(evidence(self.project, goal)["items"], [])

                    with self.owner.transaction():
                        self.owner.execute(sql.SQL("REVOKE SELECT ON relay_cluster.knowledge FROM {}").format(role))
                    degraded = evidence(self.project, goal)
                    self.assertEqual(degraded["items"], [])
                    self.assertEqual(degraded["shared_status"], "degraded")
                    self.assertNotIn("shared_status", evidence(self.project, "Hello!"))
                finally:
                    store.close()
        finally:
            with self.owner.transaction():
                self.owner.execute(sql.SQL("DROP OWNED BY {}").format(role))
                self.owner.execute(sql.SQL("DROP ROLE {}").format(role))

    def test_verified_knowledge_reaches_chat_through_normal_api(self):
        from backend.app import create_app
        from fastapi.testclient import TestClient

        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        with TemporaryDirectory() as directory:
            env = {**keys, **ENV, "DATA_DIR": directory, "MODEL_PROVIDER": "mock",
                   "DATABASE_URL": DSN, "RELAY_SHARED_KNOWLEDGE_PROJECTS": self.project}
            with TestClient(create_app(env)) as api:
                self.assertEqual(api.get("/api/readiness?components=true").status_code, 401)
                api.headers["Authorization"] = "Bearer " + keys["OPERATOR_TOKEN"]
                ready = api.get("/api/readiness?components=true").raise_for_status().json()
                self.assertEqual(ready["shared_database"]["state"], "ready")
                for project in (self.project, self.foreign):
                    api.post("/api/projects", json={"id": project, "title": "Shared fixture"}).raise_for_status()
                    base = f"/api/projects/{project}/conversations"
                    chat = api.post(base, json={"title": "Verify scoped memory"}).raise_for_status().json()["id"]
                    path = f"{base}/{chat}"
                    body = {"prompt": "Use shared knowledge to give the checkpoint codename", "mode": "direct"}
                    run = api.post(path + "/messages", json=body).raise_for_status().json()["id"]
                    run_path = f"{path}/runs/{run}"
                    api.get(run_path + "/stream").raise_for_status()
                    record = api.get(run_path).raise_for_status().json()
                    self.assertEqual(record["status"], "completed", record)
                    self.assertTrue(record["result"]["simulated"])
                    events = api.get(run_path + "/events").raise_for_status().json()
                    sources = [source for event in events if event["kind"] == "memory.retrieved"
                               for source in event["detail"]["sources"]]
                    self.assertEqual(sources, [{"id": "shared:lesson", "revision": 1}] if project == self.project else [])

    def test_history_requires_admin_separate_project_consent_and_database_grants(self):
        from backend.app import create_app
        from fastapi.testclient import TestClient
        from psycopg import sql

        name = "relay_history_" + uuid4().hex[:12]
        role, password = sql.Identifier(name), uuid4().hex
        dsn = urlsplit(DSN)
        user_dsn = urlunsplit(dsn._replace(netloc=f"{name}:{password}@{dsn.hostname}:{dsn.port}"))
        self.owner.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
        self.addCleanup(self.owner.execute, sql.SQL("DROP ROLE {}").format(role))
        self.addCleanup(self.owner.execute, sql.SQL("DROP OWNED BY {}").format(role))
        self.owner.execute(sql.SQL("GRANT USAGE ON SCHEMA relay_cluster TO {}").format(role))
        self.owner.execute(sql.SQL("GRANT SELECT ON relay_cluster.schema_version TO {}").format(role))
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        path = f"/api/projects/{self.project}/learning/archive"
        with TemporaryDirectory() as directory:
            env = {**keys, **ENV, "DATA_DIR": directory, "MODEL_PROVIDER": "mock",
                   "DATABASE_URL": user_dsn, "RELAY_SHARED_KNOWLEDGE_PROJECTS": self.foreign,
                   "RELAY_SHARED_LEARNING_PROJECTS": self.project}
            with TestClient(create_app(env)) as api:
                self.assertEqual(api.get(path).status_code, 401)
                api.headers["Authorization"] = "Bearer " + keys["OPERATOR_TOKEN"]
                self.assertEqual(api.get(path).status_code, 403)
                api.headers["Authorization"] = "Bearer " + keys["ADMIN_TOKEN"]
                self.assertEqual(api.get(path).json()["code"], "shared_access_denied")
                self.owner.execute(sql.SQL("GRANT SELECT (id,project,area,model,state,reason,created_at,updated_at,metrics)"
                                           " ON relay_cluster.learning_experiments TO {}").format(role))
                item = json.dumps({"fresh": {"gains": 5, "regressions": 1, "paired": 30}, "raw": "sealed-metrics"})
                self.owner.execute("INSERT INTO relay_cluster.learning_experiments(id,project,state,metrics,plan)"
                                   " VALUES (%s,%s,'promoted',%s,%s),(%s,%s,'failed',NULL,NULL)",
                                   ("study-" + self.project, self.project, item, json.dumps({"seed": "sealed-plan"}),
                                    "study-" + self.foreign, self.foreign))
                history = api.get(path).raise_for_status()
                self.assertEqual(history.headers["cache-control"], "no-store")
                self.assertEqual(history.json()["state"], "ready")
                results = history.json()["experiments"]
                self.assertEqual([row["id"] for row in results], ["study-" + self.project])
                self.assertEqual((results[0]["paired"], results[0]["gains"], results[0]["regressions"]), (30, 5, 1))
                self.assertNotIn("sealed", history.text)
                self.assertEqual(api.get(path.replace(self.project, self.foreign)).json(),
                                 {"state": "disabled", "experiments": []})
                self.assertEqual(api.post(path).status_code, 405)
        self.assertFalse(SharedKnowledge.from_env({"DATABASE_URL": user_dsn, **ENV,
                                                   "RELAY_SHARED_LEARNING_PROJECTS": self.project}).includes(self.project))

    def test_supported_historical_schema_reopens_without_database_changes(self):
        config = {"DATABASE_URL": DSN, **ENV, "RELAY_SHARED_KNOWLEDGE_PROJECTS": self.project}
        for version, expected in [(1, "ready"), (11, "degraded")]:
            with self.subTest(version=version):
                self.owner.execute("UPDATE relay_cluster.schema_version SET version=%s", (version,))
                try:
                    reader = SharedKnowledge.from_env(config)
                    self.assertEqual(reader.status()["state"], expected)
                    rows, _ = reader.lookup(self.project, "checkpoint codename")
                    self.assertEqual([row["id"] for row in rows], ["lesson"] if expected == "ready" else [])
                    self.assertEqual(self.owner.execute("SELECT version FROM relay_cluster.schema_version").fetchone(),
                                     (version,))
                finally:
                    self.owner.execute("UPDATE relay_cluster.schema_version SET version=10")

    @unittest.skipUnless(shutil.which("openssl"), "requires openssl for disposable server certificate")
    def test_external_tls_rejects_valid_certificate_for_wrong_hostname(self):
        from scripts.postgres_test_database import temporary_database

        with TemporaryDirectory(prefix="relay-tls-") as folder:
            home = Path(folder)
            cfg, cert, key = (home / name for name in ("req.cnf", "test.crt", "test.key"))
            cfg.write_text("[req]\ndistinguished_name=dn\nx509_extensions=extensions\n"
                           "[dn]\nCN=localhost\n[extensions]\nsubjectAltName=DNS:localhost\n")
            subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048",
                            "-days", "1", "-subj", "/CN=localhost", "-config", str(cfg),
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=10)
            key.chmod(0o600)
            with temporary_database(tls=(cert, key)) as (url, _):
                options = {"RELAY_CLUSTER_CA_FILE": str(cert)}
                wrong = KnowledgeDatabase(url, options)
                right = KnowledgeDatabase(url.replace("@127.0.0.1:", "@localhost:"), options)
                with self.assertRaisesRegex(SharedDatabaseError, "database_unavailable"):
                    with wrong.transaction():
                        self.fail("The connection accepted the wrong certificate name")
                with right.transaction() as conn:
                    tls = conn.execute("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()").fetchone()
                    self.assertTrue(tls["ssl"])
                    self.assertEqual(conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"], "on")

    @unittest.skipUnless(TARGET and shutil.which("gpg"), "requires a disposable recovery destination and GnuPG")
    def test_encrypted_archive_preserves_history_and_fences_queued_and_leased_work(self):
        import psycopg

        self.owner.execute("INSERT INTO relay_cluster.learning_experiments(id,project,metrics) VALUES (%s,%s,%s)",
                           ("older", self.project, json.dumps({"paired": 30})))
        self.owner.execute("INSERT INTO relay_cluster.workers VALUES ('archived',true,now(),'old-hash')")
        self.owner.execute("INSERT INTO relay_cluster.tasks(id,status,lease_hash) VALUES "
                           "('waiting','queued',NULL),('taken','leased','old-lease'),('past','succeeded',NULL)")
        self.owner.execute("""
            INSERT INTO relay_cluster.cluster_members VALUES (NULL);
            INSERT INTO relay_cluster.cluster_invitations VALUES (NULL);
            INSERT INTO relay_cluster.control_users VALUES ('old-user');
            INSERT INTO relay_cluster.personal_learning_controllers VALUES (true);
            INSERT INTO relay_cluster.learning_policies VALUES (true,1);
            INSERT INTO relay_cluster.learning_runtime_policies VALUES ('pending'),('active'),('rolled_back');
        """)
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "keys"
            home.mkdir(mode=0o700)
            gpg = [shutil.which("gpg"), "--homedir", str(home), "--batch", "--pinentry-mode", "loopback",
                   "--passphrase", ""]
            subprocess.run([*gpg, "--quick-generate-key", "Relay synthetic backup", "future-default", "default", "1d"],
                           capture_output=True, check=True, timeout=30)
            listing = subprocess.check_output([*gpg, "--with-colons", "--list-keys"], text=True, timeout=10)
            fingerprint = next(row.split(":")[9] for row in listing.splitlines() if row.startswith("fpr:"))
            path = Path(temporary) / "relay-backup.gpg"
            details = backup(DSN, ENV, path, recipient=fingerprint, signer=fingerprint, gpg_home=home)
            self.assertEqual(details["bytes"], path.stat().st_size)
            self.assertNotIn(b"Checkpoint codename QUARTZ.", path.read_bytes())
            with self.assertRaisesRegex(SharedDatabaseError, "backup_signature_invalid"):
                restore(TARGET, ENV, path, signer="f"*40, gpg_home=home)
            self.assertEqual(restore(TARGET, ENV, path, signer=fingerprint, gpg_home=home),
                             {"validated": True, "restored": False})
            self.assertTrue(restore(TARGET, ENV, path, signer=fingerprint, gpg_home=home, apply=True)["restored"])
            with self.assertRaisesRegex(SharedDatabaseError, "restore_target_not_empty"):
                restore(TARGET, ENV, path, signer=fingerprint, gpg_home=home, apply=True)
        with psycopg.connect(TARGET, sslmode="disable") as target:
            self.assertEqual(target.execute("SELECT body->>'body' FROM relay_cluster.knowledge WHERE project=%s "
                                            "AND id='lesson'", (self.project,)).fetchone()[0], "Checkpoint codename QUARTZ.")
            self.assertEqual(target.execute("SELECT metrics FROM relay_cluster.learning_experiments").fetchone()[0],
                             {"paired": 30})
            self.assertEqual(target.execute("SELECT id,status,error,lease_hash FROM relay_cluster.tasks ORDER BY id").fetchall(),
                             [("past", "succeeded", None, None), ("taken", "failed", "restore_uncertain", None),
                              ("waiting", "failed", "restore_uncertain", None)])
            self.assertEqual(target.execute("SELECT active,credential_hash FROM relay_cluster.workers").fetchone(),
                             (False, "restore_hold"))
            for table in ("cluster_members", "cluster_invitations"):
                self.assertIsNotNone(target.execute(f"SELECT revoked_at FROM relay_cluster.{table}").fetchone()[0])
            self.assertEqual(target.execute("SELECT credential_hash FROM relay_cluster.control_users").fetchone(), (None,))
            self.assertEqual(target.execute("SELECT running FROM relay_cluster.personal_learning_controllers").fetchone(), (False,))
            self.assertEqual(target.execute("SELECT enabled,generation FROM relay_cluster.learning_policies").fetchone(), (False, 2))
            self.assertEqual(target.execute("SELECT state FROM relay_cluster.learning_runtime_policies ORDER BY state").fetchall(),
                             [("restore_hold",),("restore_hold",),("rolled_back",)])
            self.assertEqual(target.execute("SELECT action FROM relay_cluster.audit").fetchall(), [("database_restored",)])
        self.assertEqual(self.owner.execute("SELECT status FROM relay_cluster.tasks WHERE id='waiting'").fetchone(), ("queued",))
        self.assertEqual(self.owner.execute("SELECT count(*) FROM relay_cluster.audit").fetchone(), (0,))
