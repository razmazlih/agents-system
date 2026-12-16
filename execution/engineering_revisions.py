"""Private, immutable source and build snapshots retained by the host broker."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
from io import BytesIO
import json
import os
import sqlite3
import stat
from zipfile import BadZipFile, ZipFile

from .delivery import MAX_SCREENSHOT_BYTES, _snapshot_files, _zip
from .private_service import valid_state
from .protocol import (ExecutionError, FRAME_LIMIT, MAX_FILE_BYTES, MAX_FILES, MAX_PROJECT_BYTES,
                       digest, fingerprint, validate_tree_paths)


DATABASE = "engineering-revisions.sqlite3"
MAX_REVISIONS = 512
MAX_RETAINED_BYTES = 128 * 1024 * 1024
MAX_SERVICE_STATE_BYTES = 16 * 1024 * 1024
MAX_SERVICE_STATES = 32


def service_lease_name(project, conversation, revision):
    return "service-lease-" + digest(json.dumps([project, conversation, revision]).encode())


@dataclass(frozen=True)
class EngineeringRevision:
    sources: dict[str, bytes]
    delivered: dict[str, bytes]
    entry: str | None
    screenshot: bytes | None
    checks: dict
    parent: str | None


class EngineeringRevisions:
    def __init__(self, root):
        self.database = root / DATABASE

    @staticmethod
    def _identity(project, conversation, parent, delivered_hash, entry, checks):
        return digest(json.dumps([project, conversation, parent, delivered_hash, entry, checks]).encode())[:32]

    @staticmethod
    def _encode_checks(checks):
        return json.dumps(checks, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    @classmethod
    def identity_for(cls, project, conversation, parent, delivered_hash, entry, checks):
        return cls._identity(project, conversation, parent, delivered_hash, entry, cls._encode_checks(checks))

    @contextmanager
    def _db(self):
        try:
            fd = os.open(self.database, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1 or info.st_mode & 0o077):
                    raise OSError("Invalid broker revision database")
            finally:
                os.close(fd)
            with closing(sqlite3.connect(self.database, timeout=3)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS engineering_revisions (
                    project TEXT NOT NULL, conversation TEXT NOT NULL, revision TEXT NOT NULL,
                    parent TEXT, source_hash TEXT NOT NULL, delivered_hash TEXT NOT NULL,
                    entry TEXT, checks TEXT NOT NULL, payload BLOB NOT NULL, screenshot BLOB,
                    PRIMARY KEY (project, conversation, revision)
                )""")
                db.execute("""CREATE TABLE IF NOT EXISTS engineering_service_state (
                    project TEXT NOT NULL, conversation TEXT NOT NULL, revision TEXT NOT NULL,
                    sha256 TEXT NOT NULL, state BLOB NOT NULL,
                    PRIMARY KEY (project, conversation, revision)
                )""")
                yield db
        except (OSError, sqlite3.Error):
            raise ExecutionError("revision_storage_unavailable", "The broker could not access its private revision storage.") from None

    def retain(self, project, conversation, record):
        sources = _snapshot_files(record.sources)
        delivered = _snapshot_files(record.delivered)
        validate_tree_paths(delivered)
        outputs = set(record.checks["build_outputs"])
        if outputs != delivered.keys() - sources.keys() or any(delivered.get(path) != data for path, data in sources.items()):
            raise ExecutionError("digest_mismatch", "Retained source differs from the verified build input.")
        screenshot = record.screenshot
        if screenshot is not None and (len(screenshot) > MAX_SCREENSHOT_BYTES or not screenshot.startswith(b"\x89PNG\r\n\x1a\n")):
            raise ExecutionError("invalid_artifacts", "The screenshot exceeds the revision’s supported format or size.")
        payload = _zip(delivered)
        checks = self._encode_checks(record.checks)
        if len(checks) > FRAME_LIMIT:
            raise ExecutionError("limit", "Verification metadata exceeds the revision limit.")
        source_hash, delivered_hash = fingerprint(sources), fingerprint(delivered)
        revision = self._identity(project, conversation, record.parent, delivered_hash, record.entry, checks)
        keys = (project, conversation, revision)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM engineering_revisions WHERE project=? AND conversation=? AND revision=?", keys).fetchone():
                return revision
            count, used = db.execute("""SELECT count(*),
                coalesce(sum(length(payload) + length(checks) + coalesce(length(screenshot), 0)), 0)
                FROM engineering_revisions""").fetchone()
            if count >= MAX_REVISIONS or used + len(payload) + len(checks) + len(screenshot or b"") > MAX_RETAINED_BYTES:
                raise ExecutionError("revision_capacity", "The private engineering revision store reached its capacity.")
            db.execute("INSERT INTO engineering_revisions VALUES (?,?,?,?,?,?,?,?,?,?)", (
                *keys, record.parent, source_hash, delivered_hash, record.entry, checks, payload, screenshot,
            ))
        return revision

    def read(self, project, conversation, revision):
        with self._db() as db:
            row = db.execute("""SELECT parent, source_hash, delivered_hash, entry, checks, payload, screenshot
                FROM engineering_revisions WHERE project=? AND conversation=? AND revision=?""",
                (project, conversation, revision)).fetchone()
        if row is None:
            raise ExecutionError("revision_unavailable", "The verified revision is unavailable for this chat.")
        parent, source_hash, delivered_hash, entry, checks, payload, screenshot = row
        if revision != self._identity(project, conversation, parent, delivered_hash, entry, checks):
            raise ExecutionError("digest_mismatch", "Retained metadata differs from the verified revision.")
        try:
            with ZipFile(BytesIO(payload)) as archive:
                items = archive.infolist()
                if len(items) > MAX_FILES or sum(item.file_size for item in items) > MAX_PROJECT_BYTES or any(
                        item.file_size > MAX_FILE_BYTES for item in items):
                    raise ValueError("Persisted snapshot exceeds its limits")
                files = _snapshot_files({item.filename: archive.read(item) for item in items})
            checks = json.loads(checks)
            sources = {path: data for path, data in files.items() if path not in checks["build_outputs"]}
        except (BadZipFile, KeyError, TypeError, ValueError):
            raise ExecutionError("revision_corrupt", "The retained revision could not be read.") from None
        if fingerprint(files) != delivered_hash or fingerprint(sources) != source_hash:
            raise ExecutionError("digest_mismatch", "Retained files differ from the verified revision.")
        return EngineeringRevision(sources, files, entry, screenshot, checks, parent)

    def read_service_state(self, project, conversation, revision):
        with self._db() as db:
            row = db.execute("""SELECT state, sha256 FROM engineering_service_state
                WHERE project=? AND conversation=? AND revision=?""", (project, conversation, revision)).fetchone()
        if row is None:
            return None
        state, identity = row
        if not valid_state(state) or digest(state) != identity:
            raise ExecutionError("digest_mismatch", "Saved private service state failed integrity checks.")
        return state

    def claim_service(self, project, conversation, revision):
        # A deferred preview may start after the broker dispatch releases its
        # shared lock. Hand off that same lock to the revision lease without a
        # gap in which cold recovery could miss the new service.
        root = os.open(self.database.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(root, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ExecutionError("service_busy", "Broker storage is in use by cold recovery.") from None
            return self._claim_service(root, service_lease_name(project, conversation, revision))
        finally:
            os.close(root)

    @staticmethod
    def _claim_service(root, filename):
        # The hostname process owns this fence until checkpoint and sandbox
        # shutdown finish. The candidate never reads or writes broker files.
        fd = os.open(filename, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=root)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or info.st_mode & 0o077):
                raise ExecutionError("revision_storage_unavailable", "Private service lease storage is invalid.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ExecutionError("service_busy", "This exact project revision already has a live service.") from None
        except BaseException:
            os.close(fd)
            raise
        return fd

    def save_service_state(self, project, conversation, revision, state):
        if not valid_state(state):
            raise ExecutionError("invalid_artifacts", "Invalid private service checkpoint.")
        keys = (project, conversation, revision)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("""SELECT 1 FROM engineering_revisions WHERE project=? AND conversation=? AND revision=?""",
                          keys).fetchone() is None:
                raise ExecutionError("revision_unavailable", "The service checkpoint requires its retained revision.")
            old = db.execute("""SELECT length(state) FROM engineering_service_state
                WHERE project=? AND conversation=? AND revision=?""", keys).fetchone()
            count, size = db.execute("SELECT count(*),coalesce(sum(length(state)),0) FROM engineering_service_state").fetchone()
            if (count + int(old is None) > MAX_SERVICE_STATES
                    or size - (old[0] if old else 0) + len(state) > MAX_SERVICE_STATE_BYTES):
                raise ExecutionError("revision_capacity", "The private service checkpoint store reached its capacity.")
            db.execute("""INSERT INTO engineering_service_state VALUES (?,?,?,?,?)
                ON CONFLICT (project, conversation, revision) DO UPDATE SET sha256=excluded.sha256, state=excluded.state""",
                       (*keys, digest(state), state))
