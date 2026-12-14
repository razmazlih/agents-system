"""Evaluator-only, single-use task reservations on the Relay Next SQLite ledger.

Reserve the whole frozen plan before starting a worker. A crash consumes a reservation.
No prompt, grading criteria, model response or free-form error is written to SQLite.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

from scripts.relay_next_rounds import RoundError, _existing_ledger, _history_digest, _transaction


DEFAULT_LEDGER = Path.home() / ".relay-evaluator" / "fresh.sqlite3"
HISTORICAL_CONFLICT = ("Fresh evaluation requires one arm and a reviewed, unused private plan. "
                       "See docs/validation/adaptive-evaluation.md.")
_ROOT = Path(__file__).resolve().parents[1]
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}")
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:+-]{0,199}")
_SHA = re.compile(r"[0-9a-f]{64}")
_REVISION = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_FAILURE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_KINDS = {"diagnostic", "equivalence", "generalization"}
_STATUSES = {"verified", "failed", "blocked", "unverified", "interrupted"}
_SCHEMA = (
    """CREATE TABLE fresh_plans (
        plan_sha256 TEXT PRIMARY KEY, revision TEXT NOT NULL, kind TEXT NOT NULL,
        size INTEGER NOT NULL, reserved_at TEXT NOT NULL
    )""",
    """CREATE TABLE fresh_tasks (
        task_id TEXT PRIMARY KEY, family TEXT NOT NULL, plan_sha256 TEXT NOT NULL REFERENCES fresh_plans,
        prompt_sha256 TEXT NOT NULL UNIQUE, scenario_sha256 TEXT, model TEXT NOT NULL, config_sha256 TEXT NOT NULL,
        developer_exposed_at TEXT, used_for_change_at TEXT, exposed_at TEXT, finished_at TEXT,
        status TEXT NOT NULL DEFAULT 'reserved', attempts INTEGER, models TEXT, failure TEXT, receipt_sha256 TEXT
    )""",
    """CREATE INDEX fresh_scenarios ON fresh_tasks(scenario_sha256)""",
    """CREATE TABLE fresh_signatures (
        fingerprint TEXT PRIMARY KEY, task_id TEXT REFERENCES fresh_tasks
    )""",
    "CREATE INDEX fresh_signature_tasks ON fresh_signatures(task_id)",
    "CREATE INDEX fresh_plan_tasks ON fresh_tasks(plan_sha256)",
)


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _valid(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def _path(path):
    ledger = _existing_ledger(path)
    if ledger.is_relative_to(_ROOT):
        raise RoundError("Keep the evaluation ledger outside the candidate checkout.")
    return ledger


def _check_schema(db, *, protected=False):
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise RoundError("Invalid evaluation ledger schema.")
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    tables = {"fresh_plans", "fresh_tasks", "fresh_signatures"}
    if not {"rounds", "signatures", "attempts"} <= names or (names & tables and not tables <= names):
        raise RoundError("The designated series ledger is incomplete.")
    if not protected and db.execute("SELECT 1 FROM rounds LIMIT 1").fetchone():
        raise RoundError("Use a separate development ledger. Preserve the original protected series.")
    if not tables & names:
        for statement in _SCHEMA:
            db.execute(statement)
    if protected:
        if db.execute("SELECT 1 FROM fresh_plans WHERE kind <> 'generalization' LIMIT 1").fetchone():
            raise RoundError("Keep diagnostic reservations outside protected history.")
        db.execute("""CREATE TABLE IF NOT EXISTS fresh_archive_keys (
            package_digest TEXT NOT NULL REFERENCES rounds(package_digest),
            fingerprint TEXT NOT NULL REFERENCES fresh_signatures(fingerprint),
            key_count INTEGER NOT NULL,
            PRIMARY KEY (package_digest, fingerprint)
        )""")


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def commitment(value):
    """Hash a JSON plan, bounded configuration or sanitized receipt deterministically."""
    return _digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))


def _prompts_digest(prompts):
    return _digest(json.dumps(prompts, ensure_ascii=False, separators=(",", ":")))


def _signatures(prompt):
    """Check each turn separately, including labels, numbers, names and cosmetic variations."""
    if not isinstance(prompt, str) or not 0 < len(prompt) <= 10_000 or "\0" in prompt:
        raise RoundError("A prompt is missing or exceeds the evaluation limit.")
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", prompt)
                    if unicodedata.category(ch) not in ("Cf", "Mn"))
    if not plain.strip() or any(unicodedata.category(ch) == "Cs" for ch in plain):
        raise RoundError("Invalid evaluation prompt.")
    exact = " ".join(plain.casefold().split())
    normalized = re.sub(r"\d+(?:[.,]\d+)*", " 0 ", exact)
    normalized = re.sub(r'["“`][^"”`\n]{1,96}["”`]|[#.][a-z][\w-]*', " _ ", normalized)
    words = re.findall(r"\w+", normalized)
    signatures = {"text-" + _digest(exact)}
    # A changing alphanumeric token can have any number of letter/number
    # transitions. Mask the entire identifier before splitting numeric runs.
    codes = re.sub(r"\b\w+[-_][\w-]{3,}\b", "_", exact)
    if codes != exact:
        signatures.add("codes-" + _digest(" ".join(re.findall(r"\w+", re.sub(r"\d+", "0", codes)))))
    if words:
        signatures.add("shape-" + _digest(" ".join(words)))
        names = re.sub(r"\b[A-Z][a-z]+\b|\b[A-Z]{2,}\b", "_", plain)
        names = re.sub(r"\d+(?:[.,]\d+)*", " 0 ", names)
        name_words = re.findall(r"\w+", names.casefold())
        if len(name_words) >= 3 and any(word not in ("0", "_") for word in name_words):
            signatures.add("names-" + _digest(" ".join(name_words)))
    # A translated brief or substantially different phrasing needs separate
    # evaluator review. Catch a changed noun/name here without a vocabulary.
    if len(words) >= 5:
        step = max(1, (len(words) + 31) // 32)
        for i in range(0, len(words), step):
            masked = words[:i] + ["*"] + words[i + step:]
            signatures.add("label-" + _digest(" ".join(masked)))
    return signatures


@lru_cache(maxsize=1)
def _public_signatures():
    """Known public cohorts are regression fixtures, including their follow-up turns."""
    from scripts import accept_engineering, accept_expenses, accept_local_execution, accept_local_page
    from scripts import accept_managed_crm, accept_memory, accept_repository_model, accept_research
    from scripts import accept_website, benchmark, ci_real_model_smoke, measure_model_routing, repository_regression
    from scripts.fixtures import execution_controls, execution_pilot, execution_reliability, relay_next

    cases = (relay_next.CASES + execution_pilot.CASES + execution_reliability.CASES
             + execution_controls.CASES + (execution_reliability.TRANSFER,))
    prompts = [p for case in cases for p in case.prompts]
    prompts.extend((accept_engineering.STATIC, accept_engineering.SQLITE, accept_expenses.BUILD,
                    accept_expenses.FOLLOW_UP, accept_local_execution.CHAT_GOAL,
                    "Fix the invoice bug in this repository. " + accept_repository_model.REPAIR,
                    accept_managed_crm.GOAL,
                    accept_managed_crm.FOLLOW_UP, accept_memory.GOAL, accept_repository_model.REPAIR,
                    accept_repository_model.FEATURE, accept_research.QUESTION, accept_website.GOAL,
                    repository_regression.GOAL))
    prompts.extend(row[0] for row in accept_local_page.CASES.values())
    prompts.extend(row[0] for row in measure_model_routing.CASES.values())
    prompts.extend(row[1] for row in benchmark.CASES)
    # Retain the public a1916ac probes even if a fixed smoke protocol later rotates.
    prompts.extend(("Continue the marsh project. Which tide ledger checkpoint label did we choose?",
                    "Quote the exact value of the report's project identifier field.",
                    "Return the sum of 12 and 3.",
                    "Remember the parcel reference RELAY-000000. Reply with just the reference.",
                    "מה היה קוד החבילה בהודעה הקודמת? השב רק בקוד."))
    for _, content, expected in ci_real_model_smoke.CASES:
        key, = expected
        prompts.append(f'Return the exact text value for the key "{key}". {content}')
        prompts.append(f"Extract the {key} from the record. Return only one valid JSON object with the "
                       f'key "{key}" and its exact text value. No explanation or Markdown. {content}')
    fixtures = _ROOT / "scripts" / "fixtures"
    browser = json.loads((fixtures / "browser-local-chat.json").read_bytes())
    prompts.extend(browser["prompts"].values())
    for filename in ("bilingual_tasks.json", "intelligence-dev.json"):
        for row in json.loads((fixtures / filename).read_bytes()):
            prompts.extend(row["prompts"] if "prompts" in row else [row["prompt"]])
    return frozenset(key for prompt in prompts for key in _signatures(prompt))


def public_history_digest():
    return commitment(sorted(_public_signatures()))


def _remember_public(db):
    # Keep earlier public exposures even if a later revision retires a fixture.
    db.executemany("INSERT OR IGNORE INTO fresh_signatures VALUES (?, NULL)",
                   ((key,) for key in _public_signatures()))


def published(prompts):
    """Only for the live branches of historical fixed protocols, never offline scoring."""
    return any(_signatures(prompt) & _public_signatures() for prompt in prompts)


def register_history(path, prompts):
    """Import known earlier synthetic exposures by fingerprint only. Safe to repeat."""
    if isinstance(prompts, (str, bytes)):
        raise RoundError("Supply individual historical prompts.")
    with _transaction(_path(path)) as db:
        _check_schema(db)
        _remember_public(db)
        for prompt in prompts:
            db.executemany("INSERT OR IGNORE INTO fresh_signatures VALUES (?, NULL)",
                           ((key,) for key in _signatures(prompt)))


def backfill_protected_round(path, package_path, *, round_id, history_sha256):
    """Index a sealed legacy package without inventing a new attempt or verdict."""
    from scripts.relay_next_package import PackageError, load_package

    if not _valid(_ID, round_id) or not _valid(_SHA, history_sha256):
        raise RoundError("Supply the original round ID and approved history commitment.")
    with _transaction(_path(path)) as db:
        if _history_digest(db, "") != history_sha256:
            raise RoundError("The original evaluation history changed before indexing.")
        sealed = db.execute("SELECT package_digest FROM rounds WHERE id=?", (round_id,)).fetchone()
        if not sealed:
            raise RoundError("The protected round is not registered.")
        try:
            package = load_package(_path(package_path), sealed[0])
        except (RoundError, PackageError):
            raise RoundError("Supply the original protected package in an owner-only file.") from None
        original = {row[0] for row in db.execute("SELECT digest FROM signatures WHERE round_id=?", (round_id,))}
        if package.round_id != round_id or set(package.fingerprints) != original:
            raise RoundError("The archive does not match the registered round.")
        keys = {key for case in package.cases for prompt in case.prompts for key in _signatures(prompt)}
        _check_schema(db, protected=True)
        db.executemany("INSERT OR IGNORE INTO fresh_signatures VALUES (?, NULL)", ((key,) for key in keys))
        _index_round(db, package.digest, keys)


def _index_round(db, package_digest, keys):
    db.executemany("INSERT OR IGNORE INTO fresh_archive_keys VALUES (?, ?, ?)",
                   ((package_digest, key, len(keys)) for key in keys))


def require_protected_history(db):
    """Check prior rounds inside the live claim transaction, before inserting its round."""
    _check_schema(db, protected=True)
    # A task count alone cannot prove that all turn signatures survived.
    missing = db.execute("""SELECT 1 FROM rounds r WHERE NOT EXISTS (
        SELECT 1 FROM fresh_archive_keys a JOIN fresh_signatures s USING (fingerprint)
        WHERE a.package_digest=r.package_digest GROUP BY a.package_digest HAVING COUNT(*)=MAX(a.key_count)
    ) LIMIT 1""").fetchone()
    if missing:
        raise RoundError("Protected history lacks per-turn fingerprints. Index the original sealed packages first.")


@dataclass(frozen=True, slots=True)
class FreshTask:
    task_id: str
    family: str
    prompts: tuple[str, ...] = field(repr=False)
    model: str
    config_sha256: str
    scenario_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class Reservation:
    path: Path = field(repr=False)
    task_id: str
    plan_sha256: str
    prompt_sha256: str

    def expose(self, *, prompts):
        """Commit before submitting to Relay or handing inputs to a worker."""
        if _prompts_digest(prompts) != self.prompt_sha256:
            raise RoundError("The submitted prompt differs from the reserved task.")
        with _transaction(_path(self.path)) as db:
            result = db.execute("""UPDATE fresh_tasks SET exposed_at=?, status='exposed'
                WHERE task_id=? AND plan_sha256=? AND prompt_sha256=? AND status='reserved'""",
                                (_timestamp(), self.task_id, self.plan_sha256, self.prompt_sha256))
            if result.rowcount != 1:
                raise RoundError("This task was already exposed or is not reserved.")

    def finish(self, *, status, attempts, models=(), failure=None, receipt_sha256=None):
        """Seal one outcome. Incomplete accounting is never silently recorded as a pass."""
        measured = type(attempts) is int and 0 <= attempts <= 100_000
        unknown = attempts is None and status in {"unverified", "interrupted"}
        if (status not in _STATUSES or not (measured or unknown)
                or not isinstance(models, (tuple, list)) or len(models) > 4096
                or any(not _valid(_MODEL, name) for name in models)
                or (status == "verified" and not receipt_sha256)
                or (failure is not None and (status == "verified" or not _valid(_FAILURE, failure)))
                or (receipt_sha256 is not None and not _valid(_SHA, receipt_sha256))):
            raise RoundError("Invalid result. Use measured counts, model identifiers and fixed failure codes.")
        preflight = status in {"blocked", "interrupted", "failed"} and attempts == 0 and not models
        with _transaction(_path(self.path)) as db:
            result = db.execute("""UPDATE fresh_tasks
                SET status=?, attempts=?, models=?, failure=?, receipt_sha256=?, finished_at=?
                WHERE task_id=? AND plan_sha256=? AND prompt_sha256=?
                AND (status='exposed' OR (? AND status='reserved'))""",
                                (status, attempts, json.dumps(models), failure, receipt_sha256, _timestamp(),
                                 self.task_id, self.plan_sha256, self.prompt_sha256, preflight))
            if result.rowcount != 1:
                raise RoundError("Missing exposure or the task already has a terminal result.")


class SubmissionGuard:
    """Bind HTTP submissions to a frozen task, including the sequence of follow-up turns."""

    def __init__(self, ticket, prompts, *, setup=(), resume_run_id=None):
        self.ticket = ticket
        self.prompts = tuple(prompts)
        self.setup = tuple(setup)
        self.resume_run_id = resume_run_id
        self.sent = 0

    async def __call__(self, request):
        if request.method != "POST":
            return
        if self.resume_run_id and request.url.path.endswith("/resume"):
            # The recovery grader has already checked the saved conversation,
            # cancelled transcript, run identity and exact checkpoint. Its
            # second /resume asserts a 409 on that same completed run.
            if not request.url.path.endswith(f"/runs/{self.resume_run_id}/resume") or len(self.prompts) != 1:
                raise RoundError("Unexpected evaluation recovery run.")
            if not self.sent:
                self.ticket.expose(prompts=self.prompts)
                self.sent = 1
            return
        if not request.url.path.endswith("/messages"):
            return
        submitted = json.loads(await request.aread()).get("prompt")
        if self.setup:
            if submitted != self.setup[0]:
                raise RoundError("The deterministic recovery fixture changed before dispatch.")
            self.setup = self.setup[1:]
            return
        if self.resume_run_id or self.sent >= len(self.prompts) or submitted != self.prompts[self.sent]:
            raise RoundError("Unregistered or repeated evaluation prompt.")
        if self.sent == 0:
            self.ticket.expose(prompts=self.prompts)
        self.sent += 1


def reserve_batch(path, tasks, *, revision, kind, plan_sha256, developer_exposed):
    """Atomically consume a frozen plan. No resampling, even after process interruption."""
    ledger = _path(path)
    with _transaction(ledger) as db:
        return _reserve(db, ledger, tasks, revision=revision, kind=kind, plan_sha256=plan_sha256,
                        developer_exposed=developer_exposed)


def reserve_diagnostics(cases, *, revision, model, config, plan_sha256):
    """All local diagnostic runners share one ledger and a frozen input commitment."""
    if plan_sha256 != commitment(cases):
        raise RoundError("The frozen diagnostic plan changed before reservation.")
    config_sha = commitment(config)
    tasks = [FreshTask(f"{plan_sha256[:16]}.{case['id']}", case["family"], tuple(case["prompts"]),
                       model, config_sha, case.get("scenario_sha256")) for case in cases]
    return reserve_batch(DEFAULT_LEDGER, tasks, revision=revision, kind="diagnostic",
                         plan_sha256=plan_sha256, developer_exposed=True)


def _reserve(db, ledger, tasks, *, revision, kind, plan_sha256, developer_exposed, protected=False):
    _check_schema(db, protected=protected)
    if (not _valid(_REVISION, revision) or not _valid(_SHA, plan_sha256) or kind not in _KINDS
            or type(developer_exposed) is not bool or not isinstance(tasks, (list, tuple))
            or not 1 <= len(tasks) <= 500):
        raise RoundError("Invalid frozen evaluation plan.")
    now = _timestamp()
    try:
        db.execute("INSERT INTO fresh_plans VALUES (?,?,?,?,?)",
                   (plan_sha256, revision, kind, len(tasks), now))
    except sqlite3.IntegrityError:
        raise RoundError("This plan was already reserved.") from None

    _remember_public(db)
    tickets = []
    for task in tasks:
        if (not isinstance(task, FreshTask) or not _valid(_ID, task.task_id) or not _valid(_ID, task.family)
                or not _valid(_MODEL, task.model) or not _valid(_SHA, task.config_sha256)
                or not isinstance(task.prompts, tuple) or not 1 <= len(task.prompts) <= 10):
            raise RoundError("Invalid evaluation task or identity.")
        if task.scenario_sha256 is not None or kind == "generalization":
            if not _valid(_SHA, task.scenario_sha256):
                raise RoundError("Generalization requires a substantive scenario commitment.")
            if kind == "generalization" and db.execute(
                "SELECT 1 FROM fresh_tasks WHERE scenario_sha256=?", (task.scenario_sha256,)
            ).fetchone():
                raise RoundError("This scenario was registered before. Use a genuinely new task.")
        turns = [_signatures(prompt) for prompt in task.prompts]
        if any(keys & _public_signatures() for keys in turns):
            raise RoundError("A registered public prompt cannot be evaluated again.")
        fingerprint = _prompts_digest(task.prompts)
        try:
            db.execute("""INSERT INTO fresh_tasks
                (task_id, family, plan_sha256, prompt_sha256, scenario_sha256, model, config_sha256, developer_exposed_at)
                VALUES (?,?,?,?,?,?,?,?)""",
                       (task.task_id, task.family, plan_sha256, fingerprint, task.scenario_sha256,
                        task.model, task.config_sha256, now if developer_exposed else None))
            db.executemany("INSERT INTO fresh_signatures VALUES (?,?)",
                           ((key, task.task_id) for keys in turns for key in keys))
        except sqlite3.IntegrityError:
            raise RoundError("This prompt, cosmetic variant or task identifier was already reserved.") from None
        tickets.append(Reservation(ledger, task.task_id, plan_sha256, fingerprint))
    return tuple(tickets)


def reserve_private_round(db, ledger, package, *, revision, model, settings_digest):
    """Same transaction as the original private round claim. No alternate series."""
    from scripts.relay_next_package import _fingerprints

    tasks = []
    for case in package.cases:
        # Retain the established normalized browser / repository checks. For
        # text-only tasks substantive novelty still requires blind review.
        fingerprints = _fingerprints(case)
        shapes = [key for key in fingerprints if key.startswith("shape-")]
        tasks.append(FreshTask(f"{package.round_id}.{case.id}", case.group, case.prompts,
                               model, settings_digest, _digest(" ".join(shapes or fingerprints))))
    tickets = _reserve(db, _path(ledger), tasks, revision=revision, kind="generalization",
                       plan_sha256=package.digest, developer_exposed=False, protected=True)
    keys = {key for key, in db.execute("""SELECT fingerprint FROM fresh_signatures JOIN fresh_tasks USING(task_id)
                                        WHERE plan_sha256=?""", (package.digest,))}
    _index_round(db, package.digest, keys)
    return tickets


def mark_development(path, task_id, *, used_for_change):
    """Disclosure and use for development can only be added, never cleared."""
    if type(used_for_change) is not bool:
        raise RoundError("Specify whether the result informed a change.")
    now = _timestamp()
    with _transaction(_path(path)) as db:
        result = db.execute("""UPDATE fresh_tasks
            SET developer_exposed_at=COALESCE(developer_exposed_at, ?),
                used_for_change_at=COALESCE(used_for_change_at, ?)
            WHERE task_id=?""", (now, now if used_for_change else None, task_id))
        if result.rowcount != 1:
            raise RoundError("Unknown evaluation task.")


def _records(path, *, task_id=None, plan_sha256=None):
    """Read an entire diagnostic snapshot before concurrent disclosure flags can change."""
    where, value = ("task_id", task_id) if task_id is not None else ("plan_sha256", plan_sha256)
    with _transaction(_path(path)) as db:
        db.row_factory = sqlite3.Row
        records = {}
        for item in db.execute(f"""SELECT * FROM fresh_tasks JOIN fresh_plans USING (plan_sha256)
                                   WHERE {where}=?""", (value,)):
            row = records[item["task_id"]] = dict(item)
            row["models"] = json.loads(row["models"] or "[]")
            row["developer_exposed"] = row["developer_exposed_at"] is not None
            row["used_for_change"] = row["used_for_change_at"] is not None
        return records


def record(path, task_id):
    """Read one evaluator-side audit entry without any prompt or answer text."""
    return _records(path, task_id=task_id).get(task_id)


def diagnostic_records(plan_sha256):
    return _records(DEFAULT_LEDGER, plan_sha256=plan_sha256)
