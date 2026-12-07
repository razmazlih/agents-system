"""Bounded data-only case proposals for the exploratory cohort."""

from collections import Counter

from lab.dynamic.cohort import families
from memory.store import decoded, now, packed

from .contracts import LearningError, identity
from .proposal_contract import VERSION, descriptor
from .proposal_verifier import validate_descriptor


def proposals(store, project, *, approved_only=False):
    condition = " AND state='approved'" if approved_only else ""
    with store._lock:
        rows = store._db.execute(
            "SELECT * FROM local_case_proposals WHERE project=? AND version=?"
            + condition
            + " ORDER BY created_at DESC,id",
            (project, VERSION),
        )
        return [decoded(row, "descriptor", "validation") for row in rows]


def approved_descriptors(store, project):
    return [
        {"id": row["id"], "descriptor": row["descriptor"]}
        for row in proposals(store, project, approved_only=True)
    ]


def propose(store, project, value, source):
    spec = descriptor(value)
    key = identity({"version": VERSION, "descriptor": spec})
    with store._write():
        row = store._db.execute(
            "SELECT * FROM local_case_proposals WHERE project=? AND id=?", (project, key)
        ).fetchone()
        if row is None:
            count = store._db.execute(
                "SELECT count(*) FROM local_case_proposals WHERE project=?", (project,)
            ).fetchone()[0]
            if count >= 64:
                raise LearningError("capacity")
            row = store._db.execute(
                """INSERT INTO local_case_proposals(project,id,version,descriptor,source,created_at)
                VALUES(?,?,?,?,?,?) RETURNING *""",
                (project, key, VERSION, packed(spec), source, now()),
            ).fetchone()
            store._audit(source, "learning.case_proposed", {"project": project, "proposal": key})
        return decoded(row, "descriptor", "validation")


def suggest_from_observations(store, project, observations):
    gaps = Counter(row["family"] for row in observations if not row["passed"])
    if not gaps:
        return
    family_id, _ = gaps.most_common(1)[0]
    if family_id == 2:
        spec = {"family": 2, "variation": "partial_correction", "difficulty": "hard"}
    else:
        family = next(f for f in families() if f.number == family_id)
        spec = {
            "family": "new",
            "variation": ("cross_record_" + family.slug.replace("-", "_"))[:40],
            "difficulty": "medium",
            "composition": {"families": [family_id, 2], "operation": "reconcile"},
        }
    try:
        propose(store, project, spec, "learning")
    except LearningError as error:
        if error.code != "capacity":
            raise


def review(store, project, key, action):
    with store._write():
        row = store._db.execute(
            "SELECT * FROM local_case_proposals WHERE project=? AND id=?", (project, key)
        ).fetchone()
        if row is None:
            raise LearningError("not_found")
        row = decoded(row, "descriptor", "validation")
        if row["version"] != VERSION or key != identity(
            {"version": VERSION, "descriptor": row["descriptor"]}
        ):
            raise LearningError("conflict")
        state, validation, reason = row["state"], row["validation"], None
        if action == "validate" and state == "proposed":
            validation = validate_descriptor(row["descriptor"])
            if validation["verifier"] is None:
                reason = "verifier_unavailable"
            elif _supported(validation):
                state = "validated"
            else:
                state, reason = "rejected", "controls_failed"
        elif action == "approve" and state == "validated" and _supported(validation):
            state = "approved"
        elif action == "reject" and state in ("proposed", "validated", "approved"):
            state, reason = "rejected", "operator_rejected"
        else:
            raise LearningError("conflict")
        updated = store._db.execute(
            """UPDATE local_case_proposals SET state=?,validation=?,reason=?
            WHERE project=? AND id=? RETURNING *""",
            (state, packed(validation) if validation else None, reason, project, key),
        ).fetchone()
        store._audit(
            "admin", "learning.case_reviewed", {"project": project, "proposal": key, "action": action}
        )
        return decoded(updated, "descriptor", "validation")


def _supported(validation):
    return (
        bool(validation)
        and validation["version"] == VERSION
        and validation["verifier"] == "document_history_v1"
        and validation["checks"].keys() == {"known_good", "broken", "semantic", "cosmetic"}
        and all(value is True for value in validation["checks"].values())
    )
