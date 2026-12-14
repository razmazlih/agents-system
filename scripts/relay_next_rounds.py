"""Keep private, transactional commitments for rotating Relay acceptance rounds."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat


class RoundError(ValueError):
    """The private evaluator ledger could not accept the requested run."""


_SCHEMA = (
    """CREATE TABLE rounds (
        id TEXT PRIMARY KEY,
        package_digest TEXT NOT NULL UNIQUE,
        evaluator_digest TEXT NOT NULL,
        settings_digest TEXT NOT NULL
    )""",
    """CREATE TABLE signatures (
        digest TEXT PRIMARY KEY,
        round_id TEXT NOT NULL REFERENCES rounds(id)
    )""",
    """CREATE TABLE attempts (
        round_id TEXT NOT NULL REFERENCES rounds(id),
        arm TEXT NOT NULL,
        revision TEXT NOT NULL,
        PRIMARY KEY (round_id, arm)
    )""",
)


def _ledger_path(path):
    path = Path(path)
    try:
        parent = path.parent.resolve(strict=True)
        info = parent.stat()
    except (OSError, RuntimeError):
        raise RoundError("The private ledger directory is unavailable.") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RoundError("Use an evaluator-owned ledger directory with owner-only permissions.")
    return parent / path.name


@contextmanager
def _transaction(path):
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
    except (sqlite3.Error, OSError):
        raise RoundError("The private round ledger could not be read or updated.") from None


def initialize_ledger(path):
    """Explicitly provision the ledger once. Never replace an existing record."""
    path = _ledger_path(path)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        raise RoundError("The private ledger already exists.") from None
    except OSError:
        raise RoundError("The private ledger could not be created.") from None
    with _transaction(path) as db:
        for statement in _SCHEMA:
            db.execute(statement)
        db.execute("PRAGMA user_version = 1")


def _check_commitments(package, mode, arm, revision, evaluator_digest, settings_digest):
    if mode not in {"new", "paired", "replay"} or arm not in {"baseline", "candidate"}:
        raise RoundError("Invalid round mode or comparison arm.")
    if not isinstance(package.round_id, str) or not re.fullmatch(
        r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", package.round_id
    ) or len(package.round_id) > 40:
        raise RoundError("Invalid round identifier.")
    if not all(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
               for digest in (package.digest, evaluator_digest, settings_digest)):
        raise RoundError("Invalid package, evaluator or settings commitment.")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision):
        raise RoundError("Invalid checkout revision.")
    signatures = package.fingerprints
    if (not isinstance(signatures, tuple) or len(signatures) < 20 or
            not all(isinstance(item, str) and re.fullmatch(r"(?:prompt|shape)-[0-9a-f]{64}", item)
                    for item in signatures) or len(set(signatures)) != len(signatures)):
        raise RoundError("The package has missing or duplicate case fingerprints.")


def _existing_ledger(path):
    path = _ledger_path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise RoundError("The designated private ledger is missing. Initialize it before the first round.") from None
    except OSError:
        raise RoundError("The private ledger is unavailable.") from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise RoundError("Use an evaluator-owned regular ledger file with owner-only permissions.")
    return path


def _history_digest(db, exclude):
    historical = {}
    for table in ("rounds", "signatures", "attempts", "judgments"):
        key = "id" if table == "rounds" else "round_id"
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        historical[table] = db.execute(
            f"SELECT * FROM {table} WHERE {key} <> ? ORDER BY 1,2", (exclude,)
        ).fetchall() if exists else []
    if db.execute("PRAGMA user_version").fetchone()[0] != 1 or not all(
            historical[k] for k in ("rounds", "signatures", "attempts")):
        raise RoundError("This series requires the original evaluation history.")
    return sha256(json.dumps(historical, separators=(",", ":")).encode()).hexdigest()


def check_history(path, exclude=""):
    """Pin the prior evaluation series, excluding only the active round on re-entry."""
    path = _existing_ledger(path)
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            return _history_digest(db, exclude)
    except sqlite3.Error:
        raise RoundError("The original evaluation history is unreadable.") from None


def claim_round(path, package, *, mode, arm, revision, evaluator_digest, settings_digest, history=None,
                dispatch_model=None):
    """Reserve a run before dispatch. Evidence-only paired/replay checks keep the historical rules."""
    _check_commitments(package, mode, arm, revision, evaluator_digest, settings_digest)
    if dispatch_model is not None and mode != "new":
        raise RoundError("Fresh evaluation requires distinct prompts for each live arm.")
    path = _existing_ledger(path)
    commitments = (package.digest, evaluator_digest, settings_digest)
    with _transaction(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise RoundError("The private ledger schema is invalid or incomplete.")
        if history is not None and _history_digest(db, package.round_id) != history:
            raise RoundError("The original evaluation history changed before registration.")
        if dispatch_model is not None:
            from scripts.fresh_evaluation import require_protected_history

            require_protected_history(db)
        if mode == "new":
            try:
                db.execute("INSERT INTO rounds VALUES (?, ?, ?, ?)", (package.round_id, *commitments))
                db.executemany("INSERT INTO signatures VALUES (?, ?)",
                               ((digest, package.round_id) for digest in package.fingerprints))
            except sqlite3.IntegrityError:
                raise RoundError("This round identifier, package digest or case content has already been registered.") from None
        else:
            sealed = db.execute(
                "SELECT package_digest, evaluator_digest, settings_digest FROM rounds WHERE id = ?",
                (package.round_id,),
            ).fetchone()
            if sealed != commitments:
                raise RoundError("This run does not match the registered package, evaluator and settings.")
            attempts = dict(db.execute("SELECT arm, revision FROM attempts WHERE round_id = ?", (package.round_id,)))
            if mode == "replay":
                if attempts.get(arm) != revision:
                    raise RoundError("An evidence replay requires the registered arm and checkout revision.")
                return
            if len(attempts) != 1 or arm in attempts:
                raise RoundError("A paired run requires the one unclaimed arm of this round.")
        db.execute("INSERT INTO attempts VALUES (?, ?, ?)", (package.round_id, arm, revision))
        if dispatch_model is not None:
            from scripts.fresh_evaluation import reserve_private_round

            return reserve_private_round(db, path, package, revision=revision, model=dispatch_model,
                                         settings_digest=settings_digest)


def commit_judgment_receipt(path, package, *, mode, arm, revision, evaluator_digest, settings_digest,
                            pending_digest, register=False, verdict_digest=None):
    """Pin the original pending receipt and one independent verdict for that receipt."""
    _check_commitments(package, mode, arm, revision, evaluator_digest, settings_digest)
    pins = [pending_digest] if verdict_digest is None else [pending_digest, verdict_digest]
    if not all(isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin) for pin in pins):
        raise RoundError("Invalid judgment receipt commitment.")
    path = _existing_ledger(path)
    with _transaction(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise RoundError("The private ledger schema is invalid or incomplete.")
        claimed = db.execute(
            """SELECT r.package_digest, r.evaluator_digest, r.settings_digest, a.revision
               FROM rounds r JOIN attempts a ON a.round_id=r.id WHERE r.id=? AND a.arm=?""",
            (package.round_id, arm),
        ).fetchone()
        if claimed != (package.digest, evaluator_digest, settings_digest, revision):
            raise RoundError("The judgment does not match the registered round and arm.")
        db.execute("""CREATE TABLE IF NOT EXISTS judgments (
            pending_digest TEXT PRIMARY KEY,
            round_id TEXT NOT NULL,
            arm TEXT NOT NULL,
            mode TEXT NOT NULL,
            verdict_digest TEXT,
            FOREIGN KEY (round_id, arm) REFERENCES attempts(round_id, arm)
        )""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS judgments_primary_arm ON judgments(round_id, arm)
                      WHERE mode <> 'replay'""")
        if register:
            try:
                db.execute("INSERT INTO judgments VALUES (?, ?, ?, ?, NULL)",
                           (pending_digest, package.round_id, arm, mode))
            except sqlite3.IntegrityError:
                raise RoundError("A pending judgment receipt is already registered for this run.") from None
            return
        found = db.execute("SELECT verdict_digest FROM judgments WHERE pending_digest=? AND round_id=? AND arm=? AND mode=?",
                           (pending_digest, package.round_id, arm, mode)).fetchone()
        if found is None:
            raise RoundError("The pending judgment receipt is not the original registered evidence.")
        if verdict_digest is not None:
            if found[0] is not None and found[0] != verdict_digest:
                raise RoundError("The independent verdict for this receipt has already been committed.")
            db.execute("UPDATE judgments SET verdict_digest=? WHERE pending_digest=?", (verdict_digest, pending_digest))
