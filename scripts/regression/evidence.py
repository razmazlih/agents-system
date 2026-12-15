"""History is diagnostic only. Reuse is restricted to observations in this live process."""

from contextlib import closing
from pathlib import Path
import sqlite3
import time

from scripts.regression.inputs import digest, git


class History:
    def __init__(self, path=None):
        self.path = path or Path(git("rev-parse", "--path-format=absolute", "--git-path",
                                     "relay-regression.sqlite").decode().strip())

    def connect(self):
        if self.path.is_symlink():
            raise ValueError("Unsafe history path")
        db = sqlite3.connect(self.path, timeout=2)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("""CREATE TABLE IF NOT EXISTS observations(
            id TEXT PRIMARY KEY, runs INTEGER, failures INTEGER, seconds REAL,
            last TEXT, revision TEXT, tree TEXT, updated REAL)""")
        return db

    def read(self):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return {row["id"]: dict(row) for row in db.execute(
                "SELECT id,runs,failures,seconds,last,revision,tree,updated FROM observations LIMIT 100000")}

    def record(self, state, results):
        tree, now = state.tree, time.time()
        rows = [(key, int(row["outcome"] != "passed"), row["seconds"], row["outcome"],
                 state.head, tree, now) for key, row in results.items() if row["outcome"] != "reused"]
        with closing(self.connect()) as db, db:
            db.executemany("""INSERT INTO observations VALUES (?,1,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET runs=runs+1, failures=failures+excluded.failures,
                seconds=seconds+excluded.seconds, last=excluded.last, revision=excluded.revision,
                tree=excluded.tree, updated=excluded.updated""", rows)


class Session:
    """No disk deserialization, secret, session token or CI authority. Never reuse a partial cohort."""
    def __init__(self):
        self.passes = {}
        self.catalog = None

    def clear(self):
        self.passes.clear()
        self.catalog = None

    def key(self, state, record):
        if (record["lane"] != "unit" or record["protected"] or not record["stateless"]
                or record["confidence"] != "static"):
            return None
        # Exact effective content across commits. For closed pure dependency
        # graphs, allow unrelated documentation edits as well.
        inputs = [state.head, state.tree]
        if record["isolated"]:
            inputs = {k: v for k, v in state.files.items()
                      if not k.startswith("docs/") or not k.endswith(".md") or k in record["dependencies"]}
        return digest([inputs, state.environment, record])

    def reusable(self, state, entries, names):
        reused = {}
        now = time.monotonic()
        for name in names:
            if name not in self.passes or name not in entries:
                continue
            key, stamp, revision = self.passes[name]
            if 0 <= now - stamp < 900 and key == self.key(state, entries[name]):
                reused[name] = {"outcome": "reused", "seconds": 0, "revision": revision,
                                "scope": "session_unit", "input_digest": key}
        return reused

    def remember(self, state, entries, results):
        for name, row in results.items():
            if row["outcome"] == "passed" and (key := self.key(state, entries[name])):
                self.passes[name] = (key, time.monotonic(), state.head)


def overlap(history, stage, suite, state, names, runtime, passed):
    """Count identical work across stages. A match cannot satisfy any gate."""
    work = digest([state.tree, state.environment, runtime, suite, sorted(names)])
    with closing(history.connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS comparisons(
            work TEXT, stage TEXT, revision TEXT, observed REAL,
            PRIMARY KEY(work, stage, revision))""")
        now = time.time()
        db.execute("DELETE FROM comparisons WHERE observed < ? OR observed > ?", (now - 30*86400, now))
        prior = db.execute("SELECT stage, revision FROM comparisons WHERE work=? LIMIT 1000", (work,)).fetchall()
        if passed:
            db.execute("INSERT OR REPLACE INTO comparisons VALUES(?,?,?,?)", (work, stage, state.head, now))
    return {"same_sha": sum(sha == state.head for _, sha in prior),
            "same_tree_other_sha": sum(sha != state.head for _, sha in prior),
            "other_stage": sum(source != stage for source, _ in prior),
            "action": "observe_only"}
