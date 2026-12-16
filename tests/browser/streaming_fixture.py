"""Deterministic provider whose second chunk waits for a browser assertion."""

import asyncio
import json
from unittest.mock import patch

import httpx
from fastapi import Header, HTTPException

from backend.app import create_app
from models import Gateway


def create_streaming_fixture(settings):
    release = asyncio.Event()
    retry_started = asyncio.Event()
    calls = 0
    config = dict(settings, MODEL_PROVIDER="local", MODEL_LOCAL_NAME="stream-fixture",
                  MODEL_LOCAL_URL="http://127.0.0.1:1/v1", RELAY_AUTOMATIONS_DISABLED="1")

    class HeldResponse(httpx.AsyncByteStream):
        def __init__(self, turn):
            self.turn = turn

        async def __aiter__(self):
            # The second answer reaches its output limit. The third call corrects it.
            first = "### תיקון\n\n* **יתרון** עם **" if self.turn == 3 else "### שלום\n\n* **יתרון** עם **"
            for text, finish in ((first, None), ("עולם**", "length" if self.turn == 2 else "stop")):
                frame = {"model": "stream-fixture", "choices": [{"index": 0, "delta": {"content": text},
                                                                 "finish_reason": finish}]}
                yield ("data: " + json.dumps(frame) + "\n\n").encode()
                if finish is None:
                    if self.turn == 3:
                        retry_started.set()
                    await asyncio.wait_for(release.wait(), timeout=45)
            yield b"data: [DONE]\n\n"

    def respond(request):
        nonlocal calls
        payload = json.loads(request.content)
        user = payload["messages"][-1]["content"]
        if "בקשת מימון הוגשה" in user:
            assert payload["stream"] is False
            data = json.loads(user) if user.startswith("{") else {}
            if "candidate" in data:
                assert "בקשת מימון הוגשה" in data["task"]
                content = json.dumps({"grounding": "fail" if data["candidate"] == "המימון אושר." else "pass"})
            else:
                content = "הבקשה הוגשה וטרם אושרה." if "correction" in data else "המימון אושר."
            return httpx.Response(200, json={"model": "stream-fixture", "choices": [
                {"message": {"content": content}, "finish_reason": "stop"},
            ], "usage": {"prompt_tokens": 24, "completion_tokens": 9}})
        if "מה המספר ברשומה? ענה במספר בלבד." in payload["messages"][-1]["content"]:
            assert payload["stream"] is False
            return httpx.Response(200, json={"model": "stream-fixture", "choices": [
                {"message": {"content": "התשובה היא 42."}, "finish_reason": "stop"},
            ], "usage": {"prompt_tokens": 8, "completion_tokens": 5}})
        assert payload["stream"] is True
        calls += 1
        release.clear()
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=HeldResponse(calls))

    gateway = Gateway.from_env(config, transport=httpx.MockTransport(respond))
    with patch("backend.app.Gateway.from_env", return_value=gateway):
        app = create_app(config)

    @app.post("/fixture/release")
    async def release_chunk(authorization: str = Header()):
        if authorization != "Bearer " + settings["ADMIN_TOKEN"]:
            raise HTTPException(status_code=403)
        release.set()
        return {"released": True}

    @app.get("/fixture/retry-started")
    async def wait_for_retry(authorization: str = Header()):
        if authorization != "Bearer " + settings["ADMIN_TOKEN"]:
            raise HTTPException(status_code=403)
        await asyncio.wait_for(retry_started.wait(), timeout=10)
        return {"started": True}

    # Match the test-only controls before the static UI mounted at the root.
    app.router.routes.insert(0, app.router.routes.pop())
    app.router.routes.insert(0, app.router.routes.pop())
    return app
