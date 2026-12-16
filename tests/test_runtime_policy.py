"""Synthetic research → protected attestation → ordinary conversation → rollback."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx

from lab.learning import protocol, research
from lab.learning.contracts import LearningError
from lab.learning.policies import _validate_evidence, evidence_binding
from models import ProviderUnavailable
from strategy_contract import DynamicStrategy
from tests.test_dynamic_conversation import AUDIO, GOAL, TACTILE, gateway, graph, work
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


def seed_study(store, scope, baseline, candidate, family):
    """Synthetic study for policy transitions. No model outcomes or real approval."""
    from uuid import uuid4
    from lab.learning.contracts import identity
    from memory.store import now, packed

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
    return exp


class RuntimeEligibilityTests(LocalAPI):
    def test_auto_policy_cannot_redirect_model_selection(self):
        provider = gateway(lambda *_: self.fail("Admission must not query the model"))
        verified = MODEL["name"]
        with patch.object(provider, "uses_ollama", True), patch.object(provider, "_confirmed_chat_models") as models:
            for installed, allowed in (((), False), ((verified,), True), (("other",), False),
                                       ((verified, "other"), False)):
                with self.subTest(installed=installed):
                    models.return_value = installed
                    self.assertEqual(provider.runtime_model_fixed(verified), allowed)
            with provider.pin_runtime_model("other"):
                self.assertFalse(provider.runtime_model_fixed(verified))
            with provider.pin_runtime_model(verified):
                self.assertTrue(provider.runtime_model_fixed(verified))
            self.assertFalse(provider.runtime_model_fixed(verified))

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

            fail_graph = False

            async def contestant(system, data, payload):
                if "Return a JSON object {rationale, work}" in system:
                    reply = (response("{}") if fail_graph else
                             graph(AUDIO, TACTILE) if data["max_workers"] >= 2 else graph(AUDIO))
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
                # Dynamic carries the approved worker cap into the fixed fallback.
                fail_graph = True
                fallback = await message()
                self.assertEqual(fallback["status"], "completed", fallback["error"])
                self.assertEqual(fallback["plan"]["mode"], "specialist")
                self.assertTrue(runtime.store.planned_runtime_policy(fallback["id"])["applied"])
                fail_graph = False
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
        from backend.local_learning import LocalLearning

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
                exp = seed_study(store, scope, baseline, candidate, family)
                attestation = {
                    **AGGREGATE,
                    "candidate_digest": tag * 64,
                    "binding_digest": evidence_binding("default", exp, {**exact, "family": family}),
                }
                result = await client.post(
                    route,
                    headers=self.auth(),
                    json={
                        "experiment_id": exp["id"],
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

    async def test_only_tagged_auto_deep_graphs_apply_exact_separately_approved_policy(self):
        async with self.server() as (app, client):
            learning = app.state.learning
            runtime = app.state.conversation_runs
            exp = seed_study(learning.state.store, self.mock_scope(learning), protocol.DEFAULT,
                             protocol.variant("single_agent"), 1)
            scope = {"path": "auto_deep_graph", "hardware": HARDWARE, "language": "en", "family": 1,
                     "max_tokens": 12000, "timeout_seconds": 60, "context_tokens": 8192}
            pins = {"model": MODEL["name"], "model_digest": MODEL["digest"], "revision": REVISION}
            route = ROUTE + "/runtime-policies"

            async def stage(path):
                binding = evidence_binding("default", exp, {**scope, **pins, "path": path})
                return await client.post(route, headers=self.auth(), json={
                    "experiment_id": exp["id"], "scope": scope, "evidence": {**AGGREGATE, "binding_digest": binding}
                })

            self.assertEqual((await stage("conversation")).status_code, 422)
            policy = (await stage(scope["path"])).raise_for_status().json()
            controls = route + "/" + policy["id"]
            review = {"review_digest": policy["review_digest"]}
            goal = "Compare the profit margins, then recommend a pricing strategy."
            limits = []
            pause, entered, released = None, asyncio.Event(), asyncio.Event()
            fail_graph = False
            change_identity = False
            worker_pins = []

            async def contestant(system, data, payload):
                if "Software delivery intent." in system:
                    reply = response('{"intent":"other","target":"none"}')
                elif "Return a JSON object {rationale, work}" in system:
                    if pause == "plan":
                        entered.set()
                        await asyncio.Event().wait()
                    if pause == "withdraw":
                        entered.set()
                        await released.wait()
                    limits.append(data["max_workers"])
                    if change_identity:
                        digest.return_value = "sha256:" + "c" * 64
                    margin = work("margin", "Cost analyst", "Compare margins and recommend prices")
                    pricing = work("price", "Pricing analyst", "Recommend prices", depends_on=["margin"])
                    reply = (response("{}") if fail_graph else
                             graph(margin, pricing) if data["max_workers"] >= 2 else graph(margin))
                else:
                    worker_pins.append(provider._pin())
                    if pause == "worker":
                        entered.set()
                        await asyncio.Event().wait()
                    reply = response("Check the margin net of operating costs before choosing a price.")
                return httpx.Response(200, json={**reply.json(), "model": payload["model"]})

            provider = gateway(contestant)
            self.enterContext(patch.object(runtime.orchestrator, "gateway", provider))
            self.enterContext(patch.object(provider, "verify_runtime_model",
                                            AsyncMock(return_value=(MODEL["name"], 8192))))
            digest = self.enterContext(patch("backend.runtime_policy.model_digest", return_value=MODEL["digest"]))
            self.enterContext(patch("backend.runtime_policy.hardware_scope", return_value=HARDWARE))
            chats = "/api/projects/default/conversations"
            actor = self.auth("operator")
            tags = {"runtime_family": 1, "runtime_language": "en"}

            async def start(**body):
                chat = (await client.post(chats, headers=actor, json={"title": "Margins"})).raise_for_status().json()
                return await client.post(f"{chats}/{chat['id']}/messages", headers=actor, json={
                    "prompt": goal, "mode": "auto", "strength": "deep", **body
                })

            def run_url(request):
                run = request.raise_for_status().json()
                return f"{chats}/{run['conversation']}/runs/{run['id']}"

            async def finish(request, expected="completed"):
                key = request.raise_for_status().json()["id"]
                if key in runtime._jobs:
                    await asyncio.wait_for(runtime._jobs[key].task, 5)
                record = (await client.get(run_url(request), headers=actor)).raise_for_status().json()
                self.assertEqual(record["status"], expected, record["error"])
                return record, runtime.store.planned_runtime_policy(key)

            async def interrupt(stage):
                nonlocal pause
                pause = stage
                entered.clear()
                request = await start(**tags)
                run = run_url(request)
                await asyncio.wait_for(entered.wait(), 5)
                (await client.post(run + "/cancel", headers=actor)).raise_for_status()
                pause = None
                return run, runtime.store.planned_runtime_policy(request.json()["id"])

            for invalid in ({"strength": "medium"}, {"strength": "strong"}, {"runtime_language": None},
                            {"replies": [{"comment": "Explain", "quote": "X"}]}):
                self.assertEqual((await start(**{**tags, **invalid})).status_code, 422)
            with patch.object(provider, "runtime_model_fixed", return_value=True):
                pending, trace = await finish(await start(**tags))
                self.assertIsNone(trace)
                self.assertEqual(pending["plan"]["mode"], "dynamic")
                self.assertGreater(limits[-1], 1)
                (await client.post(controls + "/approve", headers=self.auth(), json=review)).raise_for_status()
                self.assertEqual((await client.get(ROUTE + "/strategies", headers=actor)).json(), {"strategies": []})
                auto_routes = ROUTE + "/strategies?path=auto_deep_graph"
                self.assertEqual((await client.get(auto_routes, headers=actor)).json(),
                                 {"strategies": [{"family": 1, "language": "en"}]})
                self.assertEqual((await client.get(ROUTE + "/strategies?path=unknown", headers=actor)).status_code,
                                 422)
                with patch.object(provider, "runtime_model_fixed", return_value=False) as model_check:
                    default, trace = await finish(await start(**tags))
                    model_check.assert_called_once_with(MODEL["name"])
                    self.assertIsNone(trace)
                    self.assertEqual(default["plan"]["strategy"], DynamicStrategy().as_data())
                for fields in ({}, {**tags, "runtime_family": 2}, {**tags, "runtime_language": "he"},
                               {**tags, "mode": "dynamic", "strength": "medium"}):
                    with self.subTest(fields=fields):
                        default, trace = await finish(await start(**fields))
                        self.assertIsNone(trace)
                        self.assertGreater(limits[-1], 1)
                        self.assertEqual(default["plan"]["strategy"], DynamicStrategy().as_data())
                simple, trace = await finish(await start(**tags, prompt="What is 12 + 8?"))
                self.assertIsNone(trace)
                self.assertEqual(simple["plan"]["mode"], "direct")
                before = list(worker_pins)
                change_identity = True
                invalidated, trace = await finish(await start(**tags), "failed")
                self.assertEqual(invalidated["error"]["code"], "model_identity_unconfirmed")
                self.assertIsNone(trace)
                self.assertEqual(worker_pins, before)
                change_identity = False
                digest.return_value = MODEL["digest"]
                active, trace = await finish(await start(**tags))
                self.assertEqual((active["mode"], active["plan"]["mode"]), ("auto", "dynamic"))
                self.assertEqual((trace["id"], trace["applied"], trace["scope"]["path"]),
                                 (policy["id"], True, scope["path"]))
                self.assertEqual(limits[-1], 1)
                self.assertEqual(len(active["plan"]["nodes"]), 1)
                self.assertEqual(active["plan"]["strategy"], policy["candidate"])
                await self._check_inflight_withdrawal(runtime, start, finish, tags, worker_pins)
                fail_graph = True
                baseline, _ = await finish(await start())
                worker_pins.clear()
                with patch.object(runtime.runtime_policies, "identity_current", return_value=False) as recheck:
                    fallback, trace = await finish(await start(**tags))
                    recheck.assert_not_called()
                self.assertTrue(worker_pins)
                self.assertEqual(set(worker_pins), {None})
                self.assertNotEqual(fallback["plan"]["mode"], "dynamic")
                self.assertEqual(len(fallback["plan"]["nodes"]), len(baseline["plan"]["nodes"]))
                self.assertEqual((trace["id"], trace["applied"]), (policy["id"], False))
                fixed_run, trace = await interrupt("worker")
                self.assertFalse(trace["applied"])
                fail_graph = False
                run, trace = await interrupt("plan")
                self.assertIsNone(trace)
                from backend.conversation_runs import DurableBudget

                resume = runtime.store.resume

                def resume_near_limit(*args, **kwargs):
                    record = resume(*args, **kwargs)
                    record["usage"]["elapsed_ms"] = 59000
                    return record

                with (patch.object(runtime.store, "resume", side_effect=resume_near_limit),
                      patch("backend.conversation_runs.DurableBudget", wraps=DurableBudget) as cap):
                    resumed, trace = await finish(await client.post(run + "/resume", headers=actor))
                    self.assertEqual(cap.call_args.kwargs["timeout_seconds"], 1)
                self.assertEqual(trace["id"], policy["id"])
                self.assertEqual(resumed["plan"]["strategy"], policy["candidate"])
                run, trace = await interrupt("worker")
                self.assertTrue(trace["applied"])
                # A second chat is preparing this strategy when the administrator
                # withdraws it. No worker may start from the abandoned plan.
                pause = "withdraw"
                entered.clear()
                preparing = await start(**tags)
                await asyncio.wait_for(entered.wait(), 5)
                prior_workers = list(worker_pins)
                (await client.post(controls + "/rollback", headers=self.auth(), json=review)).raise_for_status()
                released.set()
                pause = None
                stopped, trace = await finish(preparing, "failed")
                self.assertEqual(stopped["error"]["code"], "invalid_plan")
                self.assertIsNone(trace)
                self.assertEqual(worker_pins, prior_workers)
                resumed, _ = await finish(await client.post(run + "/resume", headers=actor), "failed")
                self.assertEqual(resumed["error"]["code"], "invalid_plan")
                restored, trace = await finish(await client.post(fixed_run + "/resume", headers=actor))
                self.assertFalse(trace["applied"])
                self.assertEqual(restored["plan"]["mode"], fallback["plan"]["mode"])
                self.assertEqual((await client.get(auto_routes, headers=actor)).json(), {"strategies": []})
                after, trace = await finish(await start(**tags))
                self.assertIsNone(trace)
                self.assertEqual(after["plan"]["strategy"], DynamicStrategy().as_data())

    async def _check_inflight_withdrawal(self, runtime, start, finish, tags, worker_pins):
        # Simulate withdrawal at three precise boundaries after the plan was saved.
        execute = runtime.orchestrator.execute_step
        allowed = runtime.runtime_policies.still_active

        async def withdraw(*args, **kwargs):
            nonlocal revoked
            revoked = True
            if boundary == "retry":
                raise ProviderUnavailable("Temporarily unreachable")
            if boundary == "delta":
                await kwargs["on_delta"]("unapproved")
                return {"answer": "unapproved", "simulated": False}
            # A normal node can make several model calls or wait for admission.
            return await execute(*args, **kwargs)

        def active(*args):
            return not revoked and allowed(*args)

        with patch.object(runtime.runtime_policies, "still_active", return_value=False):
            # Losing approval as the planner acquires a lease must not be
            # caught as a malformed generated plan and retried as a fixed run.
            stopped, trace = await finish(await start(**tags), "failed")
            self.assertEqual(stopped["error"]["code"], "invalid_plan")
            self.assertIsNone(trace)
            self.assertIsNone(stopped["plan"])

        for boundary in ("retry", "delta", "dispatch"):
            with (self.subTest(withdrawn_before=boundary),
                  patch.object(runtime.runtime_policies, "still_active", side_effect=active),
                  patch.object(runtime.orchestrator, "execute_step", side_effect=withdraw) as step):
                revoked = False
                before = list(worker_pins)
                failed, trace = await finish(await start(**tags), "failed")
                self.assertTrue(trace["applied"])
                self.assertEqual(failed["error"]["code"], "invalid_plan")
                step.assert_awaited_once()
                self.assertEqual(before, worker_pins)
                node, = failed["steps"].values()
                self.assertEqual(node["attempts"], 1)
                self.assertIsNone(node["checkpoint"])
                events = runtime.store.events("default", failed["conversation"], failed["id"])
                self.assertFalse(any(event["kind"] == "answer_delta" for event in events))
