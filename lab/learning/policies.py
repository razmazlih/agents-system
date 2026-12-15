"""Scoped execution policies promoted separately from the research champion."""

from uuid import uuid4

from memory.store import decoded, now, packed

from strategy_contract import DynamicStrategy, SINGLE_AGENT_STRATEGY

from .contracts import LearningError, bounded, identity, matching
from .protocol import SIZES, check_registration, STAGES
from .research import RULE

KEY = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"
MODEL = r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}"
SHA = r"[a-f0-9]{40}"


VERSION = 1
# Distinct protected comparisons and independent administrator review for each entry path.
AUTO_GRAPH_PATH = "auto_deep_graph"
FAMILIES = frozenset(range(1, 11))
HOST_FIELDS = ("os", "arch", "cpu_cores", "ram_mib", "vram_mib", "device_digest")
_HASH = r"[a-f0-9]{64}"
_HISTORY_LIMIT = 48
_SCOPE_FIELDS = {"path", "family", "language", "context_tokens", "max_tokens", "timeout_seconds", "hardware"}
_RECEIPT_FIELDS = {
    "source",
    "dataset_digest",
    "evaluator_digest",
    "preregistration_digest",
    "baseline_digest",
    "candidate_digest",
    "pairs",
    "gains",
    "regressions",
    "security_losses",
    "unanswered",
    "binding_digest",
    "comparisons",
}


def _strategy(variant):
    if (
        type(variant) is not dict
        or set(variant) != {"version", "mode", "settings"}
        or type(variant["version"]) is not int
        or variant["version"] != 1
    ):
        raise LearningError("invalid_input")
    if variant["mode"] == "dynamic":
        try:
            return DynamicStrategy.from_data(variant["settings"])
        except ValueError:
            raise LearningError("invalid_input") from None
    if variant["mode"] == "single_agent" and variant["settings"] is None:
        return SINGLE_AGENT_STRATEGY
    raise LearningError("invalid_input")


def evidence_binding(project, experiment, scope):
    """Public commitment independently reproduced by the evaluator and local reviewer."""
    return identity(
        {
            "version": VERSION,
            "project": project,
            "experiment": experiment["id"],
            "scope": scope,
            "baseline": experiment["baseline"],
            "candidate": experiment["candidate"],
        }
    )


def _validate_scope(scope):
    if (
        type(scope) is not dict
        or scope.keys() != _SCOPE_FIELDS
        or scope["path"] not in ("conversation", AUTO_GRAPH_PATH)
        or type(scope["family"]) is not int
        or scope["family"] not in FAMILIES
        or scope["language"] not in ("en", "he")
    ):
        raise LearningError("invalid_input")
    bounded(scope["context_tokens"], 512, 2_000_000)
    bounded(scope["max_tokens"], 1, 96_000)
    bounded(scope["timeout_seconds"], 5, 900)
    host = scope["hardware"]
    if type(host) is not dict or set(host) != set(HOST_FIELDS):
        raise LearningError("invalid_input")
    for key in ("os", "arch"):
        matching(host[key], KEY)
        if host[key].lower() == "unknown":
            raise LearningError("invalid_input")
    matching(host["device_digest"], _HASH)
    bounded(host["cpu_cores"], 1, 2048)
    bounded(host["ram_mib"], 1, 16_777_216)
    bounded(host["vram_mib"], 0, 16_777_216)


def _validate_evidence(evidence):
    if (
        type(evidence) is not dict
        or evidence.keys() != _RECEIPT_FIELDS
        or evidence["source"] != "protected_real_tasks"
    ):
        raise LearningError("invalid_input")
    digests = [
        matching(evidence[key], _HASH)
        for key in (
            "dataset_digest",
            "evaluator_digest",
            "preregistration_digest",
            "baseline_digest",
            "candidate_digest",
        )
    ]
    if len(set(digests)) != len(digests):
        raise LearningError("invalid_input")
    paired = bounded(evidence["pairs"], 30, 10_000)
    matching(evidence["binding_digest"], _HASH)
    comparisons = bounded(evidence["comparisons"], 1, 10_000)
    gains = bounded(evidence["gains"], 11, paired)
    # Zero discordant losses gives exact two-sided p = 2 / 2**gains.
    # Apply Bonferroni across the preregistered family with integer arithmetic.
    if 2000 * comparisons >= 2**gains:
        raise LearningError("invalid_input")
    for key in ("regressions", "security_losses", "unanswered"):
        bounded(evidence[key], 0, 0)


