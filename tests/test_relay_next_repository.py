"""Exercise scoped acceptance with synthetic sources and scripted service receipts."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.app import create_app
from execution.broker import Broker
from execution.client import BrokerClient
from execution.protocol import digest, fingerprint, source_revision
from execution.sandbox import SandboxResult
from execution.workspace import _bounded_diff
from models.gateway import Gateway
from models.settings import Settings
from scripts import relay_next_repository as evaluator
from scripts.accept_repository_model import CriterionFailed, FILES, REPAIR
from tests.test_repository_workflow import InvoiceModel, InvoiceSandbox


SCOPE = "/api/projects/scoped-fixture"
SOURCES = {
    "packing.py": "def carton_units(cartons):\n    return cartons + 1\n",
    "test_packing.py": (
        "import unittest\nfrom packing import carton_units\n\n"
        "class PackingTests(unittest.TestCase):\n"
        "    def test_single(self):\n"
        "        self.assertEqual(carton_units(1), 2)\n"
    ),
    "display.mjs": "export function labelFor(name) { return name.toUpperCase(); }\n",
    "display.test.mjs": (
        "import {test} from 'node:test';\n"
        "import assert from 'node:assert/strict';\n"
        "import {labelFor} from './display.mjs';\n"
        "test('one empty label', () => assert.equal(labelFor(''), ''));\n"
    ),
    "packing-policy.md": "Inventory labels follow the approved internal format.\n",
}
EDITABLE = ["packing.py", "display.mjs"]
PROMPT = ("Return twice the carton count. Prefix nonempty lowercase region labels with 'Shipment: '. "
          "Keep empty labels empty and preserve unrelated files.")
CHECK = {
    "observations": [
        {"path": "packing.py", "function": "carton_units", "args": [5], "value": 10},
        {"path": "display.mjs", "function": "labelFor", "args": ["east"], "value": "Shipment: east"},
    ],
}
BASE = {name: text.encode() for name, text in SOURCES.items()}
ADOPTED = {
    **BASE,
    "packing.py": b"def carton_units(cartons):\n    return cartons * 2\n",
    "display.mjs": b"export function labelFor(name) { if (!name) return ''; return 'Shipment: ' + name.toLowerCase(); }\n",
}


def state(files=SOURCES, paths=EDITABLE):
    return {"files": files, "editable_paths": paths, "baseline_failures": 0,
            "state_sha256": fingerprint({name: text.encode() for name, text in files.items()})}


class ScriptedSandbox:
    """Capture exact OCI invocations and return transport-level observations."""

    def __init__(self, *, wrong=False):
        self.calls = []
        self.wrong = wrong

    def run(self, files, argv, **_):
        self.calls.append(argv)
        if argv == ("python", "-m", "unittest", "discover"):
            return SandboxResult(0, "", "----------------------------------------------------------------------\n"
                                 "Ran 1 test in 0.001s\n\nOK\n", {}, 1)
        probe = evaluator._DRIVER_PATHS.get(argv[0])
        if argv != (argv[0], probe) or probe not in files:
            raise AssertionError(f"Unexpected sandbox command: {argv}")
        inputs = json.loads(files[evaluator._INPUT])
        wanted = [item for item in CHECK["observations"] if evaluator._language(item["path"]) == argv[0]]
        if inputs != [{key: item[key] for key in ("path", "function", "args")} for item in wanted]:
            raise AssertionError("Unexpected observations sent to the candidate process")
        if b"Shipment: east" in b"\n".join(files.values()):
            raise AssertionError("An evaluator answer key reached the candidate process")
        receipt = [{"value": "wrong"}] if self.wrong else [{"value": item["value"]} for item in wanted]
        return SandboxResult(0, json.dumps(receipt), "", {}, 1)

    def run_development(self, files, argv, **_):
        self.calls.append(argv)
        if argv[0] != "repository-node-test" or len(argv) != 2:
            raise AssertionError("Unexpected Node sealed-test command")
        if json.loads(argv[1]) != {"source": ["display.mjs"], "tests": ["display.test.mjs"]}:
            raise AssertionError("The sealed Node source scope changed")
        return SandboxResult(0, json.dumps({"declared": 1, "run": 1, "failures": 0, "failed": []}), "", {}, 1)


class ScriptedRepository:
    def __init__(self, *, before=BASE, after=ADOPTED, candidate=ADOPTED):
        self.before = before
        self.after = after
        self.current = {}
        self.operations = []
        self.proof = {"candidate_id": "a" * 32, "base_revision": source_revision(BASE, {}),
                      "candidate_revision": source_revision(candidate, {})}
        self.changes = [_bounded_diff(name, BASE.get(name), data) for name, data in sorted(candidate.items())
                        if BASE.get(name) != data]

    async def action(self, client, operation, arguments, *, scope, approved=False):
        self.operations.append(operation)
        if scope != SCOPE:
            raise AssertionError("Evaluator escaped the disposable project")
        if operation == "files.import" and approved and arguments == {"files": SOURCES}:
            self.current = self.before
            return {"files": len(self.current)}
        if operation == "files.list":
            return {"files": [{"path": name, "size": len(data), "sha256": digest(data)}
                              for name, data in self.current.items()]}
        if operation == "files.read":
            path = arguments["path"]
            data = self.current[path]
            return {"path": path, "content": data.decode(), "sha256": digest(data), "size": len(data)}
        if operation == "repository.review" and arguments == self.proof:
            return {**self.proof, "status": "verified", "truncated": False,
                    "diff": "".join(item["diff"] for item in self.changes)}
        if operation == "repository.adopt" and approved and arguments == self.proof:
            self.current = self.after
            return {**self.proof, "status": "adopted"}
        raise AssertionError(f"Unexpected repository action: {operation}")

    def run(self):
        return {"status": "completed", "strategy": "repository",
                "result": {"simulated": False, "verification": {"status": "passed"},
                           "repository": {"adoption": self.proof,
                                          "diff": {"truncated": False, "changes": self.changes}}},
                "usage": {"calls": 1, "cost_usd": 0}}


class ScopedRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, repository, sandbox, row):
        case_state, check = evaluator.validate(state(), CHECK)
        case = SimpleNamespace(state=case_state, check=check, prompts=(PROMPT,))
        client = SimpleNamespace(post=AsyncMock(side_effect=[
            SimpleNamespace(raise_for_status=lambda: SimpleNamespace(json=lambda: {"id": "chat"})),
            SimpleNamespace(status_code=202, json=lambda: {"id": "work", "strategy": "repository"}),
        ]))
        events = [{"kind": "model.call", "detail": {"provider": "local", "transport": "local",
                                                   "model": "fixture", "simulated": False}}]
        self.client = client
        with (patch.object(evaluator, "action", side_effect=repository.action),
              patch.object(evaluator, "observe_run", return_value=(repository.run(), events))):
            return await evaluator.exercise(client, sandbox, None, SCOPE, case,
                                            SimpleNamespace(model="fixture"), row, None)

    def test_rejects_unfrozen_state_protected_path_and_missing_runtime(self):
        with self.assertRaisesRegex(ValueError, "state_digest_mismatch"):
            evaluator.validate({**state(), "state_sha256": "a" * 64}, CHECK)
        with self.assertRaisesRegex(ValueError, "paths_invalid"):
            evaluator.validate(state(paths=["packing.py", "test_packing.py"]), CHECK)
        with self.assertRaisesRegex(ValueError, "paths_invalid"):
            evaluator.validate(state({path: value for path, value in SOURCES.items()
                                      if path != "display.test.mjs"}), CHECK)
        with self.assertRaisesRegex(ValueError, "dependencies_unsupported"):
            evaluator.validate(state({**SOURCES, "package.json": '{"scripts":{"test":"npm test"}}'}), CHECK)

    def test_existing_module_mode_supports_dependency_free_plain_js(self):
        files = {path.replace(".mjs", ".js"): text.replace(".mjs", ".js")
                 for path, text in SOURCES.items() if not path.endswith(".py")}
        files["package.json"] = '{"type":"module","scripts":{"test":"node --test"}}'
        check = {"observations": [
            {"path": "display.js", "function": "labelFor", "args": ["east"], "value": "Shipment: east"},
            {"path": "display.js", "function": "labelFor", "args": [""], "value": ""},
        ]}
        evaluator.validate(state(files, ["display.js"]), check)
        files["package.json"] = '{"type":"module","dependencies":{"example":"1.0.0"}}'
        with self.assertRaisesRegex(ValueError, "dependencies_unsupported"):
            evaluator.validate(state(files, ["display.js"]), check)

    async def test_mixed_scoped_candidate_uses_normal_review_and_preserves_protected_digest(self):
        repository, sandbox, row = ScriptedRepository(), ScriptedSandbox(), {"turns": []}
        self.assertEqual(await self.exercise(repository, sandbox, row), 2)
        self.assertEqual(row["preflight"], {"status": "VERIFIED", "state_sha256": fingerprint(BASE),
                                            "observed_state_sha256": fingerprint(BASE), "original_tests": 2})
        self.assertEqual(row["protected_source"]["before_sha256"], row["protected_source"]["after_sha256"])
        self.assertEqual(row["artifact"]["source_sha256"], fingerprint(ADOPTED))
        self.assertLess(repository.operations.index("repository.review"), repository.operations.index("repository.adopt"))
        self.assertEqual(self.client.post.await_args.kwargs["json"],
                         {"mode": "auto", "prompt": PROMPT, "editable_paths": EDITABLE})
        self.assertEqual([argv[0] for argv in sandbox.calls],
                         ["python", "repository-node-test", "python", "repository-node-test", "python", "node"])

    async def test_wrong_starting_bytes_stop_before_chat_and_observe_the_bad_digest(self):
        modified = {**BASE, "packing-policy.md": b"different bytes"}
        row, sandbox = {"turns": []}, ScriptedSandbox()
        with self.assertRaisesRegex(CriterionFailed, "starting_state_mismatch"):
            await self.exercise(ScriptedRepository(before=modified), sandbox, row)
        self.client.post.assert_not_called()
        self.assertEqual(sandbox.calls, [])
        self.assertEqual(row["preflight"]["observed_state_sha256"], fingerprint(modified))
        self.assertEqual(row["preflight"]["status"], "FAILED")

    async def test_rejects_reviewed_path_escape_and_protected_mutation_after_adoption(self):
        changed = {**ADOPTED, "packing-policy.md": b"unauthorized write"}
        repository = ScriptedRepository(after=changed, candidate=changed)
        with self.assertRaisesRegex(CriterionFailed, "diff_outside_scope"):
            await self.exercise(repository, ScriptedSandbox(), {"turns": []})
        self.assertNotIn("repository.adopt", repository.operations)
        repository, row = ScriptedRepository(after=changed), {"turns": []}
        with self.assertRaisesRegex(CriterionFailed, "protected_source_changed"):
            await self.exercise(repository, ScriptedSandbox(), row)
        self.assertNotEqual(row["protected_source"]["before_sha256"], row["protected_source"]["after_sha256"])
        self.assertNotIn("artifact", row)

    async def test_wrong_transport_observation_never_promotes_an_adopted_candidate(self):
        row = {"turns": []}
        with self.assertRaisesRegex(CriterionFailed, "observation_incorrect"):
            await self.exercise(ScriptedRepository(), ScriptedSandbox(wrong=True), row)
        self.assertNotIn("artifact", row)


    async def test_normal_auto_api_cannot_promote_injected_repository_run(self):
        files = {name: text.encode() for name, text in FILES.items()}
        scope = ["invoice.py", "pricing.py"]
        state_data = {"files": FILES, "editable_paths": scope, "state_sha256": fingerprint(files),
                      "baseline_failures": 2}
        check = {"observations": [
            {"path": "pricing.py", "function": "line_cents", "args": [2, 3], "value": 6},
            {"path": "pricing.py", "function": "line_cents", "args": [2, 0], "value": 0},
        ]}
        validated, check = evaluator.validate(state_data, check)
        case = SimpleNamespace(state=validated, check=check, prompts=(REPAIR,))
        settings = {role + "_TOKEN": role * 12 for role in ("ADMIN", "VIEWER", "OPERATOR")}
        settings.update(MODEL_PROVIDER="local", MODEL_LOCAL_NAME="invoice-fixture", TASK_TOKENS="56000",
                        RELAY_AUTOMATIONS_DISABLED="1")
        model, sandbox = InvoiceModel(), InvoiceSandbox()
        gateway = Gateway(Settings.from_env(settings), transport=httpx.MockTransport(model.respond))
        row = {"turns": []}
        with TemporaryDirectory(prefix="relay-scope-") as temp:
            root = Path(temp)
            broker = Broker(root / "broker", sandbox, None)

            async def call(project, operation, arguments=None):
                return broker.dispatch(project, operation, arguments or {})

            socket_path = "/tmp/relay-unused-scoped-evaluator.sock"
            broker_client = BrokerClient(socket_path)
            broker_client.call = call
            settings.update(DATA_DIR=str(root / "state"), RELAY_EXECUTION_SOCKET=socket_path)
            with (patch("backend.app.Gateway.from_env", return_value=gateway),
                  patch("backend.app.BrokerClient", return_value=broker_client)):
                app = create_app(settings)
            transport = httpx.ASGITransport(app=app)
            headers = {"Authorization": "Bearer " + settings["ADMIN_TOKEN"]}
            async with (app.router.lifespan_context(app),
                        httpx.AsyncClient(transport=transport, base_url="http://relay.test", headers=headers) as client):
                (await client.post("/api/projects", json={"id": "scoped-fixture", "title": "Scoped project"})).raise_for_status()
                with self.assertRaisesRegex(CriterionFailed, "local_model_provenance"):
                    await evaluator.exercise(client, sandbox, None, SCOPE, case,
                                             SimpleNamespace(model="invoice-fixture"), row, None)
                self.assertEqual(await evaluator._snapshot(client, SCOPE), files)
        self.assertEqual(row["preflight"]["status"], "VERIFIED")
        self.assertEqual(row["turns"][0]["terminal_state"], "completed")
        self.assertEqual(set(model.seen[0][2]["editable_paths"]), set(scope))
        self.assertNotIn("artifact", row)
