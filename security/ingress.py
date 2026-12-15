"""Single-tenant role keys and bounded, same-origin browser ingress."""

import asyncio
from collections import OrderedDict
import logging
import re
import time
from uuid import uuid4

from fastapi import HTTPException, Request
from starlette._utils import get_route_path
from starlette.responses import JSONResponse
from .credentials import Access


logger = logging.getLogger("uvicorn.error")
_REQUEST_ID = re.compile(r"[a-f0-9]{32}")
_RUN_READ = re.compile(r"/api/projects/[^/]+/conversations/[a-f0-9]{32}/runs/[a-f0-9]{32}(?:/stream)?")


def _content_security_policy(request, path, response, *, compose_port=None):
    styles = b"style-src 'self'; "
    shell = (path in {"/", "/index.html"}
             and request.method in {"GET", "HEAD"}
             and response["status"] == 200
             and any(name == b"content-type" and value.split(b";", 1)[0] == b"text/html"
                     for name, value in response["headers"]))
    if shell:
        from . import mac_login

        if (mac_login.canonical_loopback_request(
                request, compose_port or 8780, compose=compose_port is not None)
                and request.headers.getlist("sec-fetch-site") in ([], ["none"], ["same-origin"])
                and request.headers.getlist("sec-fetch-dest") in ([], ["document"])):
            styles = b"style-src 'self' 'unsafe-inline'; style-src-attr 'none'; "
    return (b"default-src 'self'; script-src 'self'; " + styles
            + b"connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


async def _bounded_body(receive, reject, limit):
    chunks = bytearray()
    deadline = asyncio.get_running_loop().time() + 15
    while True:
        try:
            async with asyncio.timeout_at(deadline):
                message = await receive()
        except TimeoutError:
            await reject(408, "Request body deadline exceeded")
            return None
        if message["type"] == "http.disconnect":
            return None
        piece = message.get("body", b"")
        if len(chunks) + len(piece) > limit:
            await reject(413, "Request is too large")
            return None
        chunks.extend(piece)
        if not message.get("more_body"):
            return bytes(chunks)


class Windows:
    def __init__(self):
        self.clients = OrderedDict()

    def allowed(self, key, maximum):
        now = time.monotonic()
        start, count = self.clients.get(key, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        self.clients[key] = (start, count + 1)
        self.clients.move_to_end(key)
        if len(self.clients) > 2048:
            self.clients.popitem(last=False)
        return count < maximum


class Ingress:
    limit = 384 * 1024

    def __init__(self, app, access, mac_login_path=None, *, local_port=None,
                 compose_local_access=False):
        self.local_port = local_port
        self.compose_local_access = compose_local_access
        self.app = app
        self.access = access
        self.windows = Windows()
        self.mac_login_path = mac_login_path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        # Use the same root_path handling as the router for ASGI mounts and proxies.
        path = get_route_path(scope)

        is_api = path.startswith("/api/")
        request_ids = request.headers.getlist("x-relay-request-id") if is_api else []
        request_id = (request_ids[0] if len(request_ids) == 1 and _REQUEST_ID.fullmatch(request_ids[0])
                      else uuid4().hex if is_api else None)
        started = time.monotonic()
        stage = "auth"
        response_started = False

        async def headers(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                message["headers"] += [
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"content-security-policy", _content_security_policy(
                        request, path, message,
                        compose_port=self.local_port if self.compose_local_access else None,
                    )),
                ]
                if request_id:
                    elapsed = round((time.monotonic() - started) * 1000)
                    message["headers"] += [
                        (b"x-relay-request-id", request_id.encode("ascii")),
                        (b"x-relay-stage", stage.encode("ascii")),
                        (b"x-relay-response-ms", str(elapsed).encode("ascii")),
                    ]
                    if (message["status"] >= 400
                            or request.method == "POST" and message["status"] == 202
                            or request.method == "GET" and _RUN_READ.fullmatch(path)):
                        logger.info("Relay request %s stage=%s status=%d elapsed_ms=%d",
                                    request_id, stage, message["status"], elapsed)
                response_started = True
            await send(message)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(
                scope, receive, headers
            )

        if path == "/mac-login/pair":
            from . import mac_login

            if self.mac_login_path is None or not mac_login.local_request(request, pairing=True):
                return await reject(404, "Unavailable")
            if request.method != "POST" or request.headers.getlist("x-relay-pair") != ["1"]:
                return await reject(403, "Pairing denied")
            types = request.headers.getlist("content-type")
            if len(types) != 1 or types[0].partition(";")[0].strip().lower() != "text/plain":
                return await reject(415, "Plain text required")
            if not self.windows.allowed(("mac-pair", request.client.host), 12):
                return await reject(429, "Request limit reached. Retry in one minute.")
            body = await _bounded_body(receive, reject, 43)
            if body is None:
                return
            secret = mac_login.redeem(self.mac_login_path, body, self.access.keys["operator"])
            if secret is None:
                return await reject(403, "Pairing denied")
            return await JSONResponse({"secret": secret})(scope, receive, headers)
        if is_api:
            peer = request.client.host if request.client else "local"
            auth = request.headers.getlist("authorization")
            role = self.access.identify(auth[0]) if len(auth) == 1 else None
            if self.mac_login_path is not None:
                from . import mac_login

            if (not role and self.mac_login_path is not None and len(auth) == 1
                    and auth[0].startswith("Bearer mac.") and mac_login.local_request(request)
                    and mac_login.valid_session(self.mac_login_path, auth[0], self.access.keys["operator"])):
                role = "operator"
            if not auth and self.local_port is not None and request.headers.getlist("x-relay-local") == ["1"]:
                from .mac_login import canonical_loopback_request

                origin = f"http://127.0.0.1:{self.local_port}"
                # Docker forwards the host loopback binding through its bridge.
                if (not canonical_loopback_request(request, self.local_port, compose=self.compose_local_access)
                        or request.headers.getlist("sec-fetch-site") != ["same-origin"]
                        or request.headers.getlist("origin") not in ([], [origin])):
                    return await reject(403, "Direct local browser connection required")
                role = "operator"
            stage = "rate-limit"
            maximum = 20 if not role else 360
            if not self.windows.allowed((peer, role), maximum):
                return await reject(429, "Request limit reached. Retry in one minute.")
            stage = "auth"
            if not role:
                return await reject(401, "A valid access key is required")
            scope.setdefault("state", {}).update(role=role, relay_request_id=request_id)
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                stage = "origin"
                if not _same_origin(request):
                    return await reject(403, "Cross-origin request denied")
                stage = "request-body"
                body = await _bounded_body(receive, reject, self.limit)
                if body is None:
                    return
                original_receive = receive

                async def replay():
                    nonlocal body
                    if body is None:
                        return await original_receive()
                    data, body = body, None
                    return {"type": "http.request", "body": data, "more_body": False}

                receive = replay

        stage = "application"
        try:
            await self.app(scope, receive, headers)
        except Exception:
            if request_id:
                logger.warning("Relay request %s failed during %s",
                               request_id, "response-body" if response_started else stage)
            raise


def _same_origin(request):
    site = request.headers.getlist("sec-fetch-site")
    if site and site != ["same-origin"]:
        return False
    origin = request.headers.getlist("origin")
    if not origin:
        return True
    host = request.headers.getlist("host")
    if len(origin) != 1 or len(host) != 1 or not host[0]:
        return False
    if origin[0] == request.scope["scheme"] + "://" + host[0]:
        return True
    # Tailscale Serve terminates TLS and forwards plain HTTP. Modern browsers
    # attest the original page origin without relying on proxy-provided headers.
    return (site == ["same-origin"] and request.scope["scheme"] == "http"
            and origin[0] == "https://" + host[0])


def writer(request: Request):
    role = request.state.role
    if role not in {"admin", "operator"}:
        request.app.state.store.audit(role, "access.denied", {"capability": "operator"})
        raise HTTPException(403, "An operator key is required")
    return role


def administrator(request: Request):
    if request.state.role != "admin":
        request.app.state.store.audit(request.state.role, "access.denied", {"capability": "admin"})
        raise HTTPException(403, "An administrator key is required")
    return "admin"