def _verified_study(experiment):
    if (
        not experiment
        or experiment["state"] != "reviewable"
        or experiment["reason"] != "repeatable_quality_gain"
        or not experiment["metrics"]
    ):
        return False
    plan = experiment["plan"]
    if type(plan) is not dict or plan.get("adaptive") != 2:
        return False
    if plan.get("rule") != RULE:
        return False
    try:
        check_registration(experiment)
    except LearningError:
        return False
    alpha = RULE["alpha"]
    metrics = experiment["metrics"]
    veto = ("regressions", "security_losses", "baseline_unanswered", "candidate_unanswered")
    for stage in STAGES:
        row = metrics.get(stage) if type(metrics) is dict else None
        if (
            type(row) is not dict
            or row.get("paired") != SIZES[stage]
            or any(row.get(key) != 0 for key in veto)
        ):
            return False
    if not (metrics["diagnostic"].get("gains") or metrics["reference"].get("gains")):
        return False
    for stage in ("development", "fresh"):
        row = metrics[stage]
        gains, probability = row.get("gains"), row.get("exact_mcnemar_p")
        if (
            type(gains) is not int
            or not 1 <= gains <= SIZES[stage]
            or type(probability) not in (int, float)
            or not 0 <= probability <= alpha
            or 2 / 2**gains > alpha
            or any(not row.get(f"{arm}_dynamic") for arm in ("baseline", "candidate"))
        ):
            return False
    return metrics["regressions"].get("candidate_passed") == SIZES["regressions"]


def research_eligibility(experiment):
    """Project a study's prerequisites without granting runtime authority."""
    try:
        for arm in ("baseline", "candidate"):
            _strategy(experiment[arm])
    except (LearningError, KeyError):
        return {"status": "research_only", "reason": "unsupported_runtime_strategy"}
    if not _verified_study(experiment):
        return {"status": "blocked", "reason": "full_study_required"}
    registered = experiment["plan"].get("scope", {})
    if not registered.get("hardware", {}).get("device_digest"):
        return {"status": "blocked", "reason": "hardware_identity_required"}
    return {"status": "eligible_for_review", "reason": "protected_attestation_required"}


def _check_registered_scope(experiment, scope):
    registered = experiment["plan"]["scope"]
    limits = registered["limits"]
    if (
        registered["hardware"] != scope["hardware"]
        or any(registered[key] != scope[key] for key in ("revision", "model", "model_digest"))
        or (limits["tokens"], limits["seconds"], limits["context_tokens"])
        != (scope["max_tokens"], scope["timeout_seconds"], scope["context_tokens"])
    ):
        raise LearningError("conflict")
    for stage in ("development", "fresh"):
        if not any(
            row["family"] == scope["family"] and row["language"] == scope["language"] and row["paired"] > 0
            for row in experiment["metrics"][stage].get("strata", [])
        ):
            raise LearningError("conflict")


def study(row):
    return decoded(row, "plan", "baseline", "candidate", "metrics") if row else None


def _policy(row):
    return decoded(row, "scope", "baseline", "candidate", "evidence") if row else None


