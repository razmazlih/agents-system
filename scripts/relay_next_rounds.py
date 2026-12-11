"""Keep private, transactional commitments for rotating Relay acceptance rounds."""

from contextlib import closing, contextmanager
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


def claim_round(path, package, *, mode, arm, revision, evaluator_digest, settings_digest):
    """Reserve a run before dispatch. Deliberate evidence replays leave no claim."""
    _check_commitments(package, mode, arm, revision, evaluator_digest, settings_digest)
    path = _ledger_path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise RoundError("The designated private ledger is missing. Initialize it before the first round.") from None
    except OSError:
        raise RoundError("The private ledger is unavailable.") from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise RoundError("Use an evaluator-owned regular ledger file with owner-only permissions.")

    commitments = (package.digest, evaluator_digest, settings_digest)
    with _transaction(path) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise RoundError("The private ledger schema is invalid or incomplete.")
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
