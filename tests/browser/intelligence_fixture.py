"""Disposable local ledger rows for exercising Intelligence over real HTTP and SQLite."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import json

from backend.app import create_app


def create_intelligence_fixture(settings):
    app = create_app(settings)
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def seeded(application):
        async with lifespan(application):
            seed(application.state.store)
            yield

    app.router.lifespan_context = seeded
    return app


def seed(store):
    rows = [
        (1, "completed", {"elapsed_ms": 13500, "total_tokens": 680, "cost_usd": 0, "calls": 2}),
        (2, "completed", {"elapsed_ms": 7900, "total_tokens": 220, "cost_usd": 0, "calls": 1}),
        (2, "failed", {"elapsed_ms": 6100, "total_tokens": 110, "cost_usd": 0, "calls": 1}),
        (3, "completed", {"elapsed_ms": 44900, "total_tokens": 1024, "cost_usd": 0, "calls": 3}),
        (3, "completed", {"elapsed_ms": 5800, "total_tokens": 140, "cost_usd": 0, "calls": 1}),
        (3, "cancelled", {}),
        (3, "interrupted", {}),
        (4, "failed", {"elapsed_ms": 4900, "calls": 1}),
        (4, "completed", {"elapsed_ms": 9900, "total_tokens": 450, "cost_usd": 0, "calls": 1}),
        (5, "completed", {"elapsed_ms": 16300, "total_tokens": 340, "cost_usd": 0, "calls": 1}),
        (5, "completed", {"elapsed_ms": 46500, "total_tokens": 492, "cost_usd": 0, "calls": 5}),
        (5, "failed", {"elapsed_ms": 2500, "calls": 1}),
        (9, "completed", {}),
    ]
    for index, (days, status, usage) in enumerate(rows):
        task = f"visual-fixture-{index}"
        store.create_task(task, "fixture-visual", "Synthetic screen-validation record")
        date = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="microseconds")
        if index == 0:
            store.add_event(task, "model.call", {"provider": "mock", "simulated": True})
        with store._write():
            store._db.execute(
                "UPDATE tasks SET status=?, usage=?, created_at=?, updated_at=? WHERE id=?",
                (status, json.dumps(usage), date, date, task),
            )
