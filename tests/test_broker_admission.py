import asyncio
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from execution.broker import Broker, UnixBroker
from execution.client import BrokerClient
from execution.protocol import ExecutionError, FRAME_LIMIT, VERSION, encode


class BrokerAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_probe_frames_have_a_sanitized_unavailable_result(self):
        client = BrokerClient(None, compose_tls=(18782, None))
        for invalid in ({"version": VERSION, "error": "untrusted"}, {"version": True, "result": {}}):
            reader = asyncio.StreamReader()
            reader.feed_data(encode(invalid))
            writer = Mock(drain=AsyncMock())
            with patch.object(client, "connect", return_value=(reader, writer)), self.assertRaises(ExecutionError) as bad:
                await client.desktop_resources()
            self.assertEqual(bad.exception.code, "broker_unavailable")
            self.assertNotIn("untrusted", str(bad.exception))
            writer.close.assert_called_once_with()

    async def test_desktop_resources_require_opt_in_and_a_private_unix_socket(self):
        with tempfile.TemporaryDirectory(prefix="relay-host-", dir="/tmp") as directory:
            root = Path(directory).resolve()
            path = root / "broker.sock"
            broker = Broker(root / "state", None, None)
            request = {"desktop_resources": "mac_unified_v1"}
            normal = broker.dispatch("default", "probe", {})
            self.assertEqual(broker.dispatch("default", "probe", request), normal)
            with self.assertRaisesRegex(ValueError, "full Mac broker"):
                Broker(root / "state", None, None, desktop_telemetry=True, managed_apps_only=True)
            with patch("execution.broker.sys.platform", "darwin"), patch("models.desktop.MacDesktopSampler") as factory:
                broker = Broker(root / "state", None, None, desktop_telemetry=True)
            factory.return_value.return_value = {"fixture": True}
            self.assertEqual(broker.dispatch("default", "probe", request | {"path": "/untrusted"}), normal)
            endpoint = UnixBroker(broker)
            server = await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT)
            async with server:
                try:
                    client = BrokerClient(path)
                    path.chmod(0o600)
                    self.assertEqual(await client.probe("default"), normal)
                    alias = root / "alias.sock"
                    alias.symlink_to(path)
                    self.assertIsNone(await BrokerClient(alias).desktop_resources())
                    path.chmod(0o660)
                    self.assertIsNone(await client.desktop_resources())
                    path.chmod(0o600)
                    root.chmod(0o750)
                    self.assertIsNone(await client.desktop_resources())
                    root.chmod(0o700)
                    factory.return_value.assert_not_called()
                    self.assertEqual(await client.desktop_resources(), {"fixture": True})
                    factory.return_value.assert_called_once_with()
                finally:
                    await endpoint.shutdown()

    async def test_disconnect_discards_queued_requests_and_retains_active_capacity(self):
        loop = asyncio.get_running_loop()
        started = {name: asyncio.Event() for name in ("alpha", "beta", "abandoned", "next")}
        cancelled = asyncio.Event()
        finish_cleanup = threading.Event()
        finish_beta = threading.Event()

        class ControlledBroker:
            def dispatch(self, project, operation, arguments, *, cancel):
                loop.call_soon_threadsafe(started[project].set)
                if project == "alpha" and cancel.wait(5):
                    loop.call_soon_threadsafe(cancelled.set)
                    finish_cleanup.wait(5)
                if project == "beta":
                    finish_beta.wait(5)
                return {"project": project}

        endpoint = UnixBroker(ControlledBroker())

        async def wait_for_connections(count):
            async with asyncio.timeout(2):
                while len(endpoint._connections) != count:
                    await asyncio.sleep(0.01)

        with tempfile.TemporaryDirectory(prefix="relay-broker-", dir="/tmp") as directory:
            path = Path(directory) / "broker.sock"
            writers = []

            async def connect(project):
                reader, writer = await asyncio.open_unix_connection(str(path))
                writers.append(writer)
                writer.write(encode({"version": VERSION, "project": project, "operation": "probe", "arguments": {}}))
                await writer.drain()
                return reader, writer

            try:
                server = await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT)
            except PermissionError:
                if os.environ.get("RELAY_TEST_BROKER_SOCKET") == "1":
                    raise
                self.skipTest("Unix-socket binding is unavailable in this environment")
            async with server:
                try:
                    _, alpha = await connect("alpha")
                    beta_reader, _ = await connect("beta")
                    await asyncio.wait_for(asyncio.gather(started["alpha"].wait(), started["beta"].wait()), 2)

                    _, abandoned = await connect("abandoned")
                    await wait_for_connections(3)
                    abandoned.close()
                    await abandoned.wait_closed()
                    await wait_for_connections(2)

                    next_reader, _ = await connect("next")
                    await wait_for_connections(3)
                    alpha.close()
                    await alpha.wait_closed()
                    await asyncio.wait_for(cancelled.wait(), 2)
                    with self.assertRaises(TimeoutError):
                        await asyncio.wait_for(started["next"].wait(), 0.1)

                    finish_cleanup.set()
                    next_reply = await asyncio.wait_for(next_reader.readline(), 2)
                    self.assertEqual(json.loads(next_reply)["result"], {"project": "next"})
                    self.assertFalse(started["abandoned"].is_set())

                    finish_beta.set()
                    beta_reply = await asyncio.wait_for(beta_reader.readline(), 2)
                    self.assertEqual(json.loads(beta_reply)["result"], {"project": "beta"})
                finally:
                    finish_cleanup.set()
                    finish_beta.set()
                    for writer in writers:
                        writer.close()
                    await endpoint.shutdown()
