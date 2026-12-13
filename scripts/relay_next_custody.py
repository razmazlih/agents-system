"""Trusted evaluator-side transport for the rotating cohort. No arm checkout is needed here."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import stat
from tempfile import TemporaryDirectory

import httpx

from execution.broker import UnixBroker
from execution.protocol import FRAME_LIMIT, ExecutionError, VERSION, encode
from execution.sandbox import ContainerSandbox
from scripts import accept_local_execution as local
from scripts import relay_next_judgment, relay_next_rounds
from scripts.accept_repository_model import action
from scripts.relay_next_page import observe_page_reply
from scripts.relay_next_runtime import check_directory, engine_identity, launcher_digest, peer_uid


def check(condition):
    if not condition:
        raise ValueError("Independent runtime prerequisite missing")


def check_socket(path, uid):
    info = path.lstat()
    check(path == path.resolve(strict=True) and stat.S_ISSOCK(info.st_mode) and info.st_uid == uid
          and stat.S_IMODE(info.st_mode) == 0o660)


@dataclass(frozen=True)
class Arm:
    uid: int
    control: Path
    bridge: Path
    revision: str
    engine: str
    history: str
    model_digest: str


PROBES = {"developer_private_files", "runtime_private_files", "developer_admin", "runtime_admin",
          "runtime_egress", "runtime_shared_engine", "runtime_evaluator_write"}


def verify_controls(path, spec):
    """Verify independent, operator-pinned control receipts. Never probe private resources here."""
    check(set(spec["controls"]) == PROBES)
    for name in PROBES:
        control, digest = relay_next_judgment.private_json(path.parent / (name + ".json"), maximum=4096)
        uid = spec["developer_uid"] if name.startswith("developer_") else spec["runtime_uid"]
        check(spec["controls"][name] == digest and control["probe"] == name and control["uid"] == uid
              and control["outcome"] == "denied" and control["positive_control"] == "passed"
              and re.fullmatch("[0-9a-f]{64}", control["evidence_sha256"]))


def approved_arm(path, arm, ledger, checkout, approved_digest, evaluator_digest, round_id, model_digest):
    spec, digest = relay_next_judgment.private_json(path, maximum=4096)
    check(digest == approved_digest and set(spec) == {
        "runtime_uid", "developer_uid", "control", "bridge", "ledger", "runtime_engine", "controls",
        "baseline", "candidate", "evaluator", "evaluator_sha256", "history_sha256"})
    uid = spec["runtime_uid"]
    principals = (uid, spec["developer_uid"], os.geteuid())
    check(all(type(n) is int and n > 0 for n in principals) and len(set(principals)) == 3)
    check(all(re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", spec[k])
              for k in ("baseline", "candidate", "evaluator")))
    check(len({spec["baseline"], spec["candidate"], spec["evaluator"]}) == 3
          and checkout == (spec["evaluator"], False) and evaluator_digest == spec["evaluator_sha256"])
    check(re.fullmatch(r"[0-9]+:[0-9]+", spec["runtime_engine"]) and str(ledger) == spec["ledger"])
    verify_controls(path, spec)
    check(relay_next_rounds.check_history(ledger, round_id) == spec["history_sha256"])
    control, bridge = Path(spec["control"]), Path(spec["bridge"])
    group = check_directory(control.parent, uid)
    check(group == check_directory(bridge, os.geteuid()) == os.getegid())
    check_socket(control, uid)
    check(len(os.fsencode(control.parent)) < 60 and len(os.fsencode(bridge)) < 60)
    return Arm(uid, control, bridge, spec[arm], spec["runtime_engine"], spec["history_sha256"], model_digest)


class BrokerObserver(UnixBroker):
    """Forward the arm's own wire protocol. Observe both sides outside the arm."""
    def __init__(self, uid, path):
        super().__init__(None)
        self.uid, self.path = uid, path
        self.page_calls = []
        self.last_url = None
        self._issued = set()
        self._receipt = None

    def verify_delivery(self, artifact):
        keys = ("artifact_id", "bytes", "sha256", "download_url", "preview_url", "source_sha256",
                "revision", "parent_revision")
        check(self._receipt is not None and all(artifact.get(k) == self._receipt.get(k) for k in keys)
              and re.fullmatch(r"[0-9a-f]{32}", artifact["artifact_id"])
              and type(artifact["bytes"]) is int and 0 < artifact["bytes"] <= 8 * 1024 * 1024)

    @property
    def publish_count(self):
        return len(self._issued)

    async def handle(self, reader, writer):
        if peer_uid(writer) != self.uid:
            writer.close()
            return
        await super().handle(reader, writer)

    async def _dispatch_connected(self, request, disconnected, cancelled):
        record = {"operation": request.operation}
        self.page_calls.append(record)
        async with self._slots, asyncio.timeout(420):
            check_socket(self.path, self.uid)
            reader, writer = await asyncio.open_unix_connection(str(self.path), limit=FRAME_LIMIT)
            try:
                check(peer_uid(writer) == self.uid)
                writer.write(encode(request.model_dump()))
                await writer.drain()
                payload = await reader.readline()
            finally:
                writer.close()
        reply = json.loads(payload)
        check(reply.get("version") == VERSION and payload.endswith(b"\n"))
        if "error" in reply:
            error = reply["error"]
            raise ExecutionError(error["code"], error["message"], category=error.get("category"))
        result = reply["result"]
        observe_page_reply(record, request.arguments, result)
        if request.operation in {"engineering.deliver", "engineering.reopen"} and result.get("download_url"):
            self.last_url = result["download_url"]
            self._receipt = result
            self._issued.add(self.last_url)
        return result