class RuntimePolicies:
    def __init__(self, store, strategy):
        self.default_strategy = strategy.as_data()
        self.store = store
        self.db = store._db

    def _experiment(self, project, key):
        return study(
            self.db.execute(
                "SELECT * FROM local_experiments WHERE project=? AND id=?", (project, key)
            ).fetchone()
        )

    def _active(self, project, scope_key):
        return _policy(
            self.db.execute(
                "SELECT * FROM local_runtime_policies WHERE project=? AND scope_key=? AND state='active'",
                (project, scope_key),
            ).fetchone()
        )

    def list(self, project):
        with self.store._lock:
            return [
                _policy(row)
                for row in self.db.execute(
                    "SELECT * FROM local_runtime_policies WHERE project=? ORDER BY created_at DESC LIMIT ?",
                    (project, _HISTORY_LIMIT),
                )
            ]

    def stage(self, project, experiment_id, scope, evidence):
        _validate_scope(scope)
        _validate_evidence(evidence)
        with self.store._write():
            experiment = self._experiment(project, experiment_id)
            if not _verified_study(experiment):
                raise LearningError("conflict")
            baseline, candidate = (_strategy(experiment[arm]).as_data() for arm in ("baseline", "candidate"))
            if baseline == candidate:
                raise LearningError("invalid_input")
            scope = {
                **scope,
                "revision": matching(experiment["revision"], SHA),
                "model": matching(experiment["model"], MODEL),
                "model_digest": matching(experiment["model_digest"], "sha256:" + _HASH),
            }
            _check_registered_scope(experiment, scope)
            if evidence_binding(project, experiment, scope) != evidence["binding_digest"]:
                raise LearningError("invalid_input")
            scope_key = identity(scope)
            existing = _policy(
                self.db.execute(
                    "SELECT * FROM local_runtime_policies WHERE project=? AND candidate_digest=?",
                    (project, evidence["candidate_digest"]),
                ).fetchone()
            )
            if existing:
                if (
                    existing["scope_key"] != scope_key
                    or existing["experiment"] != experiment_id
                    or existing["scope"]["default_strategy"] != self.default_strategy
                    or existing["evidence"] != evidence
                ):
                    raise LearningError("conflict")
                return existing
            previous = self._active(project, scope_key)
            incumbent = previous["candidate"] if previous else self.default_strategy
            if (
                baseline != incumbent
                or previous
                and previous["scope"]["default_strategy"] != self.default_strategy
            ):
                raise LearningError("baseline_mismatch")
            scope["default_strategy"] = self.default_strategy
            previous_id = previous["id"] if previous else None
            digest = identity(
                {
                    "version": VERSION,
                    "project": project,
                    "experiment": experiment_id,
                    "scope": scope,
                    "baseline": baseline,
                    "candidate": candidate,
                    "evidence": evidence,
                    "previous": previous_id,
                }
            )
            if (
                self.db.execute(
                    "SELECT COUNT(*) FROM local_runtime_policies WHERE project=?", (project,)
                ).fetchone()[0]
                >= _HISTORY_LIMIT
            ):
                raise LearningError("capacity")
            policy_id = uuid4().hex
            row = self.db.execute(
                """INSERT INTO local_runtime_policies
                (id,project,experiment,scope_key,scope,baseline,candidate,evidence,candidate_digest,review_digest,previous,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *""",
                (
                    policy_id,
                    project,
                    experiment_id,
                    scope_key,
                    packed(scope),
                    packed(baseline),
                    packed(candidate),
                    packed(evidence),
                    evidence["candidate_digest"],
                    digest,
                    previous_id,
                    now(),
                ),
            ).fetchone()
            self.store._audit("admin", "runtime_policy_staged", {"project": project, "id": policy_id})
            return _policy(row)

    def review(self, project, key, digest, action):
        states = {
            "approve": ("pending", "held"),
            "rollback": ("active",),
            "revoke": ("active", "held", "pending", "superseded"),
        }
        with self.store._write():
            original = _policy(
                self.db.execute(
                    "SELECT * FROM local_runtime_policies WHERE project=? AND id=?", (project, key)
                ).fetchone()
            )
            if not original:
                raise KeyError("Policy unavailable")
            if original["review_digest"] != digest or original["state"] not in states[action]:
                raise LearningError("conflict")
            if action == "approve":
                current = self._active(project, original["scope_key"])
                exp = self._experiment(project, original["experiment"])
                expected = original["previous"] if original["state"] == "pending" else None
                if (
                    not _verified_study(exp)
                    or (current["id"] if current else None) != expected
                    or original["scope"]["default_strategy"] != self.default_strategy
                ):
                    raise LearningError("conflict")
                scope = {k: v for k, v in original["scope"].items() if k != "default_strategy"}
                _check_registered_scope(exp, scope)
                _validate_evidence(original["evidence"])
                bound_review = identity(
                    {
                        "version": VERSION,
                        "project": project,
                        "experiment": original["experiment"],
                        "scope": original["scope"],
                        "baseline": original["baseline"],
                        "candidate": original["candidate"],
                        "evidence": original["evidence"],
                        "previous": original["previous"],
                    }
                )
                if (
                    bound_review != digest
                    or identity(scope) != original["scope_key"]
                    or any(
                        _strategy(exp[arm]).as_data() != original[arm] for arm in ("baseline", "candidate")
                    )
                    or evidence_binding(project, exp, scope) != original["evidence"]["binding_digest"]
                ):
                    raise LearningError("conflict")
                if current:
                    self.db.execute(
                        "UPDATE local_runtime_policies SET state='superseded' WHERE id=?", (current["id"],)
                    )
            state = {"approve": "active", "rollback": "rolled_back", "revoke": "revoked"}[action]
            self.db.execute("UPDATE local_runtime_policies SET state=? WHERE id=?", (state, key))
            if action == "rollback" and original["previous"]:
                self.db.execute(
                    "UPDATE local_runtime_policies SET state='active' WHERE id=? AND state='superseded'",
                    (original["previous"],),
                )
            self.store._audit("admin", "runtime_policy_" + state, {"project": project, "id": key})
            return {**original, "state": state}

    def resolve(self, project, scope, default):
        with self.store._lock:
            policy = self._active(project, identity(scope))
            if not policy or policy["scope"]["default_strategy"] != default.as_data():
                return None
            return {
                "id": policy["id"],
                "version": VERSION,
                "scope": policy["scope"],
                "settings": policy["candidate"],
            }
