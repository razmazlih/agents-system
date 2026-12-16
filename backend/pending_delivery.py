"""Issue links for retained conversation builds without a browser session."""

import asyncio
import logging
import sqlite3

from execution.protocol import ExecutionError


logger = logging.getLogger(__name__)
POLL_SECONDS = 15
_BATCH_SIZE = 8
_WAIT_CODES = {"delivery_capacity", "delivery_unavailable", "broker_unavailable"}


async def reopen_delivery(broker, store, project, conversation, run_id, expected, *, memory=None, project_scope=None):
    result = await broker.call(project, "engineering.reopen", {
        "conversation": project_scope or conversation, "revision": expected["revision"],
    })
    keys = ("revision", "sha256", "source_sha256")
    if not result.get("download_url") or any(result.get(key) != expected.get(key) for key in keys):
        raise ExecutionError("digest_mismatch", "The restored artifact differs from the delivered revision.")
    if expected.get("status") == "waiting_for_delivery":
        store.resolve_delivery(project, conversation, run_id, result)
        if memory is not None:
            try:
                run = store.run(project, conversation, run_id)
                if ((run.get("result") or {}).get("completion") or {}).get("status") == "verified":
                    memory.record_outcome(run, result=run["result"])
            except (sqlite3.Error, KeyError, ValueError, TypeError):
                logger.warning("Could not record the optional delivery lesson for %s", run_id)
    return result


async def publish_pending_deliveries(broker, store, *, memory=None):
    """Process small batches outside the conversation and model schedulers."""
    cursor = 0
    while True:
        await asyncio.sleep(POLL_SECONDS)
        try:
            rows = await asyncio.to_thread(store.pending_deliveries, cursor, _BATCH_SIZE)
        except sqlite3.OperationalError:
            logger.warning("Could not read the pending delivery queue")
            continue
        if not rows:
            cursor = 0
            continue
        for row in rows:
            try:
                await reopen_delivery(broker, store, row["project"], row["conversation"],
                                      row["id"], row["delivery"], memory=memory, project_scope=row.get("project_scope"))
            except ExecutionError as error:
                if error.code in _WAIT_CODES:
                    # Try the same revision next time. No resource was reserved.
                    break
                if error.code != "revision_unavailable":
                    logger.warning("Pending delivery %s remains unpublished (%s)", row["id"], error.code)
            except KeyError:
                # The conversation can be removed while the broker request is in flight.
                pass
            except sqlite3.OperationalError:
                logger.warning("Could not persist pending delivery %s", row["id"])
                break
            cursor = row["position"]
        if len(rows) < _BATCH_SIZE:
            cursor = 0
