"""Bind public searches and reviewed research to their originating conversation turns."""

from .store import decoded, now, packed

_FAILURES = {
    "denied": "The administrator declined the web check.",
    "expired": "The web check approval expired. Send the question again to request a new review.",
    "invalidated": "The web integration or approval changed. Send the question again to request a new review.",
    "interrupted": "The web check was interrupted. Send the question again to request a new review.",
}


def combine_research_usage(previous, collected):
    keys = ("calls", "uncertain_calls", "input_tokens", "output_tokens", "total_tokens", "cost_usd", "elapsed_ms")
    provider = previous.get("provider_usage", {})
    return dict(previous, **{key: previous.get(key, 0) + collected.get(key, 0) for key in keys},
                provider_usage={key: provider.get(key, 0) + value
                                for key, value in collected["provider_usage"].items()})


def review_changed(conversations, receipt, *, answer=None):
    """Called in the receipt writer's transaction, including for the first pending review."""
    if receipt["capability"] != "research.run":
        return
    db = conversations._db
    assert db.in_transaction
    run_id = receipt["id"]
    row = db.execute("""SELECT r.status,r.plan,r.usage FROM conversation_runs r JOIN conversations c ON c.id=r.conversation
        WHERE r.id=? AND c.project=? AND r.status IN ('running','cancelled') AND json_extract(r.plan,'$.strategy')='research'""",
        (run_id, receipt["project"])).fetchone()
    if row is None:
        return
    current = decoded(row, "plan", "usage")
    plan = current["plan"]
    plan["approval"] = {key: value for key, value in receipt.items() if key not in {"result", "error"}}
    db.execute("UPDATE conversation_runs SET plan=?,updated_at=? WHERE id=?", (packed(plan), now(), run_id))
    if row["status"] == "cancelled":
        # Reflect a late receipt in the plan, but never reopen the turn or append a reply.
        return
    status = receipt["status"]
    conversations._event(run_id, "research.review", {"status": status, "approval": run_id})
    if status in {"pending", "executing"}:
        return
    _resolve_research(conversations, current, run_id, status, receipt.get("result"), receipt.get("error"),
                      answer, direct=False)


def finish_search(conversations, item, report, error, answer):
    """Finalize one direct search without an approval, even when the reader returned after cancellation."""
    db = conversations._db
    assert db.in_transaction
    run_id = item["id"]
    row = db.execute("""SELECT r.status,r.plan,r.usage FROM conversation_runs r JOIN conversations c ON c.id=r.conversation
        WHERE r.id=? AND c.project=? AND r.status IN ('running','cancelled') AND json_extract(r.plan,'$.strategy')='research'
        AND json_extract(r.plan,'$.web_search.status')='executing'""", (run_id, item["project"])).fetchone()
    if row is None:
        return None
    current = decoded(row, "plan", "usage")
    plan = current["plan"]
    search = plan["web_search"]
    if current["status"] == "cancelled":
        error = {"code": "chat_cancelled"}
    status = "failed" if error else "completed"
    search["status"] = status
    if error:
        search["error"] = {"code": error["code"]}
    db.execute("UPDATE conversation_runs SET plan=?,updated_at=? WHERE id=?", (packed(plan), now(), run_id))
    if current["status"] == "cancelled":
        return status
    if status == "completed":
        note_id = conversations._store._insert_note(item["project"], "private", "user", report["title"],
                                                    report["report"], "document")
        report = dict(report, note_id=note_id)
    conversations._event(run_id, "research.search", {"status": status})
    _resolve_research(conversations, current, run_id, status, report, error, answer, direct=True)
    return status


def _resolve_research(conversations, current, run_id, status, report, failure, answer, *, direct):
    plan = current["plan"]
    if status == "completed":
        collected = (report.get("trace") or {}).get("model_usage")
        usage = combine_research_usage(current["usage"], collected) if collected else None
        result = {"answer": answer, "sources": report["sources"], "simulated": False,
                  "research": {"method": report["method"], "note_id": report["note_id"]}}
        if direct:
            result["research"].update(mode="direct", unavailable=report["unavailable"],
                                      independent_hosts=report["independent_hosts"])
        else:
            result["research"]["approval"] = run_id
        result["research"].update({key: report[key] for key in ("trace", "assessment") if key in report})
        if plan.get("public_subquestion"):
            result["research"]["scope"] = "public_subquestion"
            result["research"]["request_coverage"] = "partial"
            notice = ("נבדקה השאלה הציבורית שאושרה. התאמת הממצאים לנסיבות האישיות נותרה פתוחה."
                      if any("\u0590" <= ch <= "\u05ff" for ch in plan["public_subquestion"]) else
                      "This check covers the approved public question. Its application to your circumstances remains open.")
            result["answer"] = notice + "\n\n" + answer
        conversations._finish(run_id, "completed", result, None, usage, None)
    else:
        message = (failure or {}).get("message") or _FAILURES.get(status, "The web check failed.")
        error = {"code": "research_" + status, "message": message, "retryable": False}
        provider_error = (failure or {}).get("code")
        if "trace" in (failure or {}):
            error["trace"] = failure["trace"]
        if status == "failed" and provider_error in {"search_unavailable", "weather_unavailable", "no_sources",
                                                      "provider_unavailable", "provider_http_error", "timeout"}:
            error["code"] = "research_" + provider_error
        collected = (error.get("trace") or {}).get("model_usage")
        usage = combine_research_usage(current["usage"], collected) if collected else None
        conversations._finish(run_id, "failed", None, error, usage, None)


def expire_review(conversations, project, conversation):
    """Resolve an elapsed review before reading progress or accepting the next turn."""
    store, db = conversations._store, conversations._db
    with store._lock:
        expired = db.execute("""SELECT a.id FROM conversation_runs r
            JOIN integration_approvals a ON a.id=r.id
            WHERE r.conversation=? AND a.project=? AND r.status='running' AND a.status='pending'
            AND a.expires_at<=?""", (conversation, project, now())).fetchone()
        if expired:
            with store._write():
                row = db.execute("""UPDATE integration_approvals SET status='expired'
                    WHERE id=? AND status='pending' AND expires_at<=? RETURNING *""",
                    (expired["id"], now())).fetchone()
                if row is not None:
                    review_changed(conversations, _receipt(row))


def _receipt(row):
    receipt = decoded(row, "arguments", "destinations", "result", "error")
    receipt.pop("epoch")
    return receipt


def cancel_review(conversations, project, conversation, run_id, actor):
    with conversations._store._write():
        row = conversations._run_row(project, conversation, run_id, "r.plan,r.status")
        plan = decoded(row, "plan")["plan"]
        if not plan or plan.get("strategy") != "research" or row["status"] != "running":
            return False
        if plan.get("approval", {}).get("status") == "pending" and conversations._db.execute(
                """UPDATE integration_approvals SET status='invalidated'
                   WHERE project=? AND id=? AND status='pending'""", (project, run_id)).rowcount:
            plan["approval"]["status"] = "invalidated"
            conversations._db.execute("UPDATE conversation_runs SET plan=? WHERE id=?", (packed(plan), run_id))
        conversations._finish(run_id, "cancelled", None, None, None, actor)
        return True
