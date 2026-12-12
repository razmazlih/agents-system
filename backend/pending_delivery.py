"""Issue links for retained conversation builds without a browser session."""

import asyncio
import logging
import sqlite3

from execution.protocol import ExecutionError


logger = logging.getLogger(__name__)
POLL_SECONDS = 15
_BATCH_SIZE = 8
_WAIT_CODES = {"delivery_capacity", "delivery_unavailable", "broker_unavailable"}


async def reopen_delivery(broker, store, project, conversation, run_id, expected):
    result = await broker.call(project, "engineering.reopen", {
        "conversation": conversation, "revision": expected["revision"],
    })
    keys = ("revision", "sha256", "source_sha256")
    if not result.get("download_url") or any(result.get(key) != expected.get(key) for key in keys):
        raise ExecutionError("digest_mismatch", "The restored artifact differs from the delivered revision.")
    if expected.get("status") == "waiting_for_delivery":
        store.resolve_delivery(project, conversation, run_id, result)
    return result


async def publish_pending_deliveries(broker, store):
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
                                      row["id"], row["delivery"])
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
