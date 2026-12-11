"""Exercise private preflight and manual judgments without dispatching a live model."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.app import create_app
from scripts import accept_relay_next as gate, archive, relay_next_judgment as judge, relay_next_restore
from scripts.acceptance_profile import AcceptanceProfile
from scripts.relay_next_package import PackageError, PrivateCase, load_package
from scripts.relay_next_rounds import claim_round, initialize_ledger
from scripts.validation_evidence import write_receipt
from tests.test_relay_next_acceptance import _dummy_package


MODEL_SETTINGS = {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}
CRITERIA = [{"id": "result", "description": "States the correct product 589 in one line."}]


def judged_case():
    state = {"kind": "empty_conversation", "state_sha256": judge.state_sha256(judge.START)}
    return PrivateCase("slot-01", "intent", ("חשב 19 × 31.",), "judged", {"criteria": CRITERIA}, state=state)


class EvaluationStateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.packets = self.root / "packets"
        self.reviews = self.root / "reviews"
        self.packets.mkdir(mode=0o700)
        self.reviews.mkdir(mode=0o700)

    async def collect(self, case):
        row = gate.public_row(case)
        async with gate.local.chat_api(self.root / "relay", MODEL_SETTINGS) as api:
            result = await gate.exercise(api, None, None, case, AcceptanceProfile(), row, 0,
                                         private=True, judge_packets=self.packets,
                                         judged_workspace=self.root / "relay" / "workspace")
        self.assertIsNone(result)
        row["status"] = "PENDING_JUDGMENT"
        return row

    async def test_judged_round_rejects_dirty_scope_before_dispatch(self):
        tokens = {"ADMIN_TOKEN": "fixture-admin-acceptance-326111347", "OPERATOR_TOKEN": "fixture-operator-acceptance-326111347",
                  "VIEWER_TOKEN": "fixture-viewer-acceptance-326111347"}
        state = self.root / "state"
        outbound = []

        def deny(request):
            outbound.append(request)
            raise AssertionError("External request attempted")

        app = create_app({**MODEL_SETTINGS, **tokens, "DATA_DIR": str(state)},
                         integration_transport=httpx.MockTransport(deny))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            base_url="http://relay.test", transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer " + tokens["OPERATOR_TOKEN"]},
        ) as client:
            for condition, reason in (
                ("clean", None), ("file", "judged_workspace_state_not_empty"),
                ("provider", "judged_integration_state_not_empty"),
                ("unknown-workspace", "judged_workspace_state_not_empty"),
            ):
                with self.subTest(condition=condition):
                    case = replace(judged_case(), id=f"fixture-{condition}")
                    scope = f"/api/projects/{case.id}"
                    sent = []

                    class Observed:
                        get = client.get

                        async def post(self, url, **kwargs):
                            if url.endswith("/messages"):
                                sent.append(url)
                            response = await client.post(url, **kwargs)
                            if url == "/api/projects":
                                response.raise_for_status()
                                if condition == "file":
                                    (await client.post(scope + "/files", json={
                                        "path": "fixture.txt", "content": "synthetic",
                                    })).raise_for_status()
                                elif condition == "provider":
                                    (await client.post(scope + "/integrations", headers={
                                        "Authorization": "Bearer " + tokens["ADMIN_TOKEN"],
                                    }, json={"id": "fixture", "kind": "web", "config": {
                                        "search_provider": "wikimedia", "allowed_hosts": ["en.wikipedia.org"],
                                    }})).raise_for_status()
                            return response

                    row = gate.public_row(case)
                    workspace = state / ("unknown" if condition == "unknown-workspace" else "workspace")
                    run = gate.exercise(Observed(), None, None, case, AcceptanceProfile(), row, 0,
                                        private=True, judge_packets=self.packets, judged_workspace=workspace)
                    if reason:
                        with self.assertRaisesRegex(gate.CriterionFailed, reason):
                            await run
                        self.assertEqual(sent, [])
                        self.assertEqual(row["turns"], [])
                    else:
                        await run
                        self.assertEqual(len(sent), 1)
                        self.assertTrue(row["judgment"])
        self.assertEqual(outbound, [])

    def verdict(self, row, *, identity="reviewer", correct=True):
        commitment = row["judgment"]
        path = self.reviews / (commitment["token"] + ".json")
        path.write_text(json.dumps({**commitment, "reviewer": identity, "checks": {"result": correct},
                                    "rationale": "Observed against the frozen criterion."}))
        return path

    async def test_real_asgi_answer_needs_a_bound_independent_verdict(self):
        case = judged_case()
        row = await self.collect(case)
        proof = row["read_only_evidence"]
        self.assertEqual(row["preflight"]["observed_state_sha256"], case.state["state_sha256"])
        self.assertEqual((proof["tool_calls"], proof["artifact_deliveries"], proof["persisted_assistant_messages"]),
                         (0, 0, 1))
        packet = (self.packets / (row["judgment"]["token"] + ".json")).read_text()
        self.assertNotIn(case.prompts[0], packet)
        self.assertEqual(json.loads(packet)["answers"], ["589"])
        package = SimpleNamespace(cases=(case,), reviewer="reviewer")
        result = {"cases": [row]}
        self.assertEqual(gate.report_outcome(result), "PENDING_JUDGMENT")
        self.assertEqual(result["summary"]["scored"], 0)
        with self.assertRaises(FileNotFoundError):
            judge.finalize_rows([row], package, self.packets, self.reviews)
        self.verdict(row, identity="author")
        with self.assertRaisesRegex(ValueError, "judgment_verdict_invalid"):
            judge.finalize_rows([row], package, self.packets, self.reviews)
        self.verdict(row, correct=False)
        failed, = judge.finalize_rows([row], package, self.packets, self.reviews)
        self.assertEqual(failed["status"], "FAILED")
        self.verdict(row)
        verified, = judge.finalize_rows([row], package, self.packets, self.reviews)
        self.assertEqual(verified["status"], "VERIFIED")
        self.assertEqual(row["status"], "PENDING_JUDGMENT")
        changed = {**row, "read_only_evidence": {**proof, "tool_calls": 1}}
        with self.assertRaisesRegex(ValueError, "judgment_read_only_evidence_missing"):
            judge.finalize_rows([changed], package, self.packets, self.reviews)

    async def test_observed_side_effect_fails_without_writing_packet(self):
        case = judged_case()
        request = httpx.Request("GET", "http://relay.test")
        posted = [httpx.Response(code, json=body, request=request) for code, body in
                  ((201, {"id": "conversation"}), (202, {"id": "run"}))]
        for result, events in (
            ({"answer": "589"}, [{"kind": "tool.receipt", "detail": {}}]),
            ({"answer": "589"}, [{"kind": "browser.observed", "detail": {}}]),
            ({"answer": "589", "browser": {"before": "0", "after": "589"}}, []),
            ({"answer": "589", "delivery": {"source_sha256": "a" * 64}}, []),
        ):
            with self.subTest(events=events, delivery=bool(result.get("delivery"))):
                client = SimpleNamespace(post=AsyncMock(side_effect=posted), get=AsyncMock(return_value=
                                         httpx.Response(200, json=judge.START, request=request)))
                row = gate.public_row(case)
                with (patch.object(judge, "observe_run", return_value=({"status": "completed", "result": result}, events)),
                      self.assertRaisesRegex(gate.CriterionFailed, "judged_side_effect_observed")):
                    await judge.exercise(client, "/api/projects/fixture", case, AcceptanceProfile(), row, self.packets)
                self.assertNotIn("judgment", row)
                self.assertEqual(len(list(self.packets.iterdir())), 0)

    async def test_unexpected_starting_transcript_prevents_prompt_dispatch(self):
        case = judged_case()
        request = httpx.Request("GET", "http://relay.test")
        client = SimpleNamespace(
            post=AsyncMock(return_value=httpx.Response(201, json={"id": "conversation"}, request=request)),
            get=AsyncMock(return_value=httpx.Response(200, json={"messages": [{}], "runs": []}, request=request)),
        )
        row = gate.public_row(case)
        with self.assertRaisesRegex(gate.CriterionFailed, "judged_starting_state_mismatch"):
            await judge.exercise(client, "/api/projects/fixture", case, AcceptanceProfile(), row, self.packets)
        client.post.assert_awaited_once()
        self.assertEqual(row["preflight"]["status"], "FAILED")
        self.assertNotEqual(row["preflight"]["observed_state_sha256"], case.state["state_sha256"])

    async def test_finalize_binds_judgment_to_a_registered_round_without_model(self):
        raw = _dummy_package(1)
        case = judged_case()
        raw["cases"][0] = {"id": "opaque", "group": case.group, "prompts": list(case.prompts), "grade": case.grade,
                           "check": case.check, "state": case.state}
        path = self.root / "package.json"
        body = json.dumps(raw).encode()
        path.write_bytes(body)
        pin = sha256(body).hexdigest()
        package = load_package(path, pin)
        judged = await self.collect(replace(package.cases[0], id="slot-01"))
        self.verdict(judged, identity=package.reviewer)
        cases = [judged] + [{"id": f"slot-{i:02d}", "group": item.group, "status": "VERIFIED",
                             "false_success": False, "unverified_completion": False}
                            for i, item in enumerate(package.cases[1:], 2)]
        revision, settings = "a" * 40, "b" * 64
        evaluator = gate.evaluator_digest()
        ledger = self.root / "ledger.db"
        initialize_ledger(ledger)
        claim_round(ledger, package, mode="new", arm="candidate", revision=revision,
                    evaluator_digest=evaluator, settings_digest=settings)
        pending = self.root / "pending.json"
        report = {"suite": "relay-next-rotating-cohort", "status": "PENDING_JUDGMENT",
                  "cohort_sha256": pin, "evaluator_sha256": evaluator, "commit_sha": revision,
                  "round": {"id": package.round_id, "arm": "candidate", "mode": "new",
                            "settings_sha256": settings, "counts_as_new_round": True},
                  "cases": cases}
        gate.judgment_commitment(SimpleNamespace(ledger=ledger), package, report,
                                 gate.receipt_sha256(report), register=True)
        write_receipt(pending, report)
        self.assertEqual(gate.receipt_sha256(report), sha256(pending.read_bytes()).hexdigest())
        output = self.root / "final.json"
        argv = ["accept_relay_next", "--package", str(path), "--package-sha256", pin,
                "--ledger", str(ledger), "--review-pending", str(pending), "--judge-packets", str(self.packets),
                "--judge-reviews", str(self.reviews), "--output", str(output)]
        tampered = self.root / "tampered.json"
        write_receipt(tampered, {**report, "cases": [{**judged, "status": "FAILED"}, *cases[1:]]})
        forged_argv = [str(tampered) if item == str(pending) else item for item in argv]
        with (patch("sys.argv", forged_argv), redirect_stderr(io.StringIO()),
              self.assertRaises(SystemExit) as rejected):
            gate.main()
        self.assertEqual(rejected.exception.code, 2)
        self.assertFalse(output.exists())
        with (patch("sys.argv", argv), patch.object(gate, "AcceptanceProfile") as model,
              patch.object(gate, "measure") as dispatch, redirect_stdout(io.StringIO()) as stdout):
            self.assertEqual(gate.main(), 0)
        self.assertTrue(json.loads(stdout.getvalue())["counts_as_new_round"])
        model.assert_not_called()
        dispatch.assert_not_called()
        final = json.loads(output.read_text())
        self.assertTrue(final["summary"]["full_cohort_target_met"])
        self.assertEqual(final["judgment_source_sha256"], sha256(pending.read_bytes()).hexdigest())
        self.assertNotIn(CRITERIA[0]["description"], output.read_text())
        self.verdict(judged, identity=package.reviewer, correct=False)
        alternate = self.root / "different-verdict.json"
        with (patch("sys.argv", [*argv[:-1], str(alternate)]), redirect_stderr(io.StringIO()),
              self.assertRaises(SystemExit) as rejected):
            gate.main()
        self.assertEqual(rejected.exception.code, 2)
        self.assertFalse(alternate.exists())

    async def test_real_workbench_restore_and_digest_rejection(self):
        original = self.root / "original"
        async with gate.local.chat_api(original, MODEL_SETTINGS) as api:
            made = (await api.post("/api/projects/default/conversations",
                                   json={"title": "Synthetic restored state"})).raise_for_status().json()
        bundles = self.root / "archives"
        bundles.mkdir(mode=0o700)
        fixture = bundles / "snapshot"
        archive.backup(original, fixture, allow_missing_workspace=True)
        expected = sha256((fixture / archive.MANIFEST).read_bytes()).hexdigest()
        spec = relay_next_restore.validate(
            {"id": "snapshot", "format": "workbench", "project": "default", "sha256": expected}, "recovery")
        runtime = self.root / "runtime"
        runtime.mkdir(mode=0o700)
        self.assertEqual(relay_next_restore.restore(spec, bundles, runtime), runtime)
        async with gate.local.chat_api(runtime / "state", MODEL_SETTINGS) as restored:
            reopened = (await restored.get(f"/api/projects/default/conversations/{made['id']}")).raise_for_status()
            self.assertEqual(reopened.json()["title"], "Synthetic restored state")
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        with self.assertRaisesRegex(gate.CriterionFailed, "state_archive_digest_mismatch"):
            relay_next_restore.restore({**spec, "sha256": "a" * 64}, bundles, fresh)
        self.assertFalse((fresh / "state").exists())
        with self.assertRaises(ValueError):
            relay_next_restore.validate(spec, "page_state")

    def test_package_rejects_unsupported_starting_state_before_runtime(self):
        raw = _dummy_package(1)
        case = judged_case()
        raw["cases"][0] = {"id": "opaque", "group": case.group, "prompts": list(case.prompts), "grade": case.grade,
                           "check": case.check, "state": {**case.state, "kind": "fabricated_checkpoint"}}
        path = self.root / "invalid.json"
        body = json.dumps(raw).encode()
        path.write_bytes(body)
        with self.assertRaisesRegex(PackageError, "judged_starting_state_unsupported"):
            load_package(path, sha256(body).hexdigest())
