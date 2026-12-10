"""Synthetic research → protected attestation → ordinary conversation → rollback."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx

from lab.learning import protocol, research
from lab.learning.contracts import LearningError
from lab.learning.policies import _validate_evidence, evidence_binding
from strategy_contract import DynamicStrategy
from tests.test_dynamic_conversation import AUDIO, GOAL, TACTILE, gateway, graph
from tests.test_adaptive import response
from tests.test_local_learning import HARDWARE, LocalAPI, MODEL, REVISION, ROUTE


AGGREGATE = {
    "source": "protected_real_tasks",
    "dataset_digest": "a" * 64,
    "evaluator_digest": "b" * 64,
    "preregistration_digest": "c" * 64,
    "baseline_digest": "d" * 64,
    "candidate_digest": "e" * 64,
    "comparisons": 1,
    "pairs": 30,
    "gains": 11,
    "regressions": 0,
    "security_losses": 0,
    "unanswered": 0,
}


class RuntimeEligibilityTests(LocalAPI):
    def test_protected_receipt_rejects_synthetic_evidence_and_regressions(self):
        initial = {**AGGREGATE, "binding_digest": "1" * 64}
        _validate_evidence(initial)
        for bad in (
            {"source": "synthetic"},
            {"regressions": 1},
            {"security_losses": 1},
            {"gains": 3},
            {"unanswered": 1},
            {"comparisons": 2},
            {"case_answers": []},
            {"pairs": 29},
            {"candidate_digest": "d" * 64},
        ):
            with self.subTest(bad=bad), self.assertRaises(LearningError):
                _validate_evidence({**initial, **bad})


class RuntimePolicyTests(LocalAPI):
    async def test_frozen_local_study_policy_review_execution_and_rollback(self):
        async with self.server() as (app, client):
            learning = app.state.learning
            await learning.close()  # Advance one bounded unit at a time without clock delays.
            scope = self.mock_scope(learning)
            (
                await client.patch(
                    ROUTE, headers=self.auth(), json={"enabled": True, "daily_tokens": 8000000}
                )
            ).raise_for_status()
            candidate = protocol.variant("single_agent")
            answers = {}

            async def fixture(case, gateway, variant, *_):
                # This test-only contestant receives just the public task. Its precomputed fixture
                # table is never supplied to an application provider or used as real evidence.
                if not answers:
                    exp = learning.state.experiments("default")[0]
                    for stage in protocol.STAGES:
                        for entry in protocol.stages(exp["plan"], stage):
                            answers[entry.public.id] = (json.dumps(entry.expected), stage)
                answer, stage = answers[case.id]
                if variant != candidate and stage != "regressions":
                    answer = "{}"
                return {
                    "id": case.id,
                    "answer": answer,
                    "tokens": 32,
                    "calls": 1,
                    "elapsed_ms": 1,
                    "status": "answered",
                    "mode": "dynamic",
                    "usage": {"measured_tokens": 32, "measured_calls": 1, "uncertain_calls": 0},
                }

            with (
                patch.object(learning, "_scope", AsyncMock(return_value=(scope, None))),
                patch.object(
                    research,
                    "choose_hypothesis",
                    return_value=(("dynamic_agents", "Compare one bounded agent", candidate), None),
                ),
                patch("lab.learning.host.model_digest", return_value=MODEL["digest"]),
                patch("lab.learning.solver.solve", side_effect=fixture),
            ):
                for _ in protocol.STEPS:
                    await learning.tick()
            status = (await client.get(ROUTE, headers=self.auth())).raise_for_status().json()
            self.assertEqual(len(status["experiments"]), 1)
            exp = status["experiments"][0]
            self.assertEqual(
                (exp["state"], exp["eligibility"]["status"]), ("reviewable", "eligible_for_review")
            )
            for stage in ("development", "fresh"):
                self.assertEqual(exp["metrics"][stage]["paired"], 30)
                self.assertLess(exp["metrics"][stage]["exact_mcnemar_p"], research.RULE["alpha"])

            def covered(stage):
                return {
                    (r["family"], r["language"])
                    for r in exp["metrics"][stage]["strata"]
                    if 1 <= r["family"] <= 10
                }

            family, language = next(iter(covered("development") & covered("fresh")))
            route_scope = {
                "path": "conversation",
                "family": family,
                "language": language,
                "context_tokens": 8192,
                "max_tokens": 12000,
                "timeout_seconds": 60,
                "hardware": HARDWARE,
            }
            pins = {"model": MODEL["name"], "model_digest": MODEL["digest"], "revision": REVISION}
            exact = {**route_scope, **pins}
            attest = {**AGGREGATE, "binding_digest": evidence_binding("default", exp, exact)}
            body = {"experiment_id": exp["id"], "scope": route_scope, "evidence": attest}
            route = ROUTE + "/runtime-policies"
            for changed, code in (
                ({"evidence": {**attest, "binding_digest": "0" * 64}}, 422),
                ({"scope": {**route_scope, "max_tokens": 11000}}, 409),
                ({"scope": {**route_scope, "path": "worker"}}, 422),
            ):
                self.assertEqual(
                    (await client.post(route, json={**body, **changed}, headers=self.auth())).status_code,
                    code,
                )
            self.assertEqual(
                (await client.post(route, json=body, headers=self.auth("operator"))).status_code, 403
            )
            staged = (await client.post(route, json=body, headers=self.auth())).raise_for_status().json()
            self.assertEqual(staged["state"], "pending")
            controls = route + "/" + staged["id"]
            review = {"review_digest": staged["review_digest"]}
            for data, role, code in (({"review_digest": "0" * 64}, "admin", 409), (review, "operator", 403)):
                self.assertEqual(
                    (
                        await client.post(controls + "/approve", json=data, headers=self.auth(role))
                    ).status_code,
                    code,
                )
            self.assertIsNone(learning.policies.resolve("default", exact, DynamicStrategy()))
            (await client.post(controls + "/approve", json=review, headers=self.auth())).raise_for_status()
            self.assertEqual(
                (await client.post(route, json=body, headers=self.auth())).json()["id"], staged["id"]
            )
            options = ROUTE + "/strategies"
            self.assertEqual((await client.get(options, headers=self.auth("viewer"))).status_code, 403)
            listed = (await client.get(options, headers=self.auth("operator"))).raise_for_status().json()
            self.assertEqual(listed, {"strategies": [{"family": family, "language": language}]})
            self.assertIsNone(learning.policies.resolve("other", exact, DynamicStrategy()))
            for mismatch in (
                {"revision": "f" * 40},
                {"model_digest": "sha256:" + "8" * 64},
                {"hardware": {**HARDWARE, "cpu_cores": 2}},
                {"model": "other:local"},
                {"context_tokens": 4096},
                {"max_tokens": 11999},
                {"timeout_seconds": 61},
                {"path": "other"},
                {"language": "fr"},
                {"family": 42},
            ):
                self.assertIsNone(
                    learning.policies.resolve("default", {**exact, **mismatch}, DynamicStrategy())
                )
            self.assertIsNone(learning.policies.resolve("default", exact, DynamicStrategy(max_agents=1)))

            async def contestant(system, data, payload):
                if "Return a JSON object {rationale, work}" in system:
                    reply = graph(AUDIO, TACTILE) if data["max_workers"] >= 2 else graph(AUDIO)
                else:
                    reply = response("Provide audio captions and a tactile exhibit guide.")
                return httpx.Response(200, json={**reply.json(), "model": payload["model"]})

            provider = gateway(contestant)
            runtime = app.state.conversation_runs

            async def message():
                chats = "/api/projects/default/conversations"
                chat = (
                    (await client.post(chats, json={"title": "Test"}, headers=self.auth("operator")))
                    .raise_for_status()
                    .json()["id"]
                )
                url = f"{chats}/{chat}"
                body = {
                    "prompt": GOAL,
                    "mode": "dynamic",
                    "strength": "medium",
                    "runtime_family": family,
                    "runtime_language": language,
                }
                run = (
                    (await client.post(url + "/messages", json=body, headers=self.auth("operator")))
                    .raise_for_status()
                    .json()["id"]
                )
                if run in runtime._jobs:
                    await asyncio.wait_for(runtime._jobs[run].task, 5)
                return (await client.get(f"{url}/runs/{run}", headers=self.auth())).raise_for_status().json()

            with (
                patch.object(runtime.orchestrator, "gateway", provider),
                patch.object(
                    provider,
                    "verify_runtime_model",
                    new_callable=AsyncMock,
                    return_value=(MODEL["name"], 8192),
                ),
                patch("backend.runtime_policy.model_digest", return_value=MODEL["digest"]),
                patch("backend.runtime_policy.hardware_scope", return_value=HARDWARE),
            ):
                active = await message()
                self.assertEqual(active["status"], "completed", active["error"])
                self.assertEqual(len(active["plan"]["nodes"]), 1)
                self.assertEqual(runtime.store.planned_runtime_policy(active["id"])["id"], staged["id"])
                # Restore retains the evidence but forces an independent administrator review.
                from backend.local_learning import LocalLearning

                LocalLearning(
                    learning.state.store,
                    learning.gateway,
                    learning.capacity,
                    learning.limits,
                    learning.root,
                    restore_hold=True,
                )
                self.assertFalse(learning.state.settings("default")["enabled"])
                self.assertIsNone(learning.policies.resolve("default", exact, DynamicStrategy()))
                self.assertEqual(
                    (await client.get(route, headers=self.auth())).json()["policies"][0]["state"], "held"
                )
                (
                    await client.post(controls + "/approve", json=review, headers=self.auth())
                ).raise_for_status()
                self.assertEqual(
                    (await client.post(controls + "/rollback", json=review, headers=self.auth())).json()[
                        "state"
                    ],
                    "rolled_back",
                )
                after = await message()
                self.assertEqual(after["status"], "completed", after["error"])
                self.assertEqual(len(after["plan"]["nodes"]), 3)
                self.assertIsNone(runtime.store.planned_runtime_policy(after["id"]))

    async def test_successor_rollback_restores_only_a_previously_approved_unheld_predecessor(self):
        """Seed synthetic aggregate studies to exercise policy-state transitions independently."""
        from uuid import uuid4
        from backend.local_learning import LocalLearning
        from lab.learning.contracts import identity
        from memory.store import now, packed

        async with self.server() as (app, client):
            service = app.state.learning
            store = service.state.store
            scope = self.mock_scope(service)
            runtime_scope = {
                "path": "conversation",
                "hardware": HARDWARE,
                "language": "en",
                "family": 1,
                "max_tokens": 12000,
                "timeout_seconds": 60,
                "context_tokens": 8192,
            }
            exact = {
                **runtime_scope,
                "model": MODEL["name"],
                "model_digest": MODEL["digest"],
                "revision": REVISION,
            }
            route = ROUTE + "/runtime-policies"

            async def stage(baseline, candidate, tag, *, family=1, expected_error=None):
                key = uuid4().hex
                plan = protocol.new_plan(adaptive=scope)
                plan["registered_at"] = now()
                plan["preregistration"] = research.preregistration(plan, baseline, candidate)
                exp = {"id": key, "baseline": baseline, "candidate": candidate}
                metrics = {
                    name: {
                        "paired": pairs,
                        "gains": pairs if name != "regressions" else 0,
                        "regressions": 0,
                        "security_losses": 0,
                        "baseline_unanswered": 0,
                        "candidate_unanswered": 0,
                        "baseline_dynamic": pairs,
                        "candidate_dynamic": pairs,
                        "candidate_passed": pairs,
                        "exact_mcnemar_p": 2 / 2**pairs,
                        "strata": [{"family": family, "language": "en", "paired": 1}],
                    }
                    for name, pairs in protocol.SIZES.items()
                }
                with store._write():
                    store._db.execute(
                        """INSERT INTO local_experiments(id,project,fingerprint,plan,baseline,candidate,
                        area,hypothesis,model,model_digest,revision,updated_at,state,reason,metrics) VALUES(
                        ?,'default',?,?,?,?,'strategy','Test-only policy fixture',?,?,?,?,'reviewable','repeatable_quality_gain',?)""",
                        (
                            key,
                            identity(exp),
                            packed(plan),
                            packed(baseline),
                            packed(candidate),
                            MODEL["name"],
                            MODEL["digest"],
                            REVISION,
                            now(),
                            packed(metrics),
                        ),
                    )
                attestation = {
                    **AGGREGATE,
                    "candidate_digest": tag * 64,
                    "binding_digest": evidence_binding("default", exp, {**exact, "family": family}),
                }
                result = await client.post(
                    route,
                    headers=self.auth(),
                    json={
                        "experiment_id": key,
                        "scope": {**runtime_scope, "family": family},
                        "evidence": attestation,
                    },
                )
                if expected_error:
                    self.assertEqual((result.status_code, result.json()["code"]), (409, expected_error))
                    return
                return result.raise_for_status().json()

            async def review(row, action):
                result = await client.post(
                    f"{route}/{row['id']}/{action}",
                    headers=self.auth(),
                    json={"review_digest": row["review_digest"]},
                )
                return result.raise_for_status().json()

            one, two = (
                protocol.variant("single_agent"),
                protocol.variant("dynamic", DynamicStrategy(max_agents=2)),
            )
            first = await stage(protocol.DEFAULT, one, "e")
            await review(first, "approve")
            await stage(one, two, "4", family=2, expected_error="baseline_mismatch")
            other = await stage(protocol.DEFAULT, two, "5", family=2)
            await review(other, "approve")
            second_scope = {**exact, "family": 2}
            self.assertEqual(
                service.policies.resolve("default", second_scope, DynamicStrategy())["id"], other["id"]
            )
            self.assertEqual(service.policies.resolve("default", exact, DynamicStrategy())["id"], first["id"])
            # Even with active incumbents, the configured default is still evaluated for new routes.
            await service.close()
            service.state.configure("default", True, 12000)
            with store._write():
                store._db.execute("UPDATE local_experiments SET updated_at='2000-01-01T00:00:00+00:00'")
            choose = research.choose_hypothesis

            def exhausted_incumbents(baseline, history, observations, *, has_repair):
                if baseline != protocol.DEFAULT:
                    return None, "strategy_catalog_exhausted"
                return choose(baseline, history, observations, has_repair=has_repair)

            with patch.object(research, "choose_hypothesis", side_effect=exhausted_incumbents):
                experiment, reason = service.state.current("default", scope, protocol.DEFAULT)
                self.assertIsNone(reason)
                self.assertEqual(experiment["baseline"], protocol.DEFAULT)
            second = await stage(one, two, "f")
            await review(second, "approve")
            await review(second, "rollback")
            self.assertEqual(service.policies.resolve("default", exact, DynamicStrategy())["id"], first["id"])
            third = await stage(one, two, "1")
            await review(third, "approve")
            LocalLearning(
                store, service.gateway, service.capacity, service.limits, service.root, restore_hold=True
            )
            await review(third, "approve")
            await review(third, "rollback")
            self.assertIsNone(service.policies.resolve("default", exact, DynamicStrategy()))
            await review(first, "approve")
            self.assertEqual(service.policies.resolve("default", exact, DynamicStrategy())["id"], first["id"])
