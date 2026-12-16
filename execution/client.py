"""Async client for the opt-in local broker. Unavailable sockets fail closed."""

import asyncio
import json
import os
from pathlib import Path
import ssl
import stat

from .protocol import (
    ENGINEERING_EXPLORE, Envelope, ExecutionError, FRAME_LIMIT, SCOPED_ENGINEERING, VERSION, WEB_BUILD_PREFLIGHT, encode,
)


class BrokerClient:
    def __init__(self, socket, *, compose_tls=None):
        self.tls = compose_tls
        self.socket = None
        if compose_tls is None:
            path = Path(socket)
            if not path.is_absolute() or len(str(path).encode()) > 100:
                raise ValueError("Execution requires an absolute, short Unix socket path")
            self.socket = str(path)

    @classmethod
    def for_compose(cls, directory, port):
        if not 1 <= port <= 65535 or not Path(directory).is_absolute():
            raise ValueError("Compose execution requires an absolute TLS directory and a valid port")
        directory = Path(directory)
        context = ssl.create_default_context(cafile=str(directory / "ca.crt"))
        context.load_cert_chain(directory / "cert.crt", directory / "key.pem")
        return cls(None, compose_tls=(port, context))

    async def connect(self):
        if self.tls is None:
            return await asyncio.open_unix_connection(self.socket, limit=FRAME_LIMIT)
        port, context = self.tls
        return await asyncio.open_connection("host.docker.internal", port, ssl=context,
                                             ssl_handshake_timeout=3, limit=FRAME_LIMIT)

    async def probe(self, project, *, desktop_resources=False):
        """Bound the control exchange independently of long-running execution requests."""
        try:
            async with asyncio.timeout(2):
                if desktop_resources:
                    return await self.call(project, "probe", {"desktop_resources": "mac_unified_v1"})
                return await self.call(project, "probe")
        except TimeoutError as error:
            raise ExecutionError("broker_unavailable", "The local execution broker did not respond") from error

    async def desktop_resources(self):
        """Old and opted-out brokers return their ordinary capability list."""
        if self.tls is None:
            # An arbitrary local listener must not be able to raise admission.
            # Mirror the private Unix endpoint requirements of broker._serve.
            path = Path(self.socket)
            directory, endpoint = path.parent.lstat(), path.lstat()
            if (not stat.S_ISDIR(directory.st_mode) or not stat.S_ISSOCK(endpoint.st_mode)
                    or any(entry.st_uid != os.getuid() or entry.st_mode & 0o077
                           for entry in (directory, endpoint))):
                return None
        reply = await self.probe("default", desktop_resources=True)
        if type(reply.get("version")) is not int or reply["version"] != VERSION:
            return None
        return reply.get("desktop_resources")

    async def strategies(self, project="default"):
        """Discover supported engines without hanging the console on a busy or absent broker."""
        try:
            probe = await self.probe(project)
        except ExecutionError:
            return set()
        if probe == {"version": VERSION}:  # A pre-managed-app broker.
            return {"engineering", "repository"}
        supported = probe.get("strategies")
        if not isinstance(supported, list):
            return set()
        return {name for name in ("engineering", "repository", "application") if name in supported}

    async def require_scoped_engineering(self, project, *, explore=False):
        probe = await self.probe(project)
        if (probe.get("scoped_engineering") != SCOPED_ENGINEERING or
                explore and (type(probe.get("engineering_explore")) is not int
                             or probe["engineering_explore"] != ENGINEERING_EXPLORE)):
            raise ExecutionError(
                "broker_upgrade_required",
                "Restart the local execution broker from the same Relay checkout as the backend.",
            )
        return probe

    async def call(self, project, operation, arguments=None):
        legacy_web = False
        if operation == "engineering.explore":
            await self.require_scoped_engineering(project, explore=True)
        elif operation == "engineering.inspect" and arguments and arguments.keys() & {
            "conversation", "revision", "fresh", "preflight",
        }:
            features = await self.require_scoped_engineering(project)
            if arguments.get("check_web_builds") is True and (
                    type(features.get("web_build_preflight")) is not int
                    or features["web_build_preflight"] != WEB_BUILD_PREFLIGHT):
                # Strict older brokers reject unknown arguments. Preserve scope,
                # but never trust their unverified list on this request.
                arguments = {k: v for k, v in arguments.items() if k != "check_web_builds"}
                legacy_web = True
        request = Envelope(version=VERSION, project=project, operation=operation, arguments=arguments or {})
        writer = None
        try:
            # Registered whole-project integration checks can spend up to 300s in OCI
            # in addition to source staging and the focused language checks.
            timeout = 420 if operation in {"checkout.run", "repository.verify"} else 75
            async with asyncio.timeout(timeout):
                reader, writer = await self.connect()
                writer.write(encode(request.model_dump()))
                await writer.drain()
                payload = await reader.readline()
                if not payload.endswith(b"\n"):
                    raise ValueError("Incomplete broker reply")
                reply = json.loads(payload)
                if (type(reply) is not dict or type(reply.get("version")) is not int
                        or reply["version"] != VERSION):
                    raise ValueError("Unsupported broker reply")
                if "error" in reply:
                    error = reply["error"]
                    if type(error) is not dict:
                        raise ValueError("Invalid broker error")
                    category = error.get("category")
                    raise ExecutionError(error["code"], error["message"],
                                         category=category if isinstance(category, str) else None)
                if type(reply.get("result")) is not dict:
                    raise ValueError("Missing broker result")
                if legacy_web:
                    reply["result"].pop("web_builds", None)
                    reply["result"].pop("web_build_preflight", None)
                return reply["result"]
        except (OSError, TimeoutError, ValueError, KeyError, TypeError, RecursionError) as error:
            raise ExecutionError("broker_unavailable", "The local execution broker is unavailable") from error
        finally:
            if writer is not None:
                writer.close()
