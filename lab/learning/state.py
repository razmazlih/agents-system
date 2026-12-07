"""Durable local study registration, per-case reservations, grading checkpoints and recovery."""

from datetime import UTC, datetime, timedelta
import json
from uuid import uuid4

from memory.store import now, packed
from . import protocol, research
from .contracts import LearningError, identity
from .policies import study


DEFAULT_DAILY_TOKENS = 120_000


class Studies:
    def __init__(self, store):
        self.store = store
        self.db = store._db

    def settings(self, project):
        with self.store._lock:
            if not self.db.execute("SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
                raise KeyError("Project unavailable")
            row = self.db.execute(
                "SELECT * FROM local_learning_settings WHERE project=?", (project,)
            ).fetchone()
            return {
                "enabled": bool(row and row["enabled"]),
                "daily_tokens": row["daily_tokens"] if row else DEFAULT_DAILY_TOKENS,
                "reserved_tokens": row["reserved_tokens"] if row and row["budget_day"] == now()[:10] else 0,
            }

    def configure(self, project, enabled, daily_tokens):
        with self.store._write():
            self.settings(project)
            self.db.execute(
                """INSERT INTO local_learning_settings(project,enabled,daily_tokens) VALUES(?,?,?)
                ON CONFLICT(project) DO UPDATE SET enabled=excluded.enabled,daily_tokens=excluded.daily_tokens""",
                (project, enabled, daily_tokens),
            )
            self.store._audit(
                "admin",
                "learning_configured",
                {"project": project, "enabled": enabled, "daily_tokens": daily_tokens},
            )

    def next_project(self, previous):
        with self.store._lock:
            row = self.db.execute(
                """SELECT project FROM local_learning_settings WHERE enabled=1
                ORDER BY project<=?,project LIMIT 1""",
                (previous or "",),
            ).fetchone()
            return row[0] if row else None

    def experiments(self, project):
        with self.store._lock:
            return [
                study(row)
                for row in self.db.execute(
                    """SELECT e.*,
                        (SELECT COUNT(*) FROM local_learning_steps WHERE experiment=e.id AND receipt IS NOT NULL) AS completed_steps
                        FROM local_experiments e WHERE project=? ORDER BY updated_at DESC LIMIT ?""",
                    (project, research.MAX_STUDIES),
                )
            ]

    def receipts(self, experiment):
        with self.store._lock:
            return [
                {"step": row[0], "result": json.loads(row[1])}
                for row in self.db.execute(
                    "SELECT step,receipt FROM local_learning_steps WHERE experiment=? AND receipt IS NOT NULL ORDER BY step",
                    (experiment,),
                )
            ]

    def _observations(self, history, baseline):
        observations, prior_cases = [], []
        for old in history:
            protocol.check_registration(old)
            for stage in ("diagnostic", "development", "fresh", "regressions"):
                prior_cases.extend(protocol.stages(old["plan"], stage))
            if old["baseline"] != baseline:
                continue
            for check in self.receipts(old["id"]):
                stage, arm, _ = protocol.STEPS[check["step"]]
                if stage != "diagnostic" or arm != "baseline":
                    continue
                for score in check["result"]["scores"]:
                    observations.append(
                        {
                            **{
                                key: score[key]
                                for key in ("family", "difficulty", "language", "passed", "reason")
                            },
                            "id": old["id"] + ":" + score["id"],
                            "case_id": score["id"],
                            "answered": score["outcome"] == "answered",
                        }
                    )
        return observations, prior_cases

    def current(self, project, scope, baseline):
        from .proposals import approved_descriptors, suggest_from_observations

        previous = self.experiments(project)
        history = [exp for exp in previous if exp["plan"]["scope"] == scope]
        active = next((exp for exp in history if exp["state"] == "running"), None)
        if active:
            protocol.check_registration(active)
            if datetime.fromisoformat(active["plan"]["registered_at"]) + timedelta(days=90) <= datetime.now(
                UTC
            ):
                with self.store._write():
                    self.finish(active, "inconclusive", "experiment_expired", active["metrics"])
                return None, "experiment_expired"
            return active, None
        if len(previous) >= research.MAX_STUDIES:
            return None, "study_limit"
        if previous and datetime.fromisoformat(previous[0]["updated_at"]) + timedelta(
            seconds=research.COOLDOWN_SECONDS
        ) > datetime.now(UTC):
            return None, "research_cooldown"
        # Most routes still run the configured strategy. Keep testing that comparator
        # alongside incumbents that have actually been approved for this host and scope.
        with self.store._lock:
            incumbents = self.db.execute(
                "SELECT experiment,scope FROM local_runtime_policies WHERE project=? AND state='active' ORDER BY created_at,id",
                (project,),
            ).fetchall()
        compatible = {exp["id"]: exp["candidate"] for exp in history}
        comparators = [baseline]
        for row in incumbents:
            variant = compatible.get(row["experiment"])
            if (
                variant
                and variant not in comparators
                and json.loads(row["scope"])["default_strategy"] == baseline["settings"]
            ):
                comparators.append(variant)
        # A completed study for one route must not starve the search for other routes.
        comparators.sort(key=lambda variant: sum(exp["baseline"] == variant for exp in history))
        for baseline in comparators:
            observations, prior = self._observations(history, baseline)
            chosen, reason = research.choose_hypothesis(
                baseline, history, observations, has_repair=bool(scope["repair_image"])
            )
            if chosen:
                break
        else:
            return None, reason
        area, rationale, candidate = chosen
        suggest_from_observations(self.store, project, observations)
        plan = protocol.new_plan(
            adaptive=scope,
            observations=[row for row in observations if row["answered"]],
            approved=approved_descriptors(self.store, project),
            prior_cases=prior,
        )
        plan["registered_at"] = now()
        plan["hypothesis"] = {
            "change": area,
            "rationale": rationale,
            "evidence_ids": [row["id"] for row in observations if not row["passed"]][-12:],
            "falsifier": "matched_regression_or_no_repeatable_quality_gain",
        }
        plan["preregistration"] = research.preregistration(plan, baseline, candidate)
        with self.store._write():
            if not self.settings(project)["enabled"]:
                return None, "disabled"
            key = uuid4().hex
            row = self.db.execute(
                """INSERT INTO local_experiments
                (id,project,fingerprint,plan,baseline,candidate,area,hypothesis,model,model_digest,revision,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *""",
                (
                    key,
                    project,
                    identity({"scope": scope, "baseline": baseline, "candidate": candidate}),
                    packed(plan),
                    packed(baseline),
                    packed(candidate),
                    area,
                    rationale,
                    scope["model"],
                    scope["model_digest"],
                    scope["revision"],
                    now(),
                ),
            ).fetchone()
            self.store._audit("learning", "study_registered", {"project": project, "id": key})
            return study(row), None

    def reserve(self, experiment, step):
        """Atomically charge the full maximum before dispatch, including a crash-uncertain attempt."""
        project, key = experiment["project"], experiment["id"]
        limit = experiment["plan"]["scope"]["limits"]
        with self.store._write():
            settings = self.settings(project)
            if not settings["enabled"]:
                return "disabled"
            if settings["reserved_tokens"] + limit["tokens"] > settings["daily_tokens"]:
                return "daily_budget"
            existing = self.db.execute(
                "SELECT attempts,receipt FROM local_learning_steps WHERE experiment=? AND step=?", (key, step)
            ).fetchone()
            if existing and existing["receipt"] is not None:
                raise LearningError("conflict")
            if existing and existing["attempts"] >= limit["attempts"]:
                self.finish(experiment, "inconclusive", "interrupted_attempts", None)
                return "interrupted_attempts"
            self.db.execute(
                "UPDATE local_learning_settings SET reserved_tokens=?,budget_day=?,last_served=? WHERE project=?",
                (settings["reserved_tokens"] + limit["tokens"], now()[:10], now(), project),
            )
            self.db.execute(
                """INSERT INTO local_learning_steps(experiment,step,attempts) VALUES(?,?,1)
                          ON CONFLICT(experiment,step) DO UPDATE SET attempts=attempts+1""",
                (key, step),
            )
            return None

    def checkpoint(self, experiment, step, receipt):
        with self.store._write():
            cursor = self.db.execute(
                "UPDATE local_learning_steps SET receipt=? WHERE experiment=? AND step=? AND receipt IS NULL",
                (packed(receipt), experiment["id"], step),
            )
            if not cursor.rowcount:
                raise LearningError("conflict")
            if (step + 1) % len(protocol.ARMS):
                return
            complete = step + 1 == len(protocol.STEPS)
            state, reason, metrics = protocol.compare(
                self.receipts(experiment["id"]), experiment, partial=not complete
            )
            self.finish(experiment, state or "running", reason, metrics)

    def finish(self, experiment, state, reason, metrics):
        self.db.execute(
            "UPDATE local_experiments SET state=?,reason=?,metrics=?,updated_at=? WHERE id=?",
            (state, reason, packed(metrics) if metrics else None, now(), experiment["id"]),
        )
        if state != "running":
            self.store._audit(
                "learning",
                "study_finished",
                {"id": experiment["id"], "project": experiment["project"], "state": state, "reason": reason},
            )