@asynccontextmanager
async def observed_socket(observer, path):
    async with await asyncio.start_unix_server(observer.handle, str(path), limit=FRAME_LIMIT):
        try:
            path.chmod(0o660)
            yield
        finally:
            path.unlink(missing_ok=True)
            await observer.shutdown()


@contextmanager
def observed_workspace(root, uid):
    """Keep the observed directory open. Never follow an arm-controlled link into the host."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    descriptor = os.open(root.parent, flags)
    try:
        for name in (root.name, "state", "workspace"):
            child = os.open(name, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
            check(os.fstat(descriptor).st_uid == uid)
        yield descriptor
    finally:
        os.close(descriptor)


@asynccontextmanager
async def session(arm, settings, execution, role):
    """Only project-independent settings and single-use credentials cross this channel."""
    check(arm.uid not in {0, os.geteuid()})
    session_id = secrets.token_hex(12)
    root = arm.control.parent / session_id
    path = arm.bridge / (session_id + ".sock")
    check(not os.path.lexists(root) and not os.path.lexists(path))
    token = secrets.token_urlsafe(32)
    observer = BrokerObserver(arm.uid, root / "broker.sock") if execution else None
    if observer:
        settings = {**settings, "RELAY_EXECUTION_SOCKET": str(path)}
    request = {"session": session_id, "revision": arm.revision, "launcher": launcher_digest(),
               "settings": settings, "token": token, "role": role, "execution": execution,
               "runtime_engine": arm.engine, "model_digest": arm.model_digest}
    check_socket(arm.control, arm.uid)
    reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(arm.control), limit=64), 5)
    try:
        check(peer_uid(writer) == arm.uid)
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        check(await asyncio.wait_for(reader.readline(), 10) == b"READY\n")
        try:
            api_socket = root / "api.sock"
            check_socket(api_socket, arm.uid)
            transport = httpx.AsyncHTTPTransport(uds=str(api_socket), retries=0)
            async with httpx.AsyncClient(base_url="http://127.0.0.1", timeout=75, transport=transport,
                                         trust_env=False, follow_redirects=False) as client:
                async with asyncio.timeout(40):
                    check((await client.get("/api/projects/default")).status_code == 401)
                    client.headers["Authorization"] = "Bearer " + token
                    readiness = (await client.get("/api/readiness")).raise_for_status().json()
                    check(readiness["database"] == "readable" and readiness["scheduler"]["ready"] is True)
                with observed_workspace(root, arm.uid) as workspace:
                    if observer:
                        async with observed_socket(observer, path):
                            yield client, observer, workspace
                    else:
                        yield client, None, workspace
        finally:
            writer.write(b"X")
            await writer.drain()
            check(await asyncio.wait_for(reader.readline(), 16) == b"CLOSED\n" and not os.path.lexists(root))
    finally:
        writer.close()


def check_observations(cases):
    # A broker reply is positive evidence only. It cannot prove an absence of
    # publications during cancellation, nor replace an archived runtime home.
    for case in cases:
        if (case.archive or case.grade == "cancellation" and (
                case.check["require_late_output"] or case.check["observe_artifacts"])
                or case.grade == "recovery" and "delivery" in case.check):
            raise ValueError("The selected case requires an unavailable independent observation")


async def preflight(arm, settings, execution, profile, args):
    """Run disposable, prompt-free checks before the irreversible ledger claim."""
    check(execution["engine"] == "docker" and args.socket and engine_identity(args.socket) != arm.engine)
    check(profile.inventory() == (profile.expected_digest, "installed"))
    with TemporaryDirectory() as directory:
        await local.ready_model(profile, args.context, profile.expected_digest, Path(directory))
    sandbox = ContainerSandbox(**execution, socket_path=args.socket)
    await asyncio.to_thread(sandbox.check_available)
    async with session(arm, settings, None, "OPERATOR") as (client, _, workspace):
        (await client.post("/api/projects", json={"id": "probe", "title": "Disposable probe"})).raise_for_status()
        await relay_next_judgment.verify_clean_project(client, "/api/projects/probe", workspace)
    async with session(arm, settings, execution, "ADMIN") as (client, observer, _):
        result = await action(client, "files.list", {}, scope="/api/projects/default")
        check(result.get("files") == [] and any(call["operation"] == "files.list" for call in observer.page_calls))
