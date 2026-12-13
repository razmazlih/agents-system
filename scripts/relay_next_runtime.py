"""Runtime-side launcher. Start this script outside the evaluator, under the arm's own UID."""

import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import struct
import subprocess
import sys


def peer_uid(stream):
    """Use kernel credentials on both ends of the control connection."""
    sock = stream.get_extra_info("socket")
    if sys.platform == "darwin":
        # LOCAL_PEERCRED returns struct xucred (version, effective UID, groups).
        return struct.unpack_from("=II", sock.getsockopt(0, 1, 128))[1]
    if sys.platform.startswith("linux"):
        return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
    raise ValueError("Runtime requires Unix peer credentials")


def check_directory(directory, owner):
    info = directory.stat()
    if (directory != directory.resolve(strict=True) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != owner or stat.S_IMODE(info.st_mode) & 0o027
            or not info.st_mode & stat.S_IXGRP or info.st_gid not in {*os.getgroups(), os.getegid()}):
        raise ValueError("Use a dedicated owner-controlled socket directory")
    return info.st_gid


def engine_identity(path):
    """Require a local engine socket in an account-private directory."""
    path = Path(path)
    info, parent = path.lstat(), path.parent.stat()
    if (path != path.resolve(strict=True) or not stat.S_ISSOCK(info.st_mode)
            or info.st_uid != os.geteuid() or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o077 or not os.geteuid()):
        raise ValueError("Use a dedicated account-owned local engine")
    return f"{info.st_dev}:{info.st_ino}"


def identity(checkout):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=checkout, timeout=5, stderr=subprocess.DEVNULL).strip()
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Runtime checkout is dirty")
    return git("rev-parse", "--verify", "HEAD").decode("ascii")


def launcher_digest():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def child():
    # Only this separately launched process imports the runtime checkout.
    config = json.loads(sys.stdin.buffer.readline(16_384))
    sys.path.insert(0, str(Path.cwd()))
    import httpx
    import uvicorn
    from backend.app import create_app

    def deny(request):
        raise httpx.ConnectError("Integration disabled", request=request)

    async def run(listener):
        if not config["execution"]:
            await server.serve(sockets=[listener])
            return
        from execution.broker import Broker, UnixBroker
        from execution.delivery import DeliveryService
        from execution.protocol import FRAME_LIMIT
        from execution.sandbox import ContainerSandbox

        root = Path(settings["DATA_DIR"]).parent
        sandbox = ContainerSandbox(**config["execution"])
        await asyncio.to_thread(sandbox.check_available)
        delivery = DeliveryService()
        endpoint = UnixBroker(Broker(root / "broker", sandbox, delivery))
        path = root / "broker.sock"
        try:
            async with await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT):
                path.chmod(0o660)
                await server.serve(sockets=[listener])
        finally:
            await endpoint.shutdown()
            await asyncio.to_thread(delivery.close)

    settings = config["settings"]
    if settings.get("MODEL_PROVIDER") == "local":
        from lab.local_inventory import inspect_inventory
        model = settings["MODEL_LOCAL_NAME"]
        if inspect_inventory(settings["MODEL_LOCAL_URL"], (model,)) != ({model: config["model_digest"]}, "installed"):
            raise ValueError("Runtime cannot confirm its local model")
    app = create_app(settings, pinned_model=settings["MODEL_LOCAL_NAME"],
                     integration_transport=httpx.MockTransport(deny))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False,
                                           lifespan="on", timeout_graceful_shutdown=4))
    with closing(socket.socket(fileno=config["fd"])) as listener:
        asyncio.run(run(listener))


async def run_child(checkout, root, request, writer, reader, engine_socket=None):
    key = request["token"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", key) or request["role"] not in {"ADMIN", "OPERATOR"}:
        raise ValueError("Invalid synthetic caller")
    workspace = root / "state" / "workspace"
    workspace.mkdir(parents=True)
    for directory in (root, workspace.parent, workspace):
        directory.chmod(0o750)
    settings = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    settings.update(request["settings"])
    execution = request["execution"]
    if execution:
        if execution["engine"] != "docker" or engine_identity(engine_socket) != request["runtime_engine"]:
            raise ValueError("The runtime requires its own pinned Docker socket")
        execution["socket_path"] = engine_socket
    settings.update({request["role"] + "_TOKEN": key, "DATA_DIR": str(root / "state")})
    path = root / "api.sock"
    with closing(socket.socket(socket.AF_UNIX)) as listener:
        listener.bind(str(path))
        listener.listen(16)
        path.chmod(0o660)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--child", cwd=checkout,
            env={"PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root)}, pass_fds=(listener.fileno(),),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            payload = {"fd": listener.fileno(), "settings": settings, "execution": execution,
                       "model_digest": request.get("model_digest")}
            process.stdin.write(json.dumps(payload).encode() + b"\n")
            await process.stdin.drain()
            process.stdin.close()
            listener.close()
            writer.write(b"READY\n")
            await writer.drain()
            closed, exited = asyncio.create_task(reader.read(1)), asyncio.create_task(process.wait())
            try:
                await asyncio.wait((closed, exited), timeout=1800, return_when=asyncio.FIRST_COMPLETED)
                if exited.done() or not closed.done():
                    raise ValueError("Runtime exited before evaluator release")
            finally:
                closed.cancel()
                exited.cancel()
                await asyncio.gather(closed, exited, return_exceptions=True)
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=8)
                except TimeoutError:
                    process.kill()
                    await process.wait()


async def serve(args):
    directory = args.socket.parent
    engine_identity(args.engine_socket)
    if (not os.geteuid() or args.evaluator_uid <= 0 or args.evaluator_uid == os.geteuid()
            or check_directory(directory, os.geteuid()) != os.getegid()
            or identity(args.checkout) != args.revision or os.path.lexists(args.socket)):
        raise ValueError("Require separate unprivileged identities, a clean pinned arm and a fresh listener")
    lock = asyncio.Lock()

    async def session(reader, writer):
        try:
            if peer_uid(writer) != args.evaluator_uid or lock.locked():
                return
            async with lock:
                payload = await asyncio.wait_for(reader.readline(), timeout=5)
                request = json.loads(payload)
                name = request["session"]
                if (not re.fullmatch(r"[a-f0-9]{24}", name) or request["launcher"] != launcher_digest()
                        or request["revision"] != args.revision or identity(args.checkout) != args.revision):
                    return
                root = directory / name
                root.mkdir(mode=0o750)
                try:
                    await run_child(args.checkout, root, request, writer, reader, args.engine_socket)
                finally:
                    shutil.rmtree(root)
                if identity(args.checkout) == args.revision:
                    writer.write(b"CLOSED\n")
                    await writer.drain()
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            pass
        finally:
            writer.close()

    with closing(socket.socket(socket.AF_UNIX)) as listener:
        listener.bind(str(args.socket))
        args.socket.chmod(0o660)
        try:
            async with await asyncio.start_unix_server(session, sock=listener, limit=16384) as server:
                await server.serve_forever()
        finally:
            args.socket.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        child()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--checkout", required=True, type=Path)
        parser.add_argument("--revision", required=True)
        parser.add_argument("--socket", required=True, type=Path)
        parser.add_argument("--engine-socket", required=True, help="Runtime account’s own rootless OCI socket")
        parser.add_argument("--evaluator-uid", required=True, type=int)
        asyncio.run(serve(parser.parse_args()))
