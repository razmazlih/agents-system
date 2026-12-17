"""Deterministic controller gates. The scripted replies do not perform inference."""

import asyncio
import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from agents import AgentRegistry
from execution.broker import Broker
from execution.protocol import ExecutionError
from execution.repository_edits import prepare_repository_edits
from execution.sandbox import SandboxResult
from orchestration.engineering import EngineeringRun
from models import BudgetExceeded, ProviderUnavailable, RunBudget
from orchestration.repository_agent import RepositoryAgent, broker_summary, check_receipt, key, parse_action, scope_limits, select_strategy
from orchestration.reports import InvalidReport


BASE, ORIGINAL = 'a' * 64, 'b' * 64


class BrokerFixture:
    def __init__(self):
        self.base = BASE
        self.ops = []
        self.paths = ['a.py']
        self.development = None

    async def call(self, project, op, args):
        self.ops.append(op)
        if op == 'repository.inspect':
            return {'base': self.base, 'source_sha256': ORIGINAL, 'editable_paths': self.paths, 'files': [{'path': 'a.py'}],
                    'development': self.development,
                    'checks': {'files': 1}, 'guidance': {'path': 'AGENTS.md', 'text': 'Example only'}}
        if op == 'repository.explore' and args['kind'] == 'read':
            source = 'def value():\n    return 1\n'
            offset = args.get('offset', 0)
            return {'path': 'a.py', 'offset': offset, 'content': source[offset:offset + args.get('limit', 1000)], 'next_offset': None}
        raise AssertionError(op)


class Decisions:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    async def generate(self, **kwargs):
        self.calls.append(kwargs)
        assert kwargs['allow_external'] is False
        response = next(self.responses)
        if isinstance(response, BaseException):
            raise response
        if callable(response):
            response = json.dumps(response(json.loads(kwargs["prompt"])))
        return SimpleNamespace(text=response, provider='mock', model='fixture', simulated=True,
                               input_tokens=10, output_tokens=8, latency_ms=1, cost_usd=0)


class RepositoryAgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.broker = BrokerFixture()
        self.copies = []
        self.events = []

    async def run_agent(self, responses, state=None, scope=None, *, timeout_seconds=10, user_context=()):
        self.model = Decisions(responses)
        runner = RepositoryAgent(self.broker, self.model, AgentRegistry.load())
        return await runner.run(project='p', goal='Update the existing value.',
                                scope={'editable_paths': ['a.py']} if scope is None else scope,
                                budget=RunBudget(16000, timeout_seconds=timeout_seconds), persist=self.copies.append,
                                emit=lambda *event: self.events.append(event), state=state, user_context=user_context)

    async def test_empty_scope_distinguishes_read_only_files_from_missing_checks(self):
        self.broker.paths = []
        with self.assertRaises(ExecutionError) as denied:
            await self.run_agent([], scope={})
        self.assertEqual((denied.exception.code, denied.exception.category), ("scope_denied", "source_profile"))
        self.assertFalse(self.model.calls)
        inspect = self.broker.call

        async def empty(project, op, args):
            return dict(await inspect(project, op, args), files=[], checks={"files": 0})

        with patch.object(self.broker, "call", empty):
            with self.assertRaises(ExecutionError) as no_files:
                await self.run_agent([], scope={})
            self.assertEqual(no_files.exception.category, "edit_scope")
            with self.assertRaises(ExecutionError) as no_checks:
                await self.run_agent([], scope={"test_only": True})
            self.assertEqual(no_checks.exception.code, "checks_unavailable")
            self.assertFalse(self.model.calls)

    async def test_denied_read_changes_next_choices_and_survives_resume_and_repagination(self):
        original = self.broker.call
        denied = []

        async def restricted(project, op, args):
            if args.get("path") == "outside.txt":
                denied.append(op)
                raise ExecutionError("scope_denied", "PRIVATE_REASON", category="read_scope")
            return await original(project, op, args)

        first = ['{"plan":["Inspect requirements"]}', '{"action":"read","path":"outside.txt"}']
        with patch.object(self.broker, "call", restricted), patch.object(Decisions, "uses_ollama", True, create=True):
            with self.assertRaises(asyncio.CancelledError):
                await self.run_agent([*first, asyncio.CancelledError()])
            retry = self.model.calls[-1]
            self.assertEqual(retry["response_schema"]["properties"]["path"]["enum"], ["a.py"])
            self.assertNotIn("PRIVATE_REASON", retry["prompt"])
            self.assertNotIn("outside.txt", retry["prompt"])
            self.assertIn("stop", json.loads(retry["prompt"])["correction"]["repair"])
            resume = next(s for s in reversed(self.copies) if s["stage"] == "act" and s["repairs"] == 1)
            with self.assertRaises(ExecutionError) as repeated:
                await self.run_agent(['{"action":"read","path":"outside.txt","offset":5}'], state=resume)
            self.assertEqual((repeated.exception.code, repeated.exception.category), ("scope_denied", "read_scope"))
            self.assertEqual(denied, ["repository.explore"])
            self.assertNotIn("outside.txt", str(self.events))
            with self.assertRaisesRegex(ExecutionError, "Model stopped"):
                await self.run_agent(['{"action":"read","path":"a.py"}', '{"action":"stop"}'],
                                     state=copy.deepcopy(resume))
            self.assertIn("return 1", self.model.calls[-1]["prompt"])

    async def test_literal_scope_can_only_narrow_existing_broker_paths(self):
        async def run(target, scope):
            runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
            await runner.run(project="p", goal=f"Update the repository. Edit only {target} and keep doc.md unchanged.",
                             scope=scope, budget=RunBudget(), emit=lambda *_: None, persist=self.copies.append)

        self.broker.paths = ["a.py", "b.py"]
        for target, scope in (("b.py", {"editable_paths": self.broker.paths}), ("missing.py", {})):
            model = Decisions([])
            with self.assertRaises(ExecutionError) as error:
                await run(target, scope)
            self.assertEqual(error.exception.code, "scope_denied")
            self.assertEqual(model.calls, [])
        model = Decisions(['{"plan":["Read the value"]}', '{"action":"patch","edits":['
                           '{"path":"b.py","search":"1","replacement":"2"}]}'])
        with self.assertRaisesRegex(ExecutionError, "outside the operator"):
            await run("a.py", {})
        self.assertEqual(json.loads(model.calls[0]["prompt"])["editable_paths"], ["a.py"])
        self.assertEqual(set(self.broker.ops), {"repository.inspect"})

    async def test_file_boundaries_apply_before_planning_and_cannot_be_relaxed_by_an_action(self):
        original = self.broker.call
        self.broker.paths = ["a.py", "b.py"]

        async def inspect(project, op, args):
            self.assertEqual(op, "repository.inspect")
            receipt = await original(project, op, args)
            return dict(receipt, files=[{"path": path} for path in self.broker.paths])

        with patch.object(self.broker, "call", inspect):
            for restriction in ("Limit edits to a.py.", "Changes must be restricted to a.py.",
                                "Leave b.py alone.", "Keep b.py as is.", "Only change a.py."):
                model = Decisions(['{"plan":["Fix the importer"]}', '{"action":"patch","edits":['
                                   '{"path":"b.py","search":"old","replacement":"new"}]}'])
                runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
                with self.subTest(restriction=restriction), self.assertRaisesRegex(ExecutionError, "outside the operator"):
                    await runner.run(project="p", goal="Repair this repository. " + restriction, scope={},
                                     budget=RunBudget(), emit=lambda *_: None, persist=self.copies.append)
                self.assertEqual(json.loads(model.calls[0]["prompt"])["editable_paths"], ["a.py"])

    async def test_deferred_file_reference_cannot_expand_to_both_editable_sources(self):
        original = self.broker.call
        self.broker.paths = ["a.py", "b.py"]

        async def inspect(project, op, args):
            self.assertEqual(op, "repository.inspect")
            receipt = await original(project, op, args)
            return dict(receipt, files=[{"path": path} for path in self.broker.paths])

        for goal in (
            "Fix a.py and b.py in this repository. Leave the second for later.",
            "Fix a.py and b.py in this repository. Update the second file tomorrow.",
            "תקן את a.py ואת b.py במאגר. את השני תשאיר לאחר כך.",
            "תקן את a.py ואת b.py במאגר. תקן את הקובץ השני רק מחר.",
        ):
            with self.subTest(goal=goal), patch.object(self.broker, "call", inspect):
                model = Decisions(['{"plan":["Read both files"]}', '{"action":"stop"}'])
                runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
                with self.assertRaises(ExecutionError) as error:
                    await runner.run(project="p", goal=goal, scope={}, budget=RunBudget(),
                                     emit=lambda *_: None, persist=self.copies.append)
                self.assertEqual(error.exception.code, "scope_denied")
                self.assertEqual(model.calls, [])

    def test_ordered_values_are_not_deferred_edits(self):
        from orchestration.delivery_intent import repository_constraints

        for goal in (
            "Fix a.py and b.py now. If the second timestamp is later, return it.",
            "Fix a.py and b.py now. Return the second value one second later.",
            "Fix a.py and b.py now. Return the second later date.",
            "Fix a.py and b.py now. If two jobs arrive, schedule the second one later.",
            "תקן את a.py ואת b.py עכשיו. אם הערך השני מגיע אחר כך, החזר אותו.",
        ):
            with self.subTest(goal=goal):
                self.assertFalse(repository_constraints(goal).blocked)

    async def test_an_unresolved_inner_limit_never_expands_to_the_whole_file(self):
        model = Decisions([])
        runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
        self.broker.paths = ["a.py"]
        for goal in (
            "Fix the return in a.py. Change just the function value. Keep tests unchanged.",
            "Modify a.py but only in its public methods.",
            "Fix a.py. Limit changes to the first class.",
            "Fix this repository. Restrict changes to a.py except the imports.",
            "Fix the return in a.py. Only touch the body of value. Keep tests unchanged.",
            "Fix the return in a.py. Leave the function definitions unchanged. Preserve tests.",
            "Fix the return in a.py. Preserve the public interface. Keep tests unchanged.",
            "Fix the return in a.py. Keep function value intact. Preserve tests.",
            "In the repository, fix only the function `value` in `a.py`. Preserve tests.",
            "תקן את הלוגיקה בקובץ a.py. רק בגוף הפונקציה value. אל תשנה את הבדיקות.",
            "תקן את הלוגיקה בקובץ a.py. שמור על הממשק הציבורי. אל תשנה את הבדיקות.",
            "In the future, fix the calculation. Edit only a.py.",
        ):
            with self.subTest(goal=goal), self.assertRaises(ExecutionError) as error:
                await runner.run(project="p", goal=goal, scope={}, budget=RunBudget(),
                                 emit=lambda *_: None, persist=self.copies.append)
            self.assertEqual(error.exception.code, "scope_denied")
        self.assertEqual(model.calls, [])
        self.assertEqual(set(self.broker.ops), {"repository.inspect"})

    async def test_unnamed_signature_requires_an_unambiguous_parsed_symbol_and_broker_guard(self):
        original = self.broker.call
        symbol = {"path": "a.py", "symbol": "value", "approximate": False}
        other = dict(symbol, path="test_a.py")
        goal = "Fix a.py in this repository. Keep the signature unchanged. Preserve tests."

        async def inspect(project, op, args):
            if op != "repository.inspect":
                self.assertEqual((op, args["body_only"], args["editable_paths"]),
                                 ("repository.explore", "value", ["a.py"]))
                raise asyncio.CancelledError()
            return dict(await original(project, op, args), symbols=rows)

        model = Decisions(['{"action":"read","path":"a.py"}'])
        runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
        with patch.object(self.broker, "call", inspect):
            for rows in ([], [symbol, None], [symbol, {}], [dict(symbol, symbol=42)], [symbol, dict(symbol, symbol="another")],
                         [dict(symbol, approximate=True)],
                         [symbol] + [other] * 23, [other, symbol]):
                allowed = rows == [other, symbol]
                with self.subTest(rows=len(rows)), self.assertRaises(asyncio.CancelledError if allowed else ExecutionError):
                    await runner.run(project="p", goal=goal, scope={}, budget=RunBudget(16000),
                                     emit=lambda *_: None, persist=self.copies.append)
                self.assertEqual(len(model.calls), int(allowed))

    async def test_call_boundary_protections_reach_the_broker_before_any_edit(self):
        original = self.broker.call
        self.broker.paths = ["a.py", "b.py"]

        async def guarded(project, op, args):
            if op == "repository.inspect":
                rows = [{"path": path, "symbol": "value", "approximate": False} for path in self.broker.paths]
                return dict(await original(project, op, args), symbols=rows)
            self.assertEqual((op, args.get("body_only"), args["editable_paths"]),
                             ("repository.explore", "value", ["a.py"]))
            self.assertEqual(args.get("no_imports", False), "without imports" in goal)
            raise asyncio.CancelledError()

        goals = ("תקן את הפעולה בקובץ a.py. אין לשנות את החתימה או את הבדיקות.",
                 "Our function is broken. Repair the calculation in a.py. Preserve the input, the API and tests.",
                 "Fix the parser in a.py without imports and keep the tests and function signature intact.")
        for goal in goals:
            with self.subTest(goal=goal), patch.object(self.broker, "call", guarded):
                model = Decisions(['{"action":"read","path":"a.py"}'])
                runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
                with self.assertRaises(asyncio.CancelledError):
                    await runner.run(project="p", goal=goal, scope={}, budget=RunBudget(16000),
                                     emit=lambda *_: None, persist=self.copies.append)
                self.assertIn("function body of value", model.calls[-1]["system"])

    async def test_function_body_scope_is_derived_from_the_goal_and_rechecked_on_resume(self):
        model = Decisions(['{"action":"read","path":"a.py"}', asyncio.CancelledError()])
        self.broker.paths = ["a.py", "other.py"]
        runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
        dispatch = self.broker.call
        scopes = []

        async def record(project, operation, args):
            if operation != "repository.inspect":
                scopes.append((operation, args["editable_paths"], args.get("body_only")))
            if operation == "repository.explore" and args["kind"] == "diff":
                raise asyncio.CancelledError()
            return await dispatch(project, operation, args)

        async def run(**options):
            await runner.run(project="p", goal="Repair only the function value in a.py. Preserve the signature.",
                             scope={}, budget=RunBudget(16000), persist=self.copies.append, emit=lambda *_: None, **options)

        with patch.object(self.broker, "call", record):
            with self.assertRaises(asyncio.CancelledError):
                await run()
            saved = copy.deepcopy(self.copies[-1])
            model.responses = iter([json.dumps({"action": "patch", "edits": [
                {"path": "a.py", "search": "return 1", "replacement": "return 2"}]})])
            with self.assertRaises(asyncio.CancelledError):
                await run(state=saved)
        self.assertEqual(scopes, [("repository.explore", ["a.py"], "value")] * 2)
        self.assertIn("function body", model.calls[-1]["system"])
        self.assertIn("value", model.calls[-1]["system"])

    async def test_requested_baseline_and_preservation_bind_the_broker_across_resume(self):
        original = self.broker.call
        checks = []

        async def broker(project, operation, args):
            if operation == "repository.inspect":
                return dict(await original(project, operation, args),
                            files=[{"path": path} for path in self.broker.paths])
            self.assertEqual(args["editable_paths"], ["a.py"])
            if operation == "repository.verify":
                checks.append(args["edits"])
                return dict(ok=bool(args["edits"]), source_sha256="c" * 64 if args["edits"] else ORIGINAL,
                            base=BASE, exit_code=0 if args["edits"] else 1,
                            tests=dict(run=1, failures=int(not args["edits"]), errors=0, skipped=0,
                                       expected_failures=0, unexpected_successes=0),
                            adoption=dict(candidate_id="e" * 32, base_revision=BASE,
                                          candidate_revision="d" * 64) if args["edits"] else None)
            if args["kind"] == "diff":
                return dict(source_sha256="c" * 64, candidate_revision="d" * 64,
                            changes=[{"path": "a.py", "diff": "changed", "truncated": False}])
            return await original(project, operation, args)

        self.broker.paths = ["a.py", "b.py"]
        change = {"path": "a.py", "search": "return 1", "replacement": "return 2"}
        model = Decisions([asyncio.CancelledError(), '{"action":"read","path":"a.py"}',
                           json.dumps({"action": "patch", "edits": [change]}),
                           '{"accept":true,"reason":"Correct across the requested range"}'])
        runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
        goal = "Fix this repo. Leave b.py unchanged. Run the tests before and after the fix and keep them unchanged."
        kwargs = dict(project="p", goal=goal, scope={}, emit=lambda *_: None, persist=self.copies.append)
        with patch.object(self.broker, "call", broker):
            with self.assertRaises(asyncio.CancelledError):
                await runner.run(**kwargs, budget=RunBudget())
            self.assertEqual(checks, [[]])
            self.assertTrue(self.copies[-1]["baseline_without_pass"])
            result = await runner.run(**kwargs, budget=RunBudget(), state=self.copies[-1])
        self.assertEqual(json.loads(model.calls[-1]["prompt"])["stage"], "review")
        self.assertIn("contrasting boundary input", model.calls[-1]["system"])
        self.assertEqual(checks, [[], [change]])
        self.assertEqual(result["completion"]["status"], "review_required")
        self.assertEqual(result["repository"]["repairs"], 0)
        pending = next(s for s in self.copies if s["stage"] == "review")
        model.responses = iter(['{"accept":false,"reason":"Breaks a boundary condition"}', '{"action":"stop"}'])
        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await runner.run(**kwargs, budget=RunBudget(), state=pending)
        self.assertIsNone(self.copies[-1]["adoption"])
        self.assertEqual(checks, [[], [change]])

    async def test_partial_target_authorization_and_protected_only_scope_fail_before_inference(self):
        model = Decisions([])
        runner = RepositoryAgent(self.broker, model, AgentRegistry.load())
        for constraint in ("Edit only a.py and b.py.", "Keep A.py unchanged.", "Edit only a.py. Leave a.py unchanged."):
            with self.subTest(constraint=constraint), self.assertRaises(ExecutionError) as error:
                await runner.run(project="p", goal="Fix this repo. " + constraint, scope={"editable_paths": ["a.py"]},
                                 budget=RunBudget(), emit=lambda *_: None, persist=self.copies.append)
            self.assertEqual(error.exception.code, "scope_denied")
        self.assertEqual(model.calls, [])

    async def test_advisory_plan_output_failure_keeps_authorized_continuation_context(self):
        context = ["Preserve the existing ocean label when updating the selected report."]
        read = '{"action":"read","path":"a.py"}'
        for reason in ("output_limit", "thinking_exhausted"):
            with self.subTest(reason=reason), self.assertRaisesRegex(ExecutionError, "stopped before"):
                await self.run_agent([ProviderUnavailable("private provider detail", reason=reason), read,
                                      '{"action":"stop"}'], user_context=context)
            self.assertEqual(json.loads(self.model.calls[1]["prompt"])["earlier_user_context"], context)
        before = self.broker.ops.count("repository.explore")
        with self.assertRaises(ProviderUnavailable):
            await self.run_agent([ProviderUnavailable("private timeout", reason="timeout")], user_context=context)
        self.assertEqual(self.broker.ops.count("repository.explore"), before)
        failure = next(v for k, v in reversed(self.events) if k == "repository.stage")
        self.assertEqual((failure["stage"], failure["failure_reason"]), ("plan", "timeout"))
        self.assertNotIn("private timeout", str(self.events))

    async def test_recent_user_requirements_reach_the_repository_action_prompt(self):
        context = ["Use violet for the optional label in the next revision."]
        with self.assertRaisesRegex(ExecutionError, "stopped before a verified candidate"):
            await self.run_agent(['{"plan":["Inspect source"]}', '{"action":"stop"}'], user_context=context)
        self.assertEqual(json.loads(self.model.calls[-1]["prompt"])["earlier_user_context"], context)
        self.assertIn("Only the current request authorizes this task", self.model.calls[-1]["system"])

    async def test_direct_native_work_can_read_on_the_first_decision(self):
        with patch.object(Decisions, "supports_native_tools", True, create=True):
            with self.assertRaisesRegex(ExecutionError, "stopped before a verified candidate"):
                await self.run_agent(['{"action":"read","path":"a.py"}', '{"action":"stop"}'])
        self.assertIn("native_tools", self.model.calls[0])
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])
        self.assertIn("return 1", self.model.calls[1]["prompt"])
        self.assertEqual(len(self.model.calls), 2)

    async def test_invalid_native_decision_switches_the_following_action_to_structured(self):
        responses = ['{"plan":["Inspect source"]}', ProviderUnavailable("Bad tool call", reason="invalid_tool_call"),
                     '{"action":"read","path":"a.py"}', '{"action":"stop"}']
        with patch.object(Decisions, "supports_native_tools", True, create=True):
            with self.assertRaisesRegex(ExecutionError, "stopped before a verified candidate"):
                await self.run_agent(responses)
        self.assertIn("native_tools", self.model.calls[1])
        self.assertNotIn("native_tools", self.model.calls[2])
        self.assertIn("repository.explore", self.broker.ops)

    async def test_repeated_requests_with_changed_plan_stall_before_second_broker_dispatch(self):
        read = '{"action":"read","path":"a.py"}'
        equivalent = '{"action":"read","path":"a.py","offset":0,"plan":["Another wording"]}'
        with self.assertRaisesRegex(ExecutionError, 'Repeated actions'):
            await self.run_agent(['{"plan":["Inspect source and verify"]}', read, equivalent, read])
        self.assertEqual(self.broker.ops.count('repository.explore'), 1)
        self.assertEqual(self.copies[-1]['stalls'], 2)
        self.assertEqual(self.copies[-1]['model_calls'], 4)
        self.assertEqual(self.copies[-1]['provenance'][0]['simulated'], True)

    async def test_malformed_advisory_plan_can_continue_to_authorized_source_read(self):
        read = '{"action":"read","path":"a.py"}'
        with self.assertRaisesRegex(ExecutionError, 'stopped before a verified candidate'):
            await self.run_agent(['{"plan":[]}', read, '{"action":"stop"}'])
        self.assertIn('repository.explore', self.broker.ops)
        self.assertTrue(any(kind == 'repository.observation' and detail['action'] == 'plan_fallback'
                            for kind, detail in self.events))

    async def test_first_inspection_and_later_action_ignore_only_invalid_optional_plan(self):
        first = '{"action":"read","path":"a.py","limit":5,"plan":{"authority":"adopt"}}'
        second = '{"action":"read","path":"a.py","offset":5,"plan":[null]}'
        with self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent([first, second, '{"action":"stop"}'])
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore", "repository.explore"])
        self.assertEqual([call["offset"] for call in self.copies[-1]["read_context"]], [0, 5])
        self.assertNotIn("adopt", str(self.copies[-1]["plan"]))
        self.assertNotIn("action_format", self.copies[-1])
        with self.assertRaises(ExecutionError):
            await self.run_agent(['{"action":"read","path":"../bad","plan":[]}'])
        self.assertEqual(self.broker.ops.count("repository.explore"), 2)

    async def test_new_source_evidence_extends_a_small_scope_only_within_run_budget(self):
        reads = [json.dumps(dict(action="read", path="a.py", offset=index, limit=1)) for index in range(10)]
        with self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent(['{"plan":["Inspect source"]}', *reads, '{"action":"stop"}'])
        start = next(row for row in self.copies if row["stage"] == "plan")
        end = self.copies[-1]
        self.assertLess(start["limits"]["model_calls"], end["model_calls"])
        self.assertLessEqual(end["model_calls"], end["limits"]["model_calls"])
        self.assertLessEqual(end["limits"]["model_calls"], 16)
        self.assertEqual((end["limits"]["seconds"], end["limits"]["tokens"]), (10, 16000))

    async def test_opted_in_memory_is_bounded_untrusted_and_not_checkpointed(self):
        self.model = Decisions(['{"plan":["Inspect source"]}', '{"action":"read","path":"a.py"}',
                                '{"action":"stop"}'])
        runner = RepositoryAgent(self.broker, self.model, AgentRegistry.load())
        ref = "memory:" + "1" * 32 + "@1"
        memory = {"items": [
            {"reference": ref, "excerpt": "Preserve previous units", "title": "PRIVATE_TITLE"},
            {"reference": ref, "excerpt": "api_key=PRIVATE_VALUE"},
            {"reference": ref, "category": "repository", "excerpt": "PRIVATE_FROZEN_SOURCE"},
            {"reference": "shared:external@2", "excerpt": "PRIVATE_SHARED"},
        ]}
        with self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await runner.run(project="p", goal="Correct the value.", scope={"editable_paths": ["a.py"]},
                             budget=RunBudget(24000), persist=self.copies.append, memory=memory,
                             emit=lambda *event: self.events.append(event))
        prompt = json.loads(self.model.calls[1]["prompt"])
        self.assertEqual(prompt["untrusted_project_evidence"], [
            {"reference": ref, "excerpt": "Preserve previous units"}])
        self.assertNotIn("PRIVATE_", str(self.model.calls))
        self.assertNotIn("Preserve previous units", str(self.copies) + str(self.events))

    async def test_tight_window_keeps_the_latest_turn_alongside_a_partial_source_read(self):
        import httpx
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        evidence = []
        requirement = "Use a tuple for the additional return value and retain the default."
        inspect = self.broker.call

        async def broker(project, operation, arguments):
            if operation == "repository.explore":
                return dict(path="a.py", offset=0, content="a" * 600, next_offset=None)
            return await inspect(project, operation, arguments)

        def reply(payload):
            evidence.append(json.loads(payload["messages"][-1]["content"]))
            answer = '{"action":"read","path":"a.py"}' if len(evidence) == 1 else '{"action":"stop"}'
            return httpx.Response(200, json=native(payload["model"], answer))

        gateway = make_gateway(reply, pinned_model=LIGHT, env={"MODEL_CONTEXT_TOKENS": "2048"})
        runner = RepositoryAgent(self.broker, gateway, AgentRegistry.load())
        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await runner.run(project="p", goal="Apply the change we discussed.", scope={"editable_paths": ["a.py"]},
                             budget=RunBudget(12000), user_context=[requirement],
                             persist=self.copies.append, emit=lambda *event: self.events.append(event))
        self.assertEqual(evidence[-1]["earlier_user_context"], [requirement])
        source = evidence[-1]["observation"]["data"]
        self.assertGreater(len(source["content"]), 0)
        self.assertEqual(source["next_offset"], len(source["content"]))

    async def test_read_budget_is_refreshed_before_cutting_a_completed_source_page(self):
        from execution.source_index import source_excerpt

        fresh = False
        source = "def labels(rows):\n    # Keep caller ordering, whitespace and duplicate rows.\n    return tuple(rows)\n"
        original = self.broker.call

        async def refresh(*_):
            nonlocal fresh
            fresh = True

        def preview(self, agent, route, size, maximum, budget, **options):
            return maximum if fresh else 0

        async def read(project, operation, args):
            nonlocal fresh
            if operation == "repository.explore" and args["kind"] == "read":
                fresh = False  # The previous generation and broker read outlived a telemetry sample.
                return source_excerpt("a.py", source, args["offset"], args["limit"])
            return await original(project, operation, args)

        with (patch.object(Decisions, "refresh_local_models", refresh, create=True),
              patch.object(Decisions, "request_output_limit", preview, create=True),
              patch.object(self.broker, "call", read), self.assertRaisesRegex(ExecutionError, "Model stopped")):
            await self.run_agent(['{"action":"read","path":"a.py"}', '{"action":"stop"}'])
        request = self.model.calls[-1]
        observed = json.loads(request["prompt"])["observation"]["data"]
        self.assertEqual(observed["content"], source)
        self.assertIsNone(observed["next_offset"])
        self.assertIn("literal", request["system"])
        self.assertIn("enumerate", request["system"])
        self.assertEqual(self.broker.ops, ["repository.inspect"])

    async def test_previous_source_rule_survives_a_different_patch_failure_on_the_same_revision(self):
        original = self.broker.call
        snapshot = {"a.py": b"def value():\n    return 1\n"}

        async def broker(project, operation, args):
            if operation == "repository.explore" and args["kind"] == "diff":
                prepare_repository_edits(snapshot, args["edits"], {"a.py"})
                self.fail("Neither refused proposal should be executable")
            return await original(project, operation, args)

        def edit(search, replacement):
            return json.dumps({"action": "patch", "edits": [
                {"path": "a.py", "search": search, "replacement": replacement},
            ]})

        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent(['{"action":"read","path":"a.py"}',
                                  edit("return 1", "return sum(range(len([1])))"),
                                  edit("", "return 2"), '{"action":"stop"}'], timeout_seconds=60)
        last = self.model.calls[-1]
        self.assertIn("variable range", last["system"])
        self.assertIn("empty search", json.loads(last["prompt"])["correction"]["repair"])
        self.assertEqual(self.copies[-1]["candidate"], ORIGINAL)
        self.assertNotIn("repository.verify", self.broker.ops)

    async def test_rejected_source_gets_a_specific_alternative_without_resending_the_attempt(self):
        original = self.broker.call
        snapshot = {"a.py": b"def value():\n    return 1\n"}
        refused = []

        async def broker(project, operation, args):
            if operation == "repository.explore" and args["kind"] == "diff":
                refused.append(args["edits"])
                prepare_repository_edits(snapshot, args["edits"], {"a.py"})
                self.fail("An invalid proposal was executable")
            return await original(project, operation, args)

        def edit(statement):
            return json.dumps({"action": "patch", "edits": [
                {"path": "a.py", "search": "return 1", "replacement": "secret_value = [1]\n    " + statement},
            ]})

        indexed = edit("return sum(i for i in range(len(secret_value)))")
        mutation = edit("secret_value.append(2)\n    return 2")
        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent(['{"action":"read","path":"a.py"}', indexed, mutation, mutation,
                                  '{"action":"stop"}'], timeout_seconds=60)
        self.assertEqual(len(refused), 2)
        self.assertIn("enumerate(", self.model.calls[2]["system"])
        for call in self.model.calls[3:]:
            self.assertIn("scalar", call["system"])
            self.assertNotIn("secret_value", call["system"] + call["prompt"])
            self.assertIn("return 1", call["prompt"])
        self.assertNotIn("repository.verify", self.broker.ops)

    async def test_two_denials_of_the_same_kind_request_one_alternative_before_dispatch(self):
        from execution.source_index import source_excerpt

        original = self.broker.call
        snapshot = {"a.py": b"def value():\n    return 1\n"}
        attempts = []

        async def broker(project, operation, args):
            if operation == "repository.explore" and args["kind"] == "read":
                return source_excerpt("a.py", snapshot["a.py"].decode(), args["offset"], args["limit"])
            if operation == "repository.explore" and args["kind"] == "diff":
                attempts.append(args["edits"])
                prepare_repository_edits(snapshot, args["edits"], {"a.py"})
                self.fail("Neither proposal should run")
            return await original(project, operation, args)

        responses = ['{"action":"read","path":"a.py"}', *[
            json.dumps({"action": "patch", "edits": [{"path": "a.py", "search": "return 1",
                        "replacement": f"return sum(range({i}, len([1])))"}]}) for i in (1, 2)
        ], '{"plan":["Need a larger project scope"],"action":"stop"}']
        with (patch.object(Decisions, "uses_ollama", True, create=True), patch.object(self.broker, "call", broker),
              self.assertRaisesRegex(ExecutionError, "Model stopped")):
            await self.run_agent(responses, timeout_seconds=60)
        self.assertEqual(len(attempts), 2)
        self.assertNotIn("response_schema", self.model.calls[2])
        recovery = self.model.calls[-1]
        schema = recovery["response_schema"]
        self.assertEqual(schema["required"], ["plan", "action"])
        self.assertEqual(next(iter(schema["properties"])), "plan")
        self.assertEqual(schema["properties"]["plan"]["maxItems"], 1)
        self.assertEqual(schema["properties"]["edits"]["maxItems"], 1)
        self.assertIn("one complete", recovery["system"])
        self.assertIn("unchanged", recovery["system"])
        self.assertIn("stop", schema["properties"]["action"]["enum"])
        self.assertEqual(schema["properties"]["edits"]["items"]["properties"]["path"]["enum"], ["a.py"])
        self.assertEqual(schema["properties"]["edits"]["items"]["properties"]["search"]["enum"],
                         [snapshot["a.py"].decode().rstrip("\n")])
        self.assertIn("different approach", recovery["system"])
        self.assertIn("return 1", recovery["prompt"])
        self.assertNotIn("repository.verify", self.broker.ops)

    def test_retry_anchor_needs_a_complete_verified_preimage_already_shown_to_the_model(self):
        from execution.source_index import source_excerpt
        from orchestration.repository_agent import _retry_anchor

        text = "def volume(w, h):\n    return w + h\n"
        page = dict(source_excerpt("a.py", text, 0, 200), candidate_revision=BASE)
        state = dict(candidate_revision=BASE, editable_paths=["a.py"], edits=[], read_context=[page],
                     shown_coverage={key([BASE, "a.py"]): [[0, len(text)]]})
        self.assertEqual(_retry_anchor(state), text.rstrip("\n"))
        # A failed edit on a reviewed version can use that version's own
        # confirmed text. A read of the parent is never a valid substitute.
        rejected = dict(state, rejected_candidate=ORIGINAL, candidate=ORIGINAL,
                        editable_paths=["a.py", "b.py"], edits=[{"path": "a.py"}])
        self.assertEqual(_retry_anchor(rejected, rejected_path="a.py"), text.rstrip("\n"))
        for change in (dict(candidate=BASE), dict(candidate_revision=ORIGINAL),
                       dict(edits=[{"path": "b.py"}]), dict(editable_paths=["b.py"])):
            self.assertIsNone(_retry_anchor({**rejected, **change}, rejected_path="a.py"))
        for change in (dict(editable_paths=["b.py"]), dict(editable_paths=["a.py", "b.py"]),
                       dict(edits=[{}]), dict(candidate_revision=ORIGINAL), dict(shown_coverage={}),
                       dict(shown_coverage={key([BASE, "a.py"]): [[0, len(text)-1]]})):
            with self.subTest(change=change):
                self.assertIsNone(_retry_anchor({**state, **change}))
        for mutation in (dict(next_offset=40), dict(sha256=ORIGINAL), dict(candidate_revision=ORIGINAL),
                         dict(content="def volume(w, h):"), dict(end_offset=1), dict(offset=1)):
            with self.subTest(mutation=mutation):
                self.assertIsNone(_retry_anchor(dict(state, read_context=[{**page, **mutation}])))
        for other in (text + "total = 3\n", text + "\ndef helper():\n    pass\n", text + "    " + "א" * 480, "do_work()",
                      text + "    # keep this\n", "def f():\n    def g():\n        pass\n    return 1",
                      'def f():\n    """Contract."""\n    return 1\n', "def f( :\n    return 1"):
            new = dict(source_excerpt("a.py", other, 0, 4000), candidate_revision=BASE)
            self.assertIsNone(_retry_anchor(dict(state, read_context=[new],
                                                 shown_coverage={key([BASE, "a.py"]): [[0, len(other)]]})))

    async def test_repeated_denials_can_propose_body_lines_without_weakening_frozen_checks(self):
        source = "def extra(prices):\n    return 0\n"
        checked = ("import unittest\nfrom prices import extra\nclass Tax(unittest.TestCase):\n"
                   "    def test_extra(self): self.assertEqual(extra([2, 4, 7]), 11)\n")
        lines = ["    total = 0", "    for index, price in enumerate(prices):",
                 "        if index:", "            total += price", "    return total"]
        expected = source.splitlines()[0] + "\n" + "\n".join(lines) + "\n"
        runs = []

        def run(files, argv, **kwargs):
            self.assertEqual(files, {"prices.py": expected.encode(), "test_prices.py": checked.encode()})
            self.assertEqual(argv, ("python", "-m", "unittest", "discover"))
            with TemporaryDirectory() as path:
                for name, content in files.items():
                    (Path(path) / name).write_bytes(content)
                done = subprocess.run([sys.executable, "-B", *argv[1:]], cwd=path, text=True,
                                      capture_output=True, timeout=5)
            runs.append(done.returncode)
            return SandboxResult(done.returncode, done.stdout, done.stderr, {}, 1)

        with TemporaryDirectory() as path:
            broker = Broker(Path(path), SimpleNamespace(run=run), None)
            broker.dispatch("p", "files.import", {"files": {"prices.py": source, "test_prices.py": checked}})

            async def call(project, operation, arguments):
                return broker.dispatch(project, operation, arguments)

            self.broker = SimpleNamespace(call=call)
            actions = [{"action": "read", "path": "prices.py"}]
            for start in (0, 1):
                actions.append({"action": "patch", "edits": [{"path": "prices.py", "search": "return 0",
                                "replacement": f"return sum([prices[i] for i in range({start}, len(prices))])"}]})
            actions.append({"plan": ["Track the index with enumerate"], "action": "patch", "edits": [
                {"path": "prices.py", "search": source.rstrip("\n"), "body_lines": lines}]})
            with patch.object(Decisions, "uses_ollama", True, create=True):
                result = await self.run_agent(map(json.dumps, actions), scope={}, timeout_seconds=60)
            self.assertEqual(len(self.model.calls), 4)
            last = self.model.calls[-1]
            self.assertIn("body_lines", last["system"])
            self.assertNotIn('"replacement":', last["system"])
            self.assertIn("body_lines", last["response_schema"]["properties"]["edits"]["items"]["required"])
            self.assertEqual(runs, [0])
            self.assertEqual(result["verification"]["status"], "passed")
            self.assertTrue(result["repository"]["adoption"])
            self.assertEqual(broker.dispatch("p", "files.read", {"path": "prices.py"})["content"], source)

    def test_body_lines_require_one_exact_anchor_and_still_go_through_policy(self):
        from orchestration.repository_agent import _retry_edit, parse_action, _ActionFormat

        anchor = "def value(items):\n    return 0"
        edit = {"path": "a.py", "search": anchor, "body_lines": ["    return sum(range(len(items)))"]}
        value = {"action": "patch", "edits": [edit]}
        normal = parse_action(_retry_edit(value, anchor), ["a.py"])
        with self.assertRaisesRegex(ExecutionError, "python_range"):
            prepare_repository_edits({"a.py": anchor.encode()}, normal["edits"], {"a.py"})
        for change in ({"search": "return 0"}, {"other": 1}, {"replacement": "oops"},
                       *({"body_lines": lines} for lines in (None, 7, [], [2], ["    pass\n    pass"],
                         ["    pass\r"], ["pass"], ["    pass"] * 81, [" " * 513]))):
            with self.subTest(change=change), self.assertRaises(_ActionFormat):
                _retry_edit({**value, "edits": [{**edit, **change}]}, anchor)
        with self.assertRaises(_ActionFormat):
            _retry_edit(dict(value, edits=[edit, edit]), anchor)
        with self.assertRaises(ExecutionError):
            parse_action(_retry_edit(dict(value, edits=[dict(edit, path="b.py")]), anchor), ["a.py"])
        with self.assertRaises(_ActionFormat):
            parse_action(value, ["a.py"])

    async def test_compacted_page_continues_from_the_first_unseen_character_without_refetch(self):
        import httpx
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native
        from execution.source_index import source_excerpt
        from orchestration.repository_agent import _cached_page

        calls, prompts = [], []
        source = "abcאבג" * 300
        inspect = self.broker.call

        async def broker(project, operation, args):
            if operation == "repository.explore":
                calls.append(args)
                return source_excerpt("a.py", source, args["offset"], args["limit"])
            return await inspect(project, operation, args)

        def reply(payload):
            prompts.append(json.loads(payload["messages"][-1]["content"]))
            if len(prompts) == 1:
                action = dict(action="read", path="a.py", limit=1800)
            elif len(prompts) == 2:
                offset = prompts[-1]["observation"]["data"]["next_offset"]
                self.assertTrue(0 < offset < len(source))
                action = dict(action="read", path="a.py", offset=offset, limit=37)
            else:
                action = dict(action="stop")
            return httpx.Response(200, json=native(payload["model"], json.dumps(action)))

        gateway = make_gateway(reply, pinned_model=LIGHT, env={"MODEL_CONTEXT_TOKENS": "2048"})
        runner = RepositoryAgent(self.broker, gateway, AgentRegistry.load())
        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await runner.run(project="p", goal="Fix the value.", scope={"editable_paths": ["a.py"]},
                             budget=RunBudget(14000), persist=self.copies.append, emit=lambda *event: self.events.append(event))
        first, second = (prompt["observation"]["data"] for prompt in prompts[1:])
        self.assertEqual(len(calls), 1)
        self.assertEqual(second["offset"], first["next_offset"])
        self.assertEqual(second["content"], source[second["offset"]:second["offset"] + 37])
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertNotIn("warning", prompts[-1]["observation"])
        self.assertEqual(sum(k == "repository.dispatch" for k, _ in self.events), 2)
        saved = json.loads(json.dumps(self.copies[-1]))
        action = dict(path="a.py", offset=second["next_offset"], limit=30)
        self.assertIsNotNone(_cached_page(saved, action))
        self.assertIsNone(_cached_page(saved, dict(action, path="b.py")))
        self.assertIsNone(_cached_page(dict(saved, candidate_revision="f" * 64), action))

    async def test_small_context_keeps_source_and_policy_when_action_schema_cannot_fit(self):
        import httpx
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        requests = []
        replies = iter(('{"action":"read","path":"a.py"}', '[]', '{"action":"stop"}'))

        def reply(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], next(replies)))

        gateway = make_gateway(reply, pinned_model=LIGHT, env={"MODEL_CONTEXT_TOKENS": "2048"})
        runner = RepositoryAgent(self.broker, gateway, AgentRegistry.load())
        with self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await runner.run(project="p", goal="Update the existing value.", scope={"editable_paths": ["a.py"]},
                             budget=RunBudget(12000), persist=self.copies.append,
                             emit=lambda *event: self.events.append(event))
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])
        self.assertEqual(len(requests), 3)
        correction = requests[-1]
        self.assertEqual(correction["format"], "json")
        self.assertIn("untrusted", correction["messages"][0]["content"])
        data = json.loads(correction["messages"][-1]["content"])
        self.assertIn("return 1", data["observation"]["data"]["content"])
        self.assertEqual(data["action_format"]["code"], "invalid_json")

    async def test_legacy_cursor_keeps_its_action_and_model_limits_after_progress(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent(['{"plan":["Inspect source"]}', asyncio.CancelledError()])
        saved = copy.deepcopy(self.copies[-1])
        saved.pop("adaptive_limits", None)
        saved["limits"]["model_calls"] = saved["model_calls"] + 1
        with self.assertRaises(BudgetExceeded):
            await self.run_agent(['{"action":"read","path":"a.py"}'], saved)
        self.assertEqual(self.copies[-1]["limits"], saved["limits"])
        self.assertEqual(len(self.model.calls), 1)

    async def test_failed_baseline_keeps_latest_source_when_read_history_overflows(self):
        inspect = self.broker.call

        async def broker(project, operation, arguments):
            if operation == "repository.verify":
                return dict(ok=False, source_sha256=ORIGINAL, base=BASE, exit_code=1,
                            tests=dict(run=2, failures=1, errors=0, skipped=0, expected_failures=0, unexpected_successes=0),
                            diagnostic="tests_failed")
            if operation == "repository.explore":
                start = arguments["offset"]
                return dict(path="a.py", offset=start, content="a" * 1650 if not start else "b" * 1650,
                            next_offset=1650 if not start else None)
            return await inspect(project, operation, arguments)

        page = '{"action":"read","path":"a.py","offset":1650}'
        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent(['{"action":"read","path":"a.py"}', page, '{"action":"verify"}',
                                  page, '{"action":"stop"}'])
        prompt = json.loads(self.model.calls[-1]["prompt"])
        self.assertEqual([r["offset"] for r in prompt["recent_reads"]], [1650])
        self.assertTrue(prompt["observation"]["baseline"])
        self.assertIn("before any edit", prompt["correction"]["repair"])
        self.assertIn("read already ran", prompt["correction"]["warning"])
        self.assertFalse(prompt["verification"]["ok"])
        self.assertEqual(self.copies[-1]["repairs"], 0)
        self.assertIsNone(self.copies[-1]["adoption"])

    async def test_repeated_baseline_changes_the_proposal_without_dispatching_twice(self):
        inspect = self.broker.call
        checks = []

        async def broker(project, operation, arguments):
            if operation == "repository.verify":
                checks.append(arguments)
                return dict(ok=False, source_sha256=ORIGINAL, base=BASE, exit_code=1, diagnostic="tests_failed",
                            tests=dict(run=1, failures=1, errors=0, skipped=0, expected_failures=0, unexpected_successes=0))
            return await inspect(project, operation, arguments)

        verify = '{"action":"verify"}'
        with (patch.object(Decisions, "uses_ollama", True, create=True), patch.object(self.broker, "call", broker),
              self.assertRaisesRegex(ExecutionError, "Model stopped")):
            await self.run_agent(['{"action":"read","path":"a.py"}', verify, verify, '{"action":"stop"}'])
        self.assertEqual(len(checks), 1)
        self.assertNotIn("response_schema", self.model.calls[-2])
        correction = self.model.calls[-1]["response_schema"]["properties"]
        self.assertEqual(correction["edits"]["items"]["properties"]["path"]["enum"], ["a.py"])
        self.assertNotIn("enum", correction["path"])
        options = self.model.calls[-1]["response_schema"]["properties"]["action"]["enum"]
        self.assertNotIn("verify", options)
        self.assertTrue({"read", "search", "patch", "stop"} <= set(options))
        self.assertIsNone(self.copies[-1]["adoption"])

    async def test_automatic_failed_check_consumes_the_verify_action_for_that_revision(self):
        inspect = self.broker.call
        checks = []
        source, revision = "c" * 64, "d" * 64

        async def broker(project, operation, args):
            if operation == "repository.explore" and args.get("kind") == "diff":
                return dict(source_sha256=source, candidate_revision=revision,
                            changes=[dict(path="a.py", diff="-return 1\n+return 3", truncated=False)])
            if operation == "repository.verify":
                checks.append(args)
                return dict(ok=False, source_sha256=source, base=BASE, exit_code=1, diagnostic="tests_failed",
                            tests=dict(run=1, failures=1, errors=0, skipped=0, expected_failures=0, unexpected_successes=0))
            return await inspect(project, operation, args)

        with patch.object(self.broker, "call", broker), patch.object(Decisions, "uses_ollama", True, create=True):
            with self.assertRaisesRegex(ExecutionError, "Model stopped"):
                await self.run_agent(['{"action":"read","path":"a.py"}',
                                      '{"action":"patch","edits":[{"path":"a.py","search":"return 1","replacement":"return 3"}]}',
                                      '{"action":"verify"}', '{"action":"stop"}'])
        self.assertEqual(len(checks), 1)
        self.assertEqual(self.copies[-1]["repairs"], 1)
        retry = self.model.calls[-1]
        self.assertNotIn("verify", retry["response_schema"]["properties"]["action"]["enum"])
        self.assertEqual(json.loads(retry["prompt"])["verification"]["source_sha256"], source)
        self.assertIsNone(self.copies[-1]["adoption"])

    async def test_rejected_anchor_reuses_only_the_matching_candidate_read(self):
        original = self.broker.call

        async def broker(project, operation, args):
            if args.get("kind") == "diff":
                raise ExecutionError("invalid_edit", "private rejected proposal")
            return await original(project, operation, args)

        wrong = json.dumps({"action": "patch", "edits": [
            {"path": "a.py", "search": "wrong anchor", "replacement": "return 2"}]})
        with patch.object(self.broker, "call", broker), self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent(['{"action":"read","path":"a.py"}', wrong, '{"action":"stop"}'])
        prompt = json.loads(self.model.calls[-1]["prompt"])
        self.assertIn("return 1", prompt["observation"]["data"]["content"])
        self.assertIn("literal", prompt["correction"]["repair"])
        self.assertNotIn("private rejected", str(prompt))
        self.assertEqual(self.broker.ops.count("repository.explore"), 1)
        self.assertFalse(self.copies[-1]["edits"])

    async def test_repeated_read_warning_preserves_completed_source_for_next_decision(self):
        read = '{"action":"read","path":"a.py"}'
        with self.assertRaisesRegex(ExecutionError, 'Model stopped'):
            await self.run_agent(['{"plan":["Inspect source and verify"]}', read, read, '{"action":"stop"}'])
        data = json.loads(self.model.calls[-1]['prompt'])
        observation = data['observation']
        self.assertIn('already ran', observation['warning'])
        self.assertEqual(observation['data']['path'], 'a.py')
        self.assertIn('def value()', observation['data']['content'])
        self.assertEqual(data['completed_source_reads'], [{'path': 'a.py', 'offset': 0, 'next_offset': None}])
        self.assertEqual(self.broker.ops.count('repository.explore'), 1)

    async def test_covered_suffix_keeps_full_read_evidence_and_offers_unread_existing_source(self):
        inspect = self.broker.call
        self.broker.paths = ['a.py', 'b.py', 'new.py']

        async def with_second_source(project, op, args):
            result = await inspect(project, op, args)
            if op == 'repository.inspect':
                result['files'].append({'path': 'b.py'})
            return result

        initial = '{"action":"read","path":"a.py","offset":0}'
        suffix = '{"action":"read","path":"a.py","offset":20}'
        with patch.object(self.broker, 'call', with_second_source), self.assertRaisesRegex(ExecutionError, 'Repeated actions'):
            await self.run_agent(['{"plan":["Inspect and change the source"]}', initial, suffix, initial, initial],
                                 scope={'editable_paths': self.broker.paths})
        for call, warning in zip(self.model.calls[-2:], ['no new source', 'already ran'], strict=True):
            data = json.loads(call['prompt'])
            self.assertIn(warning, data['observation']['warning'].lower())
            self.assertEqual(data['observation']['data']['offset'], 0)
            self.assertIn('def value()', data['observation']['data']['content'])
            self.assertEqual(data['unread_editable_paths'], ['b.py'])
            self.assertEqual(data['completed_source_reads'], [{'path': 'a.py', 'offset': 0, 'next_offset': None}])
        self.assertEqual(self.broker.ops.count('repository.explore'), 2)
        self.assertEqual(self.copies[-1]['stalls'], 2)

    async def test_new_source_read_breaks_the_repeat_streak(self):
        first = '{"action":"read","path":"a.py","limit":4}'
        second = '{"action":"read","path":"a.py","offset":4}'
        with self.assertRaisesRegex(ExecutionError, 'Model stopped'):
            await self.run_agent([
                '{"plan":["Inspect source and verify"]}', first, first, second, second, '{"action":"stop"}',
            ])
        self.assertEqual(self.broker.ops.count('repository.explore'), 2)
        self.assertEqual(len(self.model.calls), 6)
        self.assertEqual(self.copies[-1]['stalls'], 1)

    async def test_pinned_source_read_also_breaks_the_repeat_streak(self):
        original = self.broker.call
        commit = "c" * 40

        async def pinned(project, op, args):
            if op == "repository.pinned_lookup":
                self.broker.ops.append(op)
                return {"commit": commit, "path": args["path"], "offset": args["offset"],
                        "content": "def value():\n"}
            receipt = await original(project, op, args)
            if op == "repository.inspect":
                receipt["checkout"] = {"commit": commit, "materialized": True, "files": 1}
            return receipt

        ordinary = '{"action":"read","path":"a.py"}'
        new_source = '{"action":"read_pinned","path":"b.py"}'
        with patch.object(self.broker, "call", pinned), self.assertRaisesRegex(ExecutionError, 'Model stopped'):
            await self.run_agent([
                '{"plan":["Inspect source and verify"]}', ordinary, ordinary, new_source, new_source, '{"action":"stop"}',
            ])
        self.assertEqual(self.broker.ops.count("repository.pinned_lookup"), 1)
        self.assertEqual(self.copies[-1]["stalls"], 1)

    async def test_same_returned_range_with_different_read_limit_is_not_progress(self):
        first = '{"action":"read","path":"a.py"}'
        same_range = '{"action":"read","path":"a.py","limit":1900}'
        with self.assertRaisesRegex(ExecutionError, 'Repeated actions'):
            await self.run_agent(['{"plan":["Inspect source"]}', first, first, same_range, same_range, '{"action":"stop"}'])
        self.assertEqual(self.broker.ops.count('repository.explore'), 2)
        self.assertEqual(len(self.model.calls), 5)

    async def test_overlapping_returned_ranges_track_coverage_across_resume(self):
        left = '{"action":"read","path":"a.py","limit":8}'
        extension = '{"action":"read","path":"a.py","offset":6,"limit":20}'
        union = '{"action":"read","path":"a.py","limit":500}'
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([
                '{"plan":["Inspect source"]}', left, left, extension, asyncio.CancelledError(),
            ], timeout_seconds=25)
        state = self.copies[-1]
        self.assertEqual(list(state["source_coverage"].values()), [[[0, 26]]])
        with self.assertRaisesRegex(ExecutionError, 'Repeated actions'):
            await self.run_agent([extension, union, union], state=json.loads(json.dumps(state)), timeout_seconds=25)
        self.assertEqual(self.copies[-1]["stalls"], 2)

    async def test_empty_source_read_does_not_break_the_repeat_streak(self):
        first = '{"action":"read","path":"a.py"}'
        empty = '{"action":"read","path":"a.py","offset":1000}'
        with self.assertRaisesRegex(ExecutionError, 'Repeated actions'):
            await self.run_agent(['{"plan":["Inspect source"]}', first, first, empty, empty])
        self.assertEqual(self.broker.ops.count('repository.explore'), 2)

    async def test_one_schema_correction_survives_resume_and_does_not_echo_the_reply(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent(['{"plan":["Read source"]}', '{"action":"read","offset":0}', asyncio.CancelledError()])
        saved = self.copies[-1]
        self.assertEqual(saved['action_format']['code'], 'path_required')
        self.assertEqual(saved['model_calls'], 3)
        self.assertEqual(self.broker.ops, ['repository.inspect'])
        with self.assertRaises(InvalidReport):
            await self.run_agent(['REJECTED_REPLY_SENTINEL'], state=saved)
        self.assertEqual(self.copies[-1]['model_calls'], 4)
        self.assertEqual(len(self.model.calls), 1)
        self.assertNotIn('REJECTED_REPLY_SENTINEL', str(self.copies))
        self.assertEqual(self.broker.ops, ['repository.inspect', 'repository.inspect'])

    async def test_ollama_constrains_recovery_from_invalid_post_read_output(self):
        original = self.broker.call
        source = b"def value():\n    return 1\n"
        proposed = {"action": "patch", "edits": [
            {"path": "a.py", "search": "return 1", "replacement": "return 2"},
        ]}

        async def broker(project, operation, arguments):
            if operation == "repository.explore" and arguments["kind"] == "diff":
                resolved = prepare_repository_edits({"a.py": source}, arguments["edits"], {"a.py"})
                self.assertEqual(resolved["a.py"], b"def value():\n    return 2\n")
                raise asyncio.CancelledError()
            return await original(project, operation, arguments)

        with (patch.object(Decisions, "uses_ollama", True, create=True),
              patch.object(self.broker, "call", broker),
              self.assertRaises(asyncio.CancelledError)):
            await self.run_agent([
                '{"plan":["Inspect source"]}', '{"action":"read","path":"a.py"}',
                'INVALID_MODEL_ACTION', json.dumps(proposed),
            ], user_context=["Keep all existing callers working."])

        first, recovered = self.model.calls[2:]
        self.assertNotIn("response_schema", first)
        self.assertNotIn("native_tools", recovered)
        schema = recovered["response_schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertIn("action", schema["required"])
        self.assertIn("patch", schema["properties"]["action"]["enum"])
        self.assertNotIn("adopt", schema["properties"]["action"]["enum"])
        prompt = json.loads(recovered["prompt"])
        self.assertEqual(prompt["action_format"]["code"], "invalid_json")
        self.assertEqual(prompt["earlier_user_context"], ["Keep all existing callers working."])
        self.assertIn("return 1", recovered["prompt"])
        self.assertNotIn("INVALID_MODEL_ACTION", recovered["prompt"])
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])

    async def test_cutoff_recovery_uses_edit_headroom_but_ordinary_inspection_stays_small(self):
        for reason in ("output_limit", "thinking_exhausted"):
            with (self.subTest(reason=reason), patch.object(Decisions, "uses_ollama", True, create=True),
                  self.assertRaisesRegex(ExecutionError, "Model stopped")):
                await self.run_agent(['{"plan":["Inspect implementation"]}', '{"action":"read","path":"a.py"}',
                                      ProviderUnavailable("private malformed response", reason=reason),
                                      '{"action":"stop"}'])
            first, read, edit, correction = self.model.calls
            self.assertEqual([row["max_output_tokens"] for row in (first, read, edit)], [512, 512, 512])
            self.assertEqual(correction["max_output_tokens"], AgentRegistry.load()["software_engineer"].max_edit_tokens)
            self.assertGreater(correction["max_output_tokens"], edit["max_output_tokens"])
            self.assertEqual(json.loads(correction["prompt"])["action_format"]["code"], reason)
            self.assertNotIn("plan", correction["response_schema"]["properties"])
            self.assertEqual(correction["response_schema"]["properties"]["edits"]["maxItems"], 1)
            self.assertNotIn("private malformed response", str(self.copies))

    async def test_approved_new_path_can_recover_from_cutoff_without_an_existing_source(self):
        self.broker.paths.append("fresh.py")
        cutoff = ProviderUnavailable("truncated", reason="output_limit")
        with self.assertRaisesRegex(ExecutionError, "Model stopped"):
            await self.run_agent(['{"plan":["Add the requested source"]}', cutoff, '{"action":"stop"}'],
                                 scope={"editable_paths": ["a.py", "fresh.py"]})
        self.assertEqual(self.broker.ops, ["repository.inspect"])
        self.assertEqual([call["max_output_tokens"] for call in self.model.calls[-2:]], [512, 2048])
        self.assertFalse(self.copies[-1]["edits"])
        self.assertIsNone(self.copies[-1]["adoption"])

    async def test_continuation_cutoff_retains_source_and_output_space_at_dispatch(self):
        import httpx
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        inspect = self.broker.call
        patch_action = {"action": "patch", "edits": [
            {"path": "a.py", "search": "return 1", "replacement": "return 2"}]}
        diff = {"path": "a.py", "diff": "-    return 1\n+    return 2", "truncated": False}
        source, revision = "c" * 64, "d" * 64

        async def broker(project, operation, args):
            if operation == "repository.explore" and args["kind"] == "diff":
                self.assertEqual(args["editable_paths"], ["a.py"])
                self.assertEqual(args["edits"], patch_action["edits"])
                return dict(source_sha256=source, candidate_revision=revision, changes=[diff])
            if operation == "repository.verify":
                self.assertEqual(args["edits"], patch_action["edits"])
                return dict(ok=True, source_sha256=source, base=BASE, exit_code=0,
                            tests=dict(run=1, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0),
                            adoption=dict(candidate_id="1" * 32, base_revision=BASE, candidate_revision=revision))
            result = await inspect(project, operation, args)
            if operation == "repository.inspect":
                result["guidance"]["text"] = "Optional project guidance. " * 60
            return result

        latest = "Keep the existing public function signature."
        earlier = "יש לשמור על תאימות לגרסה הקודמת. " * 30
        for window in (4096, 8192):
            for history in ([latest], [earlier, latest]):
                with self.subTest(window=window, turns=len(history)), patch.object(self.broker, "call", broker):
                    requests = []

                    def handler(payload):
                        requests.append(payload)
                        replies = ['{"action":"read","path":"a.py"}', '{"action":"patch",',
                                   json.dumps(patch_action), '{"accept":true,"reason":"Signature preserved."}']
                        response = native(payload["model"], replies[len(requests) - 1])
                        if len(requests) == 2:
                            response.update(done_reason="length", eval_count=payload["options"]["num_predict"])
                        return httpx.Response(200, json=response)

                    gateway = make_gateway(handler, pinned_model=LIGHT, env={"MODEL_CONTEXT_TOKENS": str(window)})
                    gateway.resources.context_limit = window
                    runner = RepositoryAgent(self.broker, gateway, AgentRegistry.load())
                    budget = RunBudget(24000)
                    budget.limit_calls(4)
                    result = await runner.run(project="p", goal="Change the result to two.",
                                              scope={"editable_paths": ["a.py"]}, user_context=history,
                                              budget=budget, persist=self.copies.append,
                                              emit=lambda *event: self.events.append(event))
                    self.assertEqual(result["completion"]["status"], "review_required")
                    self.assertEqual((len(requests), budget.calls), (4, 4))
                    _, edit, recovery, review = requests
                    for payload in (edit, recovery):
                        data = json.loads(payload["messages"][-1]["content"])
                        self.assertIn("return 1", data["observation"]["data"]["content"])
                        self.assertEqual(data["earlier_user_context"][-1], latest)
                        self.assertEqual(payload["options"]["num_ctx"], window)
                    correction = json.loads(recovery["messages"][-1]["content"])
                    self.assertEqual(correction["action_format"]["code"], "output_limit")
                    if window == 8192:
                        self.assertEqual(correction["earlier_user_context"], history)
                        self.assertEqual(recovery["format"]["properties"]["edits"]["maxItems"], 1)
                    elif len(history) > 1:
                        self.assertTrue(correction["earlier_user_context_truncated"])
                    self.assertEqual(edit["options"]["num_predict"], 512)
                    self.assertEqual(recovery["options"]["num_predict"], 2048)
                    review_data = json.loads(review["messages"][-1]["content"])
                    self.assertEqual(review_data["earlier_user_context"], history)
                    self.assertEqual(review_data["diff"]["changes"], [diff])
                    self.assertNotIn("action_format", review_data)

    async def test_second_cutoff_stops_within_the_small_context_without_a_patch(self):
        import httpx
        from tests.test_adaptive_gateway import LIGHT, make_gateway, native

        requests = []

        def handler(payload):
            requests.append(payload)
            if len(requests) == 1:
                return httpx.Response(200, json=native(payload["model"], '{"action":"read","path":"a.py"}'))
            frame = native(payload["model"], '{"action":"patch",')
            frame.update(done_reason="length", eval_count=payload["options"]["num_predict"])
            return httpx.Response(200, json=frame)

        gateway = make_gateway(handler, pinned_model=LIGHT, env={"MODEL_CONTEXT_TOKENS": "2048"})
        runner = RepositoryAgent(self.broker, gateway, AgentRegistry.load())
        budget = RunBudget(12000)
        with self.assertRaises(ProviderUnavailable) as failed:
            await runner.run(project="p", goal="Change the result to two.", scope={"editable_paths": ["a.py"]},
                             budget=budget, persist=self.copies.append, emit=lambda *event: self.events.append(event))
        self.assertEqual(failed.exception.reason, "output_limit")
        self.assertEqual((len(requests), budget.calls), (3, 3))
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])
        recovery = requests[-1]
        self.assertEqual(recovery["format"], "json")
        data = json.loads(recovery["messages"][-1]["content"])
        self.assertIn("return 1", data["observation"]["data"]["content"])
        self.assertEqual(data["action_format"]["code"], "output_limit")
        size = sum(len(message["content"].encode()) for message in recovery["messages"])
        self.assertEqual(recovery["options"]["num_predict"], 2048 - 64 - size)
        self.assertFalse(self.copies[-1]["edits"])
        self.assertIsNone(self.copies[-1]["adoption"])

    async def test_native_invalid_output_can_recover_but_model_and_tool_denials_never_retry(self):
        failed = ProviderUnavailable('REJECTED_REPLY_SENTINEL', reason='invalid_output')
        read = '{"action":"read","path":"a.py"}'
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent(['{"plan":["Inspect source"]}', failed, read, asyncio.CancelledError()])
        self.assertEqual(self.broker.ops, ['repository.inspect', 'repository.explore'])
        self.assertEqual(json.loads(self.model.calls[2]['prompt'])['action_format']['code'], 'invalid_json')
        self.assertNotIn('REJECTED_REPLY_SENTINEL', str(self.copies))
        for invalid in ('{"action":"publish"}', '{"action":"read","path":"../outside.py"}',
                        '{"action":"patch","edits":[{"path":"foreign.py","search":"x","replacement":"y"}]}'):
            with self.subTest(invalid=invalid), self.assertRaises(ExecutionError):
                await self.run_agent(['{"plan":["Inspect source"]}', invalid, read])
            self.assertEqual(len(self.model.calls), 2)
            self.assertNotIn('action_format', self.copies[-1])

    async def test_out_of_scope_test_edit_can_be_omitted_before_any_dispatch(self):
        read = '{"action":"read","path":"a.py"}'
        forbidden = '{"action":"patch","edits":[{"path":"tests/test_report.py","search":"", "replacement":"x"}]}'
        plan = '{"plan":["Fix the report without touching checks"]}'
        with self.assertRaisesRegex(ExecutionError, "stopped before"):
            await self.run_agent([plan, forbidden, read, '{"action":"stop"}'])
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])
        correction = json.loads(self.model.calls[2]["prompt"])["action_format"]
        self.assertEqual(correction["code"], "edit_scope")
        self.assertNotIn("test_report.py", str(correction))
        with self.assertRaisesRegex(ExecutionError, "Omit test edits"):
            await self.run_agent([plan, forbidden, forbidden])
        self.assertEqual(self.broker.ops.count("repository.explore"), 1)

    async def test_extra_fields_are_discarded_with_the_whole_proposal_before_one_correction(self):
        plan = '{"plan":["Read source"]}'
        malformed = '{"action":"verify","argv":["PRIVATE_COMMAND"],"plan":["PRIVATE_PLAN"]}'
        read = '{"action":"read","path":"a.py"}'
        with self.assertRaisesRegex(ExecutionError, "stopped before"):
            await self.run_agent([plan, malformed, read, '{"action":"stop"}'])
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])
        prompt = self.model.calls[2]["prompt"]
        self.assertEqual(json.loads(prompt)["action_format"]["code"], "unexpected_fields")
        self.assertNotIn("PRIVATE_", prompt + str(self.events) + str(self.copies))
        with self.assertRaisesRegex(ExecutionError, "Unexpected action fields"):
            await self.run_agent([plan, malformed, '{"action":"read","path":"a.py","approved":true}'])
        with self.assertRaisesRegex(ExecutionError, "outside the repository tool policy"):
            await self.run_agent([plan, '{"action":"adopt"}'])
        self.assertEqual(self.broker.ops.count("repository.explore"), 1)
        self.assertNotIn("repository.verify", self.broker.ops)

    async def test_lost_broker_reply_does_not_retry_an_action_automatically(self):
        original = self.broker.call

        async def lost(project, operation, arguments):
            result = await original(project, operation, arguments)
            if operation == 'repository.explore':
                raise ExecutionError('broker_unavailable', 'The broker response was lost')
            return result

        read = '{"action":"read","path":"a.py"}'
        with patch.object(self.broker, 'call', lost), self.assertRaises(ExecutionError) as failed:
            await self.run_agent(['{"plan":["Read source"]}', read, read])
        self.assertEqual(failed.exception.code, 'broker_unavailable')
        self.assertEqual(len(self.model.calls), 2)
        self.assertEqual(self.broker.ops.count('repository.explore'), 1)
        self.assertNotIn('action_format', self.copies[-1])

    async def test_checkpoint_debits_lost_call_before_model_and_resume_rechecks_base(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        pending = next(s for s in self.copies if s['stage'] == 'plan' and s['model_calls'] and s['inflight_at'])
        self.assertEqual(pending['model_calls'], 1)
        self.broker.base = 'f' * 64
        with self.assertRaisesRegex(ExecutionError, 'fresh run'):
            await self.run_agent([], self.copies[-1])
        self.assertFalse(self.model.calls)
        self.assertEqual(self.copies[-1]['base'], BASE)
        self.broker.base = BASE
        expired = copy.deepcopy(pending)
        expired['inflight_at'] = time.time() - 60
        with self.assertRaises(TimeoutError):
            await self.run_agent([], expired)
        self.assertFalse(self.model.calls)

    async def test_dispatched_broker_calls_have_linked_allowlisted_receipts(self):
        original = self.broker.call
        async def deny(project, op, args):
            if args.get("kind") == "search":
                raise ExecutionError("scope_denied", "PRIVATE_DIAGNOSTIC")
            return await original(project, op, args)
        read = '{"action":"read","path":"a.py"}'
        denied = '{"action":"search","query":"PRIVATE_QUERY"}'
        with patch.object(self.broker, "call", deny), self.assertRaises(ExecutionError):
            await self.run_agent(['{"plan":["PRIVATE_MODEL_PLAN"]}', read, denied])
        dispatched = [v for k, v in self.events if k == "repository.dispatch"]
        receipts = [v for k, v in self.events if k == "repository.receipt"]
        self.assertEqual([r["sequence"] for r in receipts], [1, 2, 3])
        for attempt, receipt in zip(dispatched, receipts, strict=True):
            self.assertEqual({k: receipt[k] for k in attempt}, attempt)
        self.assertEqual([r["outcome"] for r in receipts], ["returned", "returned", "denied"])
        self.assertEqual(receipts[1]["kind"], "read")
        response = await original("p", "repository.explore", {"kind": "read"})
        self.assertEqual(receipts[1]["result_sha256"], key(response))
        self.assertNotEqual(dispatched[1]["arguments_sha256"], dispatched[2]["arguments_sha256"])
        self.assertEqual(receipts[2]["error"], "scope_denied")
        for private in ("PRIVATE_QUERY", "PRIVATE_DIAGNOSTIC", "PRIVATE_MODEL_PLAN", "return 1"):
            self.assertNotIn(private, str(self.events))

    async def test_unused_import_repair_reaches_review_only_after_frozen_checks_on_strict_source(self):
        source = "import statistics\n\ndef weight(item, count): return item + count\n"
        expected = "def weight(item, count): return item * count\n"
        checked = ("import unittest\nfrom cargo import weight\nclass Cargo(unittest.TestCase):\n"
                   "    def test_weight(self): self.assertEqual(weight(*(5, 7)), 35)\n")
        exits = []

        def run(files, argv, **kwargs):
            self.assertEqual(files, {"cargo.py": expected.encode(), "test_cargo.py": checked.encode()})
            self.assertEqual(argv, ("python", "-m", "unittest", "discover"))
            with TemporaryDirectory() as directory:
                for path, content in files.items():
                    (Path(directory) / path).write_bytes(content)
                result = subprocess.run([sys.executable, "-B", *argv[1:]], cwd=directory,
                                        capture_output=True, text=True, timeout=5)
            exits.append(result.returncode)
            return SandboxResult(result.returncode, result.stdout, result.stderr, {}, 1)

        with TemporaryDirectory() as directory:
            broker = Broker(Path(directory), SimpleNamespace(run=run), None)
            files = {"cargo.py": source, "test_cargo.py": checked}
            broker.dispatch("p", "files.import", {"files": files})

            async def call(project, operation, arguments):
                return broker.dispatch(project, operation, arguments)

            self.broker = SimpleNamespace(call=call)
            receipt = broker.dispatch("p", "repository.inspect", {})
            with self.assertRaisesRegex(ExecutionError, "requires repair"):
                broker.dispatch("p", "repository.verify", {"base": receipt["base"], "edits": []})

            def proposal(search, replacement):
                edit = {"path": "cargo.py", "search": search, "replacement": replacement}
                return {"action": "patch", "edits": [edit]}

            actions = [{"action": "read", "path": "cargo.py"}, proposal("item + count", "item * count"),
                       proposal(source, expected)]
            result = await self.run_agent(map(json.dumps, actions), scope={})
            self.assertIn("unused", self.model.calls[1]["system"])
            self.assertIn("Python import", json.loads(self.model.calls[2]["prompt"])["correction"]["repair"])
            self.assertNotIn("test_weight", str(self.model.calls))
            denials = [v for k, v in self.events if k == "repository.receipt" and v["outcome"] == "denied"]
            self.assertEqual([v["policy_category"] for v in denials], ["source_profile"])
            self.assertEqual(exits, [0])
            self.assertEqual(result["verification"]["status"], "passed")
            self.assertTrue(result["repository"]["adoption"])
            for path, original in files.items():
                self.assertEqual(broker.dispatch("p", "files.read", {"path": path})["content"], original)

    async def test_rounding_repair_after_read_scope_and_source_profile_denials(self):
        source = "def cartons(items, size):\n    return items // size\n"
        corrected = source.replace("items // size", "(items + size - 1) // size")
        imported = "import math\n" + source.replace("items // size", "math.ceil(items / size)")
        tests = (
            "import unittest\nfrom cartons import cartons\n\n"
            "class CartonTests(unittest.TestCase):\n"
            "    def test_rounding(self):\n"
            "        self.assertEqual(cartons(11, 4), 3)\n"
            "        self.assertEqual(cartons(12, 4), 3)\n"
            "        self.assertEqual(cartons(0, 4), 0)\n"
        )
        exits = []

        def run(files, argv, **kwargs):
            self.assertEqual(argv, ("python", "-m", "unittest", "discover"))
            self.assertEqual(files["test_cartons.py"], tests.encode())
            self.assertIn(files["cartons.py"], (source.encode(), corrected.encode()))
            with TemporaryDirectory() as directory:
                for path, content in files.items():
                    (Path(directory) / path).write_bytes(content)
                result = subprocess.run([sys.executable, "-B", *argv[1:]], cwd=directory,
                                        capture_output=True, text=True, timeout=5)
            exits.append(result.returncode)
            return SandboxResult(result.returncode, result.stdout, result.stderr, {}, 1)

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        broker = Broker(Path(directory.name), SimpleNamespace(run=run), None)
        files = {"cartons.py": source, "test_cartons.py": tests}
        broker.dispatch("p", "files.import", {"files": files})

        async def call(project, operation, arguments):
            return broker.dispatch(project, operation, arguments)

        def proposal(replacement):
            return {"action": "patch", "edits": [{"path": "cartons.py", "search": source, "replacement": replacement}]}

        self.broker = SimpleNamespace(call=call)
        actions = [{"plan": ["Check and repair carton rounding"]}, {"action": "verify"},
                   {"action": "read", "path": "test_cartons.py"}, {"action": "read", "path": "cartons.py"},
                   proposal(imported), proposal(corrected),
                   {"accept": True, "reason": "Correct rounding and zero behavior preserved"}]
        await self.run_agent(map(json.dumps, actions), scope={}, timeout_seconds=30)
        denied = [v for k, v in self.events if k == "repository.receipt" and v["outcome"] == "denied"]
        self.assertEqual([(v["kind"], v["error"], v["policy_category"]) for v in denied],
                         [("read", "scope_denied", "read_scope"), ("diff", "policy_denied", "source_profile")])
        payloads = [json.loads(call["prompt"]) for call in self.model.calls]
        self.assertIn("visible source inventory", payloads[3]["correction"]["repair"])
        self.assertIn("avoid new imports", payloads[5]["correction"]["repair"])
        self.assertEqual(payloads[-1]["stage"], "review")
        self.assertNotIn("class CartonTests", json.dumps(payloads))
        self.assertEqual(exits, [1, 0])
        self.assertTrue(self.copies[-1]["adoption"])
        read_repair = next(state for state in self.copies if state["stage"] == "act" and state["repairs"] == 1)
        self.assertIsNone(read_repair["inflight_at"])
        for path, original in files.items():
            self.assertEqual(broker.dispatch("p", "files.read", {"path": path})["content"], original)
        with self.assertRaises(ExecutionError) as denied_scope:
            await self.run_agent([], scope={"editable_paths": ["test_cartons.py"]})
        self.assertEqual(denied_scope.exception.code, "scope_denied")
        self.assertFalse(self.model.calls)

    async def test_failed_verification_supplies_the_current_edit_for_an_exact_repair(self):
        cases = (
            ("cartons", "items, size", "items // size", "items // size + 1", "(items + size - 1) // size",
             "self.assertEqual(cartons(12, 4), 3)", "self.assertEqual(cartons(11, 4), 3)"),
            ("balance", "cents, adjustment", "cents", "cents + abs(adjustment)", "cents + adjustment",
             "self.assertEqual(balance(50, -9), 41)", "self.assertEqual(balance(50, 9), 59)"),
        )
        for name, params, original, failed, fixed, check_first, check_second in cases:
            with self.subTest(module=name), TemporaryDirectory() as directory:
                self.events.clear()
                self.copies.clear()
                source = f"{name}.py"
                test_path = f"test_{name}.py"
                signature = f"def {name}({params}):\n"
                test_source = (
                    f"import unittest\nfrom {name} import {name}\n\n"
                    f"class FrozenTests(unittest.TestCase):\n"
                    f"    def test_behavior(self):\n"
                    f"        {check_first}\n"
                    f"        {check_second}\n"
                )
                verified = []

                def run(files, argv, **kwargs):
                    self.assertEqual(argv, ("python", "-m", "unittest", "discover"))
                    self.assertEqual(files[test_path], test_source.encode())
                    self.assertIn(files[source], [(signature + f"    return {value}\n").encode()
                                                  for value in (failed, fixed)])
                    with TemporaryDirectory(dir=directory) as snapshot:
                        for path, body in files.items():
                            (Path(snapshot) / path).write_bytes(body)
                        result = subprocess.run([sys.executable, "-B", *argv[1:]], cwd=snapshot,
                                                capture_output=True, text=True, timeout=5)
                    verified.append(result.returncode)
                    return SandboxResult(result.returncode, result.stdout, result.stderr, {}, 1)

                broker = Broker(Path(directory) / "broker", SimpleNamespace(run=run), None)
                original_source = signature + f"    return {original}\n"
                broker.dispatch("p", "files.import", {"files": {source: original_source, test_path: test_source}})

                async def call(project, operation, arguments):
                    return broker.dispatch(project, operation, arguments)

                def edit(search, replacement):
                    return {"action": "patch", "edits": [
                        {"path": source, "search": search, "replacement": replacement},
                    ]}

                def repair(payload):
                    receipt = payload["verification"]
                    self.assertFalse(receipt["ok"])
                    self.assertEqual(receipt["failure_tests"], ["test_behavior"])
                    changes = payload.get("diff", {}).get("changes", [])
                    added = [line[1:] for change in changes if change["path"] == source
                             for line in change["diff"].splitlines() if line.startswith("+    return ")]
                    if not added:
                        return {"action": "verify"}
                    self.assertEqual(added, [f"    return {failed}"])
                    self.assertNotIn(check_first, json.dumps(payload))
                    if name == "cartons" and "avoid new imports" not in payload["correction"]["repair"]:
                        return edit(signature, "import math\n" + signature)
                    return edit(added[0], f"    return {fixed}")

                self.broker = SimpleNamespace(call=call)
                plan = {"plan": [f"Verify {name} behavior and repair the source"]}
                actions = [plan, {"action": "read", "path": source},
                           edit(f"return {original}", f"return {failed}")]
                replies = [json.dumps(action) for action in actions]
                replies.extend([repair] * 4)
                result = await self.run_agent(replies, scope={"editable_paths": [source]}, timeout_seconds=30)
                self.assertEqual(verified, [1, 0])
                self.assertEqual(result["verification"]["status"], "passed")
                self.assertTrue(result["repository"]["adoption"])
                self.assertEqual(broker.dispatch("p", "files.read", {"path": source})["content"], original_source)
                self.assertEqual(broker.dispatch("p", "files.read", {"path": test_path})["content"], test_source)
                denials = [v for k, v in self.events if k == "repository.receipt" and v["outcome"] == "denied"]
                self.assertEqual([v["policy_category"] for v in denials],
                                 ["source_profile"] if name == "cartons" else [])

    def test_verify_receipt_retains_fixed_check_and_no_approval_identifier(self):
        counts = dict(run=8, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
        command = ["python", "-m", "unittest", "discover", "-s", "tests"]
        raw = {"argv": command, "tests": counts, "ok": True, "duration_ms": 13, "exit_code": 0,
               "base": BASE, "source_sha256": ORIGINAL, "candidate_revision": "c" * 64, "diagnostic": "passed",
               "adoption": {"candidate_id": "PRIVATE_PROOF"}, "stdout": "PRIVATE_TEST_LOG"}
        safe = broker_summary("verify", raw)
        for k in ("argv", "tests", "duration_ms", "exit_code", "base", "source_sha256", "candidate_revision", "diagnostic"):
            self.assertEqual(safe[k], raw[k])
        self.assertEqual(safe["check_status"], "passed")
        self.assertNotIn("PRIVATE", str(safe))
        self.assertNotIn("argv", broker_summary("verify", dict(raw, argv=["PRIVATE_COMMAND"])))

    async def test_operation_budget_survives_resume(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        saved = copy.deepcopy(self.copies[-1])
        saved['model_calls'] = saved['limits']['model_calls']
        with self.assertRaises(BudgetExceeded):
            await self.run_agent([], saved)
        self.assertFalse(self.model.calls)

    def test_paths_and_operations_are_application_owned(self):
        for request in ({'action': 'verify', 'argv': ['anything']}, {'action': 'adopt'},
                        {'action': 'patch', 'edits': [{'path': 'test_a.py', 'search': 'x', 'replacement': 'y'}]}):
            with self.subTest(request=request), self.assertRaises(ExecutionError):
                parse_action(request, ['a.py'])
        with self.assertRaises(InvalidReport):
            parse_action({'action': 'read', 'path': 'a.py', 'offset': -1}, ['a.py'])

    def test_budget_and_scope_select_direct_specialist_and_reviewed_roles(self):
        self.assertEqual(select_strategy(1, RunBudget(16000)), 'direct')
        self.assertEqual(select_strategy(2, RunBudget(2000)), 'direct')
        self.assertEqual(select_strategy(2, RunBudget(5000)), 'specialist')
        self.assertEqual(select_strategy(2, RunBudget(16000)), 'reviewed')

    def test_scope_and_resources_adjust_every_ceiling(self):
        small = scope_limits(1, RunBudget(56000, timeout_seconds=600))
        wide = scope_limits(4, RunBudget(56000, timeout_seconds=600))
        for name in ("model_calls", "actions", "repairs", "seconds", "tokens", "context_bytes"):
            self.assertLess(small[name], wide[name], name)
        constrained = scope_limits(4, RunBudget(2000, timeout_seconds=5))
        self.assertLess(constrained["model_calls"], small["model_calls"])
        self.assertEqual(constrained["tokens"], 2000)

    async def test_late_inventory_path_still_requires_a_read(self):
        original = self.broker.call
        async def large(project, op, args):
            result = await original(project, op, args)
            if op == "repository.inspect":
                result["files"] = [{"path": f"ComponentWithLongUnrelatedName{i}.py"} for i in range(130)] + result["files"]
            return result
        proposal = '{"action":"patch","edits":[{"path":"a.py","search":"return 1","replacement":"return 2"}]}'
        with patch.object(self.broker, "call", large), self.assertRaises(asyncio.CancelledError):
            await self.run_agent(['{"plan":["Update a.py"]}', proposal, asyncio.CancelledError()])
        self.assertNotIn("a.py", self.copies[-1]["inventory"])
        self.assertNotIn("repository.explore", self.broker.ops)
        self.assertIn("Read each existing target", self.copies[-1]["observation"]["repair"])

    async def test_truncated_diff_cannot_be_approved_by_model(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        state = copy.deepcopy(self.copies[-1])
        state.update(stage="review", strategy="reviewed", diff={"truncated": True, "changes": []})
        with self.assertRaisesRegex(ExecutionError, "full candidate diff"):
            await self.run_agent([], state)
        self.assertFalse(self.model.calls)
        self.assertIn("complete diff", self.copies[-1]["remaining_tasks"][0])

    async def test_profile_feedback_repairs_a_denied_edit_against_the_original_candidate(self):
        original = self.broker.call
        snapshot = {"a.py": b"def value():\n    return 1\n"}
        scope = {"a.py"}
        attempts = []

        async def broker(project, operation, arguments):
            if operation == "repository.explore" and arguments.get("kind") == "diff":
                self.assertEqual(arguments["editable_paths"], ["a.py"])
                attempts.append(arguments["edits"])
                prepared = prepare_repository_edits(snapshot, arguments["edits"], scope)
                self.assertEqual(prepared["a.py"], b"def value():\n    return 2\n")
                raise asyncio.CancelledError()
            return await original(project, operation, arguments)

        def proposal(value):
            return json.dumps({"action": "patch", "edits": [
                {"path": "a.py", "search": "return 1", "replacement": value},
            ]})

        rejected = "return private_call_name()"
        with patch.object(self.broker, "call", broker), self.assertRaises(asyncio.CancelledError):
            await self.run_agent(['{"plan":["Update the value"]}', '{"action":"read","path":"a.py","limit":20}',
                                  proposal(rejected), '{"action":"read","path":"a.py","offset":4}',
                                  proposal("return 2")])
        repair = self.model.calls[-1]
        repair_context = json.loads(repair["prompt"])
        self.assertIn("outside the approved builtins", repair_context["correction"]["repair"])
        self.assertEqual(repair_context["observation"]["data"]["offset"], 4)
        self.assertIn("return 1", repair_context["observation"]["data"]["content"])
        self.assertIn("permitted builtins", repair["system"])
        self.assertNotIn("private_call_name", str(repair) + str(self.events))
        self.assertEqual([[edit["replacement"] for edit in batch] for batch in attempts], [[rejected], ["return 2"]])
        self.assertEqual(self.copies[-1]["candidate"], ORIGINAL)
        self.assertNotIn("repository.verify", self.broker.ops)

    async def test_policy_denied_candidate_can_be_replaced_without_widening_scope(self):
        inspect = self.broker.call
        verified_edits = []
        replacement = "return 4"
        source, revision = "e" * 64, "f" * 64
        counts = dict(run=1, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
        proof = dict(candidate_id="2" * 32, base_revision=BASE, candidate_revision=revision)

        async def broker(project, operation, arguments):
            if operation == "repository.explore" and arguments.get("kind") == "diff":
                edits = arguments["edits"]
                fixed = edits[0]["replacement"] == replacement
                return {"candidate_revision": revision if fixed else "d" * 64,
                        "source_sha256": source if fixed else "c" * 64,
                        "changes": [dict(path="a.py", diff="+return", truncated=False)]}
            if operation == "repository.verify":
                self.assertEqual(arguments["editable_paths"], ["a.py"])
                verified_edits.append(arguments["edits"])
                if len(verified_edits) == 1:
                    raise ExecutionError("policy_denied", "PRIVATE_POLICY_DETAIL", category="source_profile")
                return dict(ok=True, source_sha256=source, candidate_revision=revision, base=BASE,
                            exit_code=0, tests=counts, adoption=proof)
            return await inspect(project, operation, arguments)

        read = '{"action":"read","path":"a.py"}'
        def proposal(value):
            return json.dumps({"action": "patch", "edits": [
                {"path": "a.py", "search": "return 1", "replacement": value}
            ]})

        with patch.object(self.broker, "call", broker):
            result = await self.run_agent(['{"plan":["Correct result"]}', read, proposal("return 0"),
                                           read, proposal(replacement)])
        self.assertEqual(result["repository"]["adoption"], proof)
        self.assertEqual([[e["replacement"] for e in edits] for edits in verified_edits], [["return 0"], [replacement]])
        self.assertTrue(any(d.get("policy_category") == "source_profile" for _, d in self.events))
        self.assertNotIn("PRIVATE_POLICY_DETAIL", str(self.events) + str(self.model.calls))

    def test_rounding_comparisons_are_bounded_abstract_inputs_not_executed_source(self):
        from orchestration.repository_review import rounding_contrast

        def evidence(expr, path="calc.py", *, truncated=False):
            return rounding_contrast([dict(path=path, diff="-    return 0\n+    return " + expr, truncated=truncated)])

        row = evidence("items // 4 * 9")
        x = row["integer_inputs"]["items"]
        self.assertEqual((row["as_written"], row["if_floor_only_at_end"]), (x // 4 * 9, x * 9 // 4))
        self.assertNotEqual(row["as_written"], row["if_floor_only_at_end"])
        for expr in ("items * 9 // 4", "items + items // 3", "items // 0", "items // 2 * func()",
                     "items // 2 ** items", "items // 2 * True", "items // 2 * 12345678901234",
                     "items // 2 * a * b * c * d", "items // 3 * 4" + " + 1" * 32, "items // 2)"):
            self.assertIsNone(evidence(expr), expr)
        self.assertIsNone(evidence("items // 2 * 7", path="a.js"))
        self.assertIsNone(evidence("items // 2 * 7", truncated=True))

    async def test_malformed_continuation_review_retries_once_with_frozen_evidence(self):
        source, revision = "c" * 64, "d" * 64
        counts = dict(run=2, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
        proof = dict(candidate_id="1" * 32, base_revision=BASE, candidate_revision=revision)
        change = dict(path="a.py", diff="-return 1\n+return 3", truncated=False)
        inspect = self.broker.call

        async def broker(project, operation, arguments):
            if operation == "repository.explore" and arguments.get("kind") == "diff":
                return {"source_sha256": source, "candidate_revision": revision, "changes": [change]}
            if operation == "repository.verify":
                return dict(ok=True, source_sha256=source, candidate_revision=revision, base=BASE,
                            exit_code=0, tests=counts, adoption=proof)
            return await inspect(project, operation, arguments)

        context = ["The existing output label must stay in the previous language."]
        actions = ['{"plan":["Update the calculation"]}', '{"action":"read","path":"a.py"}',
                   '{"action":"patch","edits":[{"path":"a.py","search":"return 1","replacement":"return 3"}]}']
        malformed = '{"accept":"yes","reason":"PRIVATE_REVIEW"}'
        with patch.object(self.broker, "call", broker), patch.object(Decisions, "uses_ollama", True, create=True):
            result = await self.run_agent([*actions, malformed, '{"accept":true,"reason":"Existing label kept"}'],
                                          user_context=context)
            self.assertEqual(result["completion"]["status"], "review_required")
            review = json.loads(self.model.calls[-1]["prompt"])
            self.assertEqual(review["earlier_user_context"], context)
            self.assertEqual(review["diff"]["changes"], [change])
            schema = self.model.calls[-1]["response_schema"]
            self.assertEqual(schema["required"], ["accept", "reason"])
            self.assertEqual(schema["properties"]["accept"], {"type": "boolean"})
            self.assertIn("360 characters", self.model.calls[-1]["system"])
            self.assertNotIn("response_schema", self.model.calls[2])
            self.assertNotIn("PRIVATE_REVIEW", str(self.model.calls[-1]["system"]))
            overlong = json.dumps({"accept": True, "reason": "a" * 361})
            with self.assertRaisesRegex(InvalidReport, "Invalid repository review"):
                await self.run_agent([*actions, overlong, overlong], user_context=context)
            with self.assertRaisesRegex(InvalidReport, "Invalid repository review"):
                await self.run_agent([*actions, malformed, malformed], user_context=context)
            rejection = '{"accept":false,"reason":"Correct the candidate body."}'
            with self.assertRaises(asyncio.CancelledError):
                await self.run_agent([*actions, rejection, asyncio.CancelledError()], user_context=context)
            correction = json.loads(self.model.calls[-1]["prompt"])
            self.assertTrue(correction["verification"]["ok"])
            self.assertEqual(correction["diff"]["changes"], [change])
            self.assertEqual(correction["correction"]["repair"], "Correct the candidate body.")
            choices = self.model.calls[-1]["response_schema"]["properties"]["action"]["enum"]
            self.assertNotIn("verify", choices)
            self.assertTrue({"read", "patch", "stop"} <= set(choices))

            async def reject_noop(project, operation, arguments):
                if operation == "repository.explore" and len(arguments.get("edits", ())) == 2:
                    raise ExecutionError("invalid_edit", "No change")
                return await broker(project, operation, arguments)

            noop = '{"action":"patch","edits":[{"path":"a.py","search":"return 3","replacement":"return 3"}]}'
            with patch.object(self.broker, "call", reject_noop), self.assertRaises(asyncio.CancelledError):
                await self.run_agent([*actions, rejection, noop, asyncio.CancelledError()],
                                     timeout_seconds=30, user_context=context)
            feedback = json.loads(self.model.calls[-1]["prompt"])["correction"]
            self.assertEqual(feedback["review"], "Correct the candidate body.")
            self.assertIn("replacement", feedback["repair"])

            expression = "items // 4 * 9"
            with patch.dict(change, diff="-return 1\n+return " + expression):
                conflicting = '{"rounding":"final_result","accept":true,"reason":"Accept anyway"}'
                intentional = '{"rounding":"intermediate","accept":true,"reason":"Pay for complete groups."}'
                result = await self.run_agent([*actions, conflicting, intentional], user_context=context)
                self.assertEqual(result["completion"]["status"], "review_required")
                self.assertFalse(result["verification"].get("examples"))
                for call in self.model.calls[-2:]:
                    data = json.loads(call["prompt"])
                    self.assertEqual(data["diff"]["changes"], [change])
                    self.assertEqual(data["earlier_user_context"], context)
                    self.assertEqual(data["arithmetic_contrast"]["expression"], expression)
                    self.assertEqual(call["response_schema"]["required"][0], "rounding")
                    self.assertNotIn(expression, call["system"])

        self.assertNotIn("repository.adopt", self.broker.ops)

    async def test_review_keeps_user_context_when_cached_admission_is_unavailable(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        state = copy.deepcopy(self.copies[-1])
        diff = {"truncated": False, "changes": [{"path": "a.py", "diff": "+ return 2", "truncated": False}]}
        state.update(stage="review", strategy="reviewed", diff=diff)
        context = ["Keep optional calls compatible with older versions."]
        with patch.object(Decisions, "request_output_limit", lambda *_args, **_kwargs: 0, create=True):
            with self.assertRaises(asyncio.CancelledError):
                await self.run_agent([asyncio.CancelledError()], state, user_context=context)
        review = json.loads(self.model.calls[-1]["prompt"])
        self.assertEqual(review["diff"], diff)
        self.assertEqual(review["earlier_user_context"], context)
        self.assertNotIn("earlier_user_context_truncated", review)

    def test_claim_requires_nonempty_passing_checks_and_exact_ticket(self):
        source, revision = 'c' * 64, 'd' * 64
        counts = dict(run=1, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
        proof = dict(candidate_id='1' * 32, base_revision=BASE, candidate_revision=revision)
        state = dict(base=BASE, base_source=ORIGINAL, candidate=source, candidate_revision=revision, edits=[{}])
        good = dict(ok=True, source_sha256=source, base=BASE, exit_code=0, tests=counts, adoption=proof)
        self.assertEqual(check_receipt(good, state)[1], proof)
        for change in (dict(tests=dict(counts, run=0)), dict(tests=dict(counts, skipped=1)),
                       dict(adoption=dict(proof, candidate_revision=source)), dict(exit_code=1), dict(adoption=None)):
            with self.subTest(change=change), self.assertRaises(InvalidReport):
                check_receipt(dict(good, **change), state)

        from execution.request_examples import commitment, requested_examples
        cases = requested_examples("Round each charge down.\nassert charge(7) == 3\ncharge(0) == 0")
        evidence = dict(base_revision=BASE, candidate_revision=revision, total=2, passed=2, failed=[],
                        parent_passed=1, commitment=commitment(cases))
        checked = dict(good, candidate_revision=revision, examples=evidence)
        self.assertEqual(check_receipt(checked, state, cases)[0]["examples"], evidence)
        for bad in (None, dict(evidence, candidate_revision=source), dict(evidence, commitment=BASE),
                    dict(evidence, total=True), dict(evidence, parent_passed=3), dict(evidence, passed=1),
                    dict(evidence, failed=[1]), dict(evidence, passed=None, failed=None)):
            with self.subTest(bad=bad), self.assertRaises(InvalidReport):
                check_receipt(dict(checked, examples=bad), state, cases)
        with self.assertRaises(InvalidReport):
            check_receipt(good, state, cases)
        for unsafe in ("charge(other()) == 0", "charge(1) == 0 == 1", "charge(a=2) == 0",
                       "charge(0) == 0\ncharge(0) == 2", "charge(1e400) == 0", "charge(2) == 1; charge(3)",
                       'charge(1) == {"fee": 0, "fee": 2}', "charge(1) == 8  # old behavior"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ExecutionError):
                requested_examples(unsafe)
        self.assertEqual(requested_examples('assert label("#87") == {"id": 87}'),
                         [{"symbol": "label", "args": ["#87"], "expected": {"id": 87}}])

    async def test_green_suite_with_a_failed_request_example_is_repaired_on_the_same_candidate(self):
        runs = []

        def run(files, argv, **kwargs):
            if argv[1] == "-m":
                return SandboxResult(0, "", "-" * 70 + "\nRan 1 test in 0.01s\n\nOK\n", {}, 1)
            self.assertEqual(argv, ("python", "relay_probe.py"))
            runs.append(files["meter.py"])
            return SandboxResult(0, "[0, 2]" if b"// 3" in files["meter.py"] else "[0, 7]", "", {}, 1)

        original = "def units(n):\n    return n\n"
        with TemporaryDirectory() as path:
            broker = Broker(Path(path), SimpleNamespace(run=run), None)
            broker.dispatch("p", "files.import", {"files": {"meter.py": original, "test_meter.py":
                "import unittest\nfrom meter import units\nclass Meter(unittest.TestCase):\n"
                "    def test_empty(self):\n        self.assertEqual(units(0), 0)\n"}})

            async def call(project, op, args):
                return broker.dispatch(project, op, args)

            actions = [{"plan": ["Read and adjust units"]}, {"action": "read", "path": "meter.py"},
                       {"action": "patch", "edits": [{"path": "meter.py", "search": "return n",
                                                      "replacement": "return n + 0"}]},
                       {"action": "patch", "edits": [{"path": "meter.py", "search": "return n + 0",
                                                      "replacement": "return n // 3"}]}]
            model = Decisions(map(json.dumps, actions))
            agent = RepositoryAgent(SimpleNamespace(call=call), model, AgentRegistry.load())
            result = await agent.run(project="p", goal="Update units to count full triples.\nunits(0) == 0\nunits(7) == 2",
                                     scope={}, budget=RunBudget(16000, timeout_seconds=30), emit=lambda *a: None,
                                     persist=self.copies.append)
            self.assertEqual(len(runs), 4)
            self.assertIn("examples [2] failed", model.calls[-1]["prompt"])
            self.assertTrue(any(not s["adoption"] and s["verification"] and not s["verification"]["ok"]
                                for s in self.copies))
            proof = result["verification"]["examples"]
            self.assertEqual((proof["parent_passed"], proof["passed"]), (1, 2))
            self.assertEqual(proof["candidate_revision"], result["repository"]["adoption"]["candidate_revision"])
            self.assertEqual(result["completion"]["status"], "review_required")
            self.assertEqual(broker.dispatch("p", "files.read", {"path": "meter.py"})["content"], original)

    def require_dependencies(self):
        arguments = {"revision": "d" * 64, "lock_id": "e" * 64}
        request = {"operation": "environment.acquire", "arguments": arguments}
        self.broker.development = {
            "profile": "bottle-web", "status": "supported", "diagnostics": [], "approved": False,
            "packages": [{"name": "bottle", "version": "0.13.4", "url": "PRIVATE_REGISTRY_DATA"}],
            **arguments, "authorization_request": request, "approval": "PRIVATE_APPROVAL_DATA",
        }
        return request

    async def test_model_can_request_approval_without_acquiring_and_resume_rechecks_lock(self):
        request = self.require_dependencies()
        with self.assertRaises(ExecutionError) as stopped:
            await self.run_agent(['{"plan":["Inspect dependencies"]}', '{"action":"request_dependencies"}'])
        self.assertEqual(stopped.exception.code, "dependency_approval_required")
        self.assertEqual(self.broker.ops, ["repository.inspect"])
        saved = self.copies[-1]
        self.assertEqual(saved["stage"], "awaiting_dependencies")
        self.assertEqual(saved["dependency_request"], {"project": "p", **request})
        self.assertIn("administrator", saved["remaining_tasks"][0])
        prompt = self.model.calls[-1]["prompt"]
        self.assertEqual(json.loads(prompt)["development"]["authorization_request"], request)
        self.assertNotIn("PRIVATE", prompt)
        self.assertNotIn("PRIVATE", str(saved))
        recorded = [row for name, row in self.events if name == "repository.dependency_request"]
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["origin"], "model")
        with self.assertRaises(ExecutionError) as unmet:
            await self.run_agent([], state=saved)
        self.assertEqual(unmet.exception.code, "dependency_approval_required")
        self.assertFalse(self.model.calls)
        self.assertEqual(sum(k == "repository.dependency_request" for k, _ in self.events), 1)
        self.broker.development.update(approved=True, authorization_request=None)
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()], state=saved)
        self.assertEqual(self.copies[-1]["stage"], "act")
        self.assertEqual(self.copies[-1]["model_calls"], saved["model_calls"] + 1)
        self.broker.development.update(lock_id="0" * 64)
        with self.assertRaisesRegex(ExecutionError, "lock changed"):
            await self.run_agent([], state=saved)
        self.assertFalse(self.model.calls)

    async def test_no_editable_source_can_record_operator_request_without_model_or_fetch(self):
        request = self.require_dependencies()
        self.broker.paths = []
        with self.assertRaises(ExecutionError) as stopped:
            await self.run_agent([], scope={})
        self.assertEqual(stopped.exception.code, "dependency_approval_required")
        self.assertFalse(self.model.calls)
        self.assertEqual(self.broker.ops, ["repository.inspect"])
        self.assertEqual(self.copies[-1]["dependency_request"]["arguments"], request["arguments"])
        self.broker.development.update(approved=True, authorization_request=None)
        with self.assertRaises(ExecutionError) as denied:
            await self.run_agent([], state=self.copies[-1], scope={})
        self.assertEqual(denied.exception.code, "scope_denied")
        self.assertIn("Development environment", self.copies[-1]["remaining_tasks"][0])

    async def test_requested_verify_waits_for_exact_dependency_approval(self):
        self.require_dependencies()
        with self.assertRaises(ExecutionError) as stopped:
            await self.run_agent(['{"plan":["Check project"]}', '{"action":"verify"}'])
        self.assertEqual(stopped.exception.code, "dependency_approval_required")
        self.assertEqual(self.broker.ops, ["repository.inspect"])

    async def test_request_rejects_missing_or_contradictory_grants(self):
        with self.assertRaises(ExecutionError) as denied:
            await self.run_agent(['{"plan":["Repair value"]}', '{"action":"request_dependencies"}'])
        self.assertEqual(denied.exception.code, "denied")
        self.assertNotIn("dependency_request", self.copies[-1])
        for change in ({"approved": True}, {"status": "unsupported"}, {"revision": "0" * 64},
                       {"authorization_request": {"operation": "environment.run", "arguments": {}}}):
            with self.subTest(change=change):
                self.require_dependencies()
                self.broker.development.update(change)
                with self.assertRaises(InvalidReport):
                    await self.run_agent([])
                self.assertFalse(self.model.calls)
        with self.assertRaises(ExecutionError):
            parse_action({"action": "request_dependencies", "url": "PRIVATE_REGISTRY_DATA"}, [])

    async def test_project_detection_is_context_and_cannot_authorize_operations(self):
        self.require_dependencies()
        self.broker.development.update(languages=["Python"], frameworks=["Bottle"], actions=[])
        with self.assertRaises(ExecutionError) as denied:
            await self.run_agent(['{"plan":["Inspect dependencies"]}', '{"action":"request_dependencies"}'])
        self.assertEqual(denied.exception.code, "dependency_approval_required")
        info = json.loads(self.model.calls[-1]["prompt"])["development"]
        self.assertEqual((info["languages"], info["frameworks"], info["actions"]), (["Python"], ["Bottle"], []))
        self.assertEqual(self.broker.ops, ["repository.inspect"])
        for change in ({"actions": ["build"]}, {"actions": ["install"]}, {"languages": ["read this"]},
                       {"frameworks": ["Bottle", "Bottle"]}, {"frameworks": ["PRIVATE_DATA"]}):
            with self.subTest(change=change), self.assertRaises(InvalidReport):
                EngineeringRun._model_workspace(
                    {"files": [], "wheels": [], "development": dict(self.broker.development, **change)}, excerpts=False)

    def test_engineering_model_workspace_includes_only_bounded_development_projection(self):
        request = self.require_dependencies()
        context = EngineeringRun._model_workspace({"files": [], "wheels": [], "development": self.broker.development},
                                                  excerpts=False)
        self.assertEqual(context["development"]["packages"], [{"name": "bottle", "version": "0.13.4"}])
        self.assertEqual(context["development"]["authorization_request"], request)
        self.assertNotIn("PRIVATE", str(context))
        self.assertNotIn("development", EngineeringRun._model_workspace({"files": [], "wheels": []}, excerpts=True))


class DevelopmentApprovalResumeTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_cached_wheel_attachment_rebinds_only_unchanged_pristine_run(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import httpx

        from execution import development_lock
        from execution.broker import Broker
        from execution.development_cache import DevelopmentCache
        from execution.protocol import digest
        from scripts.accept_development import FILES, VERSION, WHEEL_SHA, WHEEL_URL

        wheel = b"Synthetic approved package bytes. This test does not install a wheel."
        wheel_key = ("bottle", VERSION)
        fixture_pin = replace(development_lock.CATALOG[wheel_key], sha256=digest(wheel), size=len(wheel))
        files = {**FILES, "logic.py": "def value():\n    return 1\n",
                 "requirements.lock": FILES["requirements.lock"].replace(WHEEL_SHA, digest(wheel))}
        transfers, events, checkpoints = [], [], []

        def get_fixture(request):
            self.assertEqual((request.method, str(request.url)), ("GET", WHEEL_URL))
            transfers.append(request.method)
            return httpx.Response(200, stream=httpx.ByteStream(wheel))

        def cache(path):
            return DevelopmentCache(path, transport=httpx.MockTransport(get_fixture))

        with TemporaryDirectory() as directory, patch.object(development_lock, "CATALOG", {wheel_key: fixture_pin}):
            broker = Broker(Path(directory).resolve(), SimpleNamespace(image="sha256:" + "2" * 64), None, development_cache=cache)
            broker.dispatch("p", "files.import", {"files": files})

            async def call(project, operation, arguments):
                self.assertIn(operation, ("repository.inspect", "repository.explore"))
                return broker.dispatch(project, operation, arguments)

            async def run(replies, saved=None):
                runner = RepositoryAgent(SimpleNamespace(call=call), Decisions(replies), AgentRegistry.load())
                return await runner.run(project="p", goal="Read the project value", scope={"editable_paths": ["logic.py"]},
                                        budget=RunBudget(16000, timeout_seconds=10), persist=checkpoints.append,
                                        emit=lambda *event: events.append(event), state=saved)

            with self.assertRaises(ExecutionError) as waiting_error:
                await run(['{"plan":["Inspect the project"]}', '{"action":"request_dependencies"}'])
            self.assertEqual(waiting_error.exception.code, "dependency_approval_required")
            waiting = checkpoints[-1]
            self.assertEqual(transfers, [])
            # Only this separate operator action touches the registry transport.
            broker.dispatch("p", "environment.acquire", waiting["dependency_request"]["arguments"])
            self.assertEqual(transfers, ["GET"])
            inventory = broker.dispatch("p", "repository.inspect", {"editable_paths": ["logic.py"]})
            self.assertNotEqual(inventory["base"], waiting["base"])
            self.assertEqual(inventory["source_sha256"], waiting["base_source"])
            self.assertEqual(inventory["development"]["revision"], waiting["development"]["revision"])
            self.assertEqual(inventory["development"]["lock_id"], waiting["development"]["lock_id"])
            with self.assertRaises(asyncio.CancelledError):
                await run(['{"action":"read","path":"logic.py"}', asyncio.CancelledError()], waiting)
            self.assertEqual(checkpoints[-1]["base"], inventory["base"])
            self.assertEqual(checkpoints[-1]["candidate_revision"], inventory["base"])
            self.assertIn("return 1", checkpoints[-1]["read_context"][0]["content"])
            self.assertEqual(checkpoints[-1]["model_calls"], waiting["model_calls"] + 2)
            self.assertEqual(checkpoints[-1]["actions"], waiting["actions"] + 2)
            self.assertEqual(checkpoints[-1]["limits"], waiting["limits"])
            self.assertTrue(any(data["action"] == "approved_dependencies"
                                for name, data in events if name == "repository.observation"))
            dirty_candidate = dict(waiting, candidates=["c" * 64])
            with self.assertRaisesRegex(ExecutionError, "fresh run"):
                await run([], dirty_candidate)
            broker.dispatch("p", "files.write", {"path": "logic.py", "content": "def value():\n    return 7\n",
                                                 "expected_sha256": digest(files["logic.py"].encode())})
            with self.assertRaisesRegex(ExecutionError, "fresh run"):
                await run([], waiting)
            self.assertEqual(checkpoints[-1]["base"], waiting["base"])
            self.assertEqual(transfers, ["GET"])
