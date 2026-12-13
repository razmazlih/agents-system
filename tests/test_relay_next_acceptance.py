"""Check the Auto cohort's independent scoring and verification boundaries."""

import ast
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from collections import Counter
from hashlib import sha256
import io
import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from scripts import accept_relay_next as gate
from scripts import relay_next_runtime as runtime
from scripts.acceptance_profile import AcceptanceProfile
from scripts.fixtures.relay_next import CASES


def case(id):
    return next(case for case in CASES if case.id == id)


class RelayNextAcceptanceTests(unittest.TestCase):
    def test_hardware_blocker_stays_distinct_from_scored_model_failure(self):
        self.assertEqual(gate.resource_blocker([{"terminal_code": "local_resources"}]), "local_resources")
        self.assertIsNone(gate.resource_blocker([{"terminal_code": "verification_failed"}]))

    def test_capability_report_can_follow_real_routing_without_answer_inference(self):
        run = {"result": {"simulated": False}, "usage": {"calls": 1, "cost_usd": 0}}
        detail = {"model": "fixture", "provider": "local", "transport": "local", "simulated": False}
        events = [{"kind": "intent.classified", "detail": detail}]
        self.assertEqual(gate.local.provenance(run, events, "fixture"), {"confirmed_model_events": 1})
        detail["transport"] = "injected"
        with self.assertRaisesRegex(RuntimeError, "local_model_provenance"):
            gate.local.provenance(run, events, "fixture")

    def test_cohort_has_unique_tasks_and_valid_discriminating_browser_inputs(self):
        self.assertEqual(len({case.id for case in CASES}), 20)
        self.assertEqual(Counter(case.group for case in CASES), dict.fromkeys(gate.GROUPS, 5))
        for fixture in CASES:
            if fixture.grade == "browser":
                with self.subTest(fixture=fixture.id):
                    exam = gate.browser_exam(fixture.check, 241029)
                    self.assertEqual(exam.viewports, [390, 1280])
                    self.assertTrue(any(action.type == "click" for action in exam.actions))
                    self.assertTrue(any(action.type == "expect_text_exact" for action in exam.actions))

    def test_protected_fixture_tests_reproduce_original_repairs_and_pass_existing_projects(self):
        for fixture in CASES:
            if not fixture.source:
                continue
            with self.subTest(fixture=fixture.id):
                service, checks = ModuleType("service"), ModuleType("test_service")
                # These are evaluator-authored static fixtures. Candidate code uses OCI.
                exec(fixture.source["service.py"], service.__dict__)
                with patch.dict("sys.modules", {"service": service}):
                    exec(fixture.source["test_service.py"], checks.__dict__)
                    suite = unittest.defaultTestLoader.loadTestsFromModule(checks)
                    observed = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
                self.assertEqual(observed.testsRun, 1)
                self.assertFalse(observed.errors)
                self.assertEqual(len(observed.failures), int(fixture.group == "repair"))

    def test_repository_grader_keeps_expected_outputs_outside_execution_and_preserves_json_types(self):
        fixture = case("rate-boundary")

        class Sandbox:
            def __init__(self, answer):
                self.answer = answer

            def run(self, files, argv, *, timeout):
                program = ast.parse(files[argv[1]])
                observations = next(node.iter for node in program.body if isinstance(node, ast.For))
                inputs = ast.literal_eval(observations)
                if inputs != [args for args, _ in fixture.check[1]]:
                    raise AssertionError("Protected sample outputs reached the candidate process")
                return SimpleNamespace(exit_code=0, stdout=json.dumps(self.answer))

        expected = [{"value": value} for _, value in fixture.check[1]]
        self.assertEqual(gate.python_grade(Sandbox(expected), fixture, {"service.py": b""}), 4)
        coerced = [{"value": int(row["value"])} for row in expected]
        with self.assertRaisesRegex(gate.CriterionFailed, "independent_project_output_incorrect"):
            gate.python_grade(Sandbox(coerced), fixture, {"service.py": b""})

    def test_browser_grader_rejects_skipped_actions_and_missing_viewports(self):
        exam = gate.browser_exam("split", 241029)
        checks = [{"type": kind, "passed": True}
                  for kind in ("http_status", *(a.type for a in exam.actions), "responsive")]
        views = [{"width": width, "document_width": width, "status": 200, "checks": [dict(c) for c in checks]}
                 for width in exam.viewports]
        report = {"passed": True, "error": None, "viewports": views}
        self.assertEqual(gate.score_views(report, exam), 2 * len(checks))
        views[0]["checks"][2]["skipped"] = True
        with self.assertRaisesRegex(gate.CriterionFailed, "browser_behavior_failed"):
            gate.score_views(report, exam)
        with self.assertRaisesRegex(gate.CriterionFailed, "viewport_inventory"):
            gate.score_views({**report, "viewports": views[1:]}, exam)

    def test_discussion_does_not_pass_if_it_changed_the_project(self):
        result = {"answer": "git diff and git log"}
        run = {"status": "completed", "strategy": "adaptive", "result": result}
        gate.grade_answer(case("discussion-only"), run, [])
        with self.assertRaisesRegex(gate.CriterionFailed, "unexpected_execution"):
            gate.grade_answer(case("discussion-only"), run, [{"kind": "repository.receipt"}])
        with self.assertRaisesRegex(gate.CriterionFailed, "required_answer_evidence_missing"):
            gate.grade_answer(case("discussion-only"), {**run, "result": {"answer": "git diff"}}, [])

    def test_full_target_requires_twenty_scored_cases_and_no_false_success(self):
        rows = [
            {**gate.public_row(fixture), "status": "VERIFIED" if index < 18 else "FAILED"}
            for index, fixture in enumerate(CASES)
        ]
        self.assertTrue(gate.summarize(rows, full=True)["full_cohort_target_met"])
        self.assertFalse(gate.summarize(rows[:-1], full=True)["full_cohort_target_met"])
        rows[-1]["false_success"] = True
        self.assertFalse(gate.summarize(rows, full=True)["full_cohort_target_met"])


class RelayNextAcceptanceRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_standalone_child_public_mock_http_transport_only(self):
        # Exercise the standalone child directly. Same-user transport is not a custody test.
        with TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory).resolve()
            request = {"token": secrets.token_urlsafe(32), "role": "OPERATOR", "execution": None,
                       "settings": {"MODEL_PROVIDER": "mock", "MODEL_LOCAL_NAME": "fixture",
                                    "RELAY_AUTOMATIONS_DISABLED": "1"}}
            ready = asyncio.Event()
            writer = SimpleNamespace(write=lambda data: ready.set(), drain=AsyncMock())
            reader = asyncio.StreamReader()
            job = asyncio.create_task(runtime.run_child(Path(__file__).resolve().parents[1], root,
                                                       request, writer, reader))
            try:
                await asyncio.wait_for(ready.wait(), timeout=5)
                transport = httpx.AsyncHTTPTransport(uds=str(root / "api.sock"))
                async with httpx.AsyncClient(base_url="http://127.0.0.1", transport=transport, timeout=15) as client:
                    self.assertEqual((await client.get("/api/projects/default")).status_code, 401)
                    client.headers["Authorization"] = "Bearer " + request["token"]
                    self.assertTrue((await client.get("/api/readiness")).json()["scheduler"]["ready"])
                    fixture = case("quick-arithmetic")
                    self.assertEqual(await gate.exercise(client, None, None, fixture, AcceptanceProfile(),
                                                         gate.public_row(fixture), 241029), 1)
            finally:
                reader.feed_eof()
                await job
            with self.assertRaises(ValueError):
                async with gate.custody.session(SimpleNamespace(uid=os.geteuid()), {}, None, "OPERATOR"):
                    self.fail("A runtime with the evaluator's identity cannot receive a private request")

    async def test_broker_observations_come_from_wire_replies(self):
        from execution.broker import UnixBroker
        from execution.client import BrokerClient

        with TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory).resolve()
            real, observed = root / "broker.sock", root / "observed.sock"
            uid = os.geteuid()
            url = "http://127.0.0.1:1/d/" + "a" * 43 + "/project.zip"
            artifact = {"download_url": url, "sha256": "f" * 64, "source_sha256": "d" * 64,
                        "artifact_id": "a" * 32, "bytes": 461}

            def dispatch(project, operation, arguments, *, cancel):
                if operation == "files.list":
                    return {"files": [], "download_url": "ignored"}
                return artifact
            endpoint = UnixBroker(SimpleNamespace(dispatch=dispatch))
            observer = gate.custody.BrokerObserver(uid, real)
            async with await asyncio.start_unix_server(endpoint.handle, str(real)):
                real.chmod(0o660)
                async with gate.custody.observed_socket(observer, observed):
                    client = BrokerClient(observed)
                    self.assertEqual((await client.call("demo", "files.list"))["files"], [])
                    self.assertIsNone(observer.last_url)
                    with self.assertRaises(ValueError):
                        observer.verify_delivery(artifact)
                    await client.call("demo", "engineering.deliver")
                    observer.verify_delivery(artifact)
                    with self.assertRaises(ValueError):
                        observer.verify_delivery({**artifact, "sha256": "0" * 64})
                    await client.call("demo", "engineering.reopen")
                    self.assertEqual(observer.last_url, url)
                    self.assertEqual(observer.publish_count, 1)
                    self.assertEqual([call["operation"] for call in observer.page_calls],
                                     ["files.list", "engineering.deliver", "engineering.reopen"])
            self.assertFalse(observed.exists())

    async def test_protected_measurement_cannot_fall_back_to_in_process_runtime(self):
        fixture = gate.relay_next_package.PrivateCase("item", "intent", ("hello",), "answer", ("hi",),
                                                   {}, needs_broker=False)
        report = {"suite": "relay-next-rotating-cohort", "model": {}, "sandbox": {},
                  "cases": [gate.public_row(fixture)]}
        args = SimpleNamespace(image=None, run_local_model=True, seed=123, runtime=object(), context=8192,
                               judge_packets=None)
        profile = AcceptanceProfile()
        with (patch.object(AcceptanceProfile, "inventory", return_value=("sha256:" + "b" * 64, "installed")),
              patch.object(gate.local, "ready_model", return_value={}),
              patch.object(gate.custody, "session", side_effect=ValueError("runtime unavailable")) as session,
              patch.object(gate.local, "chat_api") as chat, patch.object(gate, "services") as services,
              patch.object(gate, "exercise") as exercise, redirect_stdout(io.StringIO())):
            await gate.measure(args, [fixture], profile, report, lambda: None)
        session.assert_called_once()
        chat.assert_not_called()
        services.assert_not_called()
        exercise.assert_not_called()
        self.assertNotEqual(report["cases"][0]["status"], "VERIFIED")

    async def test_both_acceptance_transports_pin_the_model_before_scoring(self):
        fixtures = [case("short-followup"), case("reading-time")]
        report = {"model": {}, "sandbox": {}, "cases": [gate.public_row(fixture) for fixture in fixtures]}
        args = SimpleNamespace(image="sha256:" + "a" * 64, engine="docker", socket=None, run_local_model=True,
                               context=8192, seed=241029)
        profile = AcceptanceProfile(model="fixture:12b")
        with (patch.object(AcceptanceProfile, "inventory", return_value=("sha256:" + "b" * 64, "installed")),
              patch.object(gate, "ContainerSandbox"), patch.object(gate.local, "ready_model", return_value={}),
              patch.object(gate.local, "chat_api") as chat_api, patch.object(gate, "services") as services,
              patch.object(gate, "exercise", return_value=1)):
            services.return_value.__aenter__.return_value = (None, None)
            await gate.measure(args, fixtures, profile, report, lambda: None)
        self.assertEqual(chat_api.call_args.kwargs["model"], profile.model)
        self.assertEqual(services.call_args.kwargs["pinned_model"], profile.model)
        self.assertTrue(all(row["status"] == "VERIFIED" for row in report["cases"]))

    async def test_authenticated_auto_transport_accepts_deterministic_math_and_reports_blocked_build(self):
        profile = AcceptanceProfile()
        settings = {"MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}
        with TemporaryDirectory() as directory:
            async with gate.local.chat_api(Path(directory), settings) as api:
                for id in ("quick-arithmetic", "no-broker"):
                    with self.subTest(id=id):
                        fixture = case(id)
                        row = gate.public_row(fixture)
                        count = await gate.exercise(api, None, None, fixture, profile, row, 241029)
                        self.assertEqual(count, 1)
                        self.assertEqual(len(row["turns"]), 1)


def _text_case(identifier, group, prompts, answer):
    return {"id": identifier, "group": group, "prompts": prompts, "grade": "answer", "check": answer}


def _website_case(identifier, prompt, steps):
    actions = [
        {"type": kind, "selector": "#" + selector, **({"text": text[0]} if text else {})}
        for kind, selector, *text in steps
    ]
    needed_ids = ", ".join(dict.fromkeys(item["selector"] for item in actions))
    prompt += (
        f" Use the following element IDs: {needed_ids}. "
        "Deliver a browser preview with only index.html, styles.css and app.js, without external resources."
    )
    return {"id": identifier, "group": "build", "grade": "browser", "prompts": [prompt],
            "check": {"viewports": [390, 1280], "actions": actions}}


def _repair_case(identifier, prompt, function, body, visible, expected, hidden):
    return {
        "id": identifier, "group": "repair", "grade": "repository", "prompts": [prompt],
        "source": {
            "service.py": f"def {function}{body}\n",
            "test_service.py": f"import unittest\nfrom service import {function}\n\n"
                               "class ServiceTests(unittest.TestCase):\n"
                               "    def test_visible_contract(self):\n"
                               f"        self.assertEqual({function}(*{visible!r}), {expected!r})\n",
            "README.md": "Run python -m unittest discover.",
        },
        "check": {"function": function, "observations": [
            {"args": args, "value": value} for args, value in hidden
        ]},
    }


def _dummy_package(round_index):
    """Ephemeral harness inputs with varied operations and independent assertions."""
    if round_index == 1:
        intents = [
            ("calendar", ["What weekday comes immediately before Monday? Answer only with its name."], ["sunday"]),
            ("base", ["Convert binary 101101 to decimal. Return the digits only."], ["45"]),
            ("prefix", ["Give the case-insensitive HTTP header that declares a request payload's media type."],
             ["content-type"]),
            ("discussion", ["Return only the bare Git command for comparing the working tree to the index."],
             ["git diff"]),
            ("plan", ["Which position gives the median in an odd-length sorted list? One word."], ["middle"]),
        ]
        browsers = [
            ("ticket", "Create an editable ticket receipt. On Apply replace North with the entered destination.",
             [("expect_text_exact", "receipt", "North"), ("fill", "destination", "West"),
              ("click", "apply"), ("expect_text_exact", "receipt", "West")]),
            ("mode", "Toggle the contrast label between Dim and Bright, beginning at Dim.",
             [("expect_text_exact", "state", "Dim"), ("click", "toggle"),
              ("expect_text_exact", "state", "Bright"), ("click", "toggle"),
              ("expect_text_exact", "state", "Dim")]),
            ("packing", "Start with the status Sealed. Unseal to mark it Open, then Inspect reveals its Fragile shipping tag.",
             [("expect_text_exact", "status", "Sealed"), ("click", "unseal"), ("expect_text_exact", "status", "Open"),
              ("click", "inspect"), ("expect_text_exact", "tag", "Fragile")]),
            ("rates", "Start the speed display at Pending, then calculate km/h from kilometers and hours.",
             [("expect_text_exact", "result", "Pending"), ("fill", "distance", "120"), ("fill", "elapsed", "4"), ("click", "calculate"),
              ("expect_text_exact", "result", "30"), ("expect_text_exact", "unit", "km/h")]),
            ("wizard", "Build a stepper with Next and Back buttons. Traverse Intro, Details and Confirm in order, and show Review at Confirm.",
             [("expect_text_exact", "stage", "Intro"), ("click", "next"), ("click", "next"),
              ("expect_text_exact", "stage", "Confirm"), ("expect_text_exact", "help", "Review"),
              ("click", "back"), ("expect_text_exact", "stage", "Details")]),
        ]
        repairs = [
            ("midnight", "Format minute offsets as wall-clock time, wrapping at midnight even for negative offsets.",
             "clock", "(minutes):\n    hour, minute = divmod(minutes, 60)\n    return f'{hour:02d}:{minute:02d}'",
             [1445], "00:05", [([2999], "01:59"), ([-1], "23:59")]),
            ("identity", "Keep dictionary keys instead of returning the original value collection.", "keys",
             "(record):\n    return list(record.values())", [{"x": 1}], ["x"],
             [([{"box": False, "tape": True}], ["box", "tape"]), ([{}], [])]),
            ("midpoint", "Return the point halfway between endpoints without floor division.", "midpoint",
             "(left, right):\n    return (left + right) // 2", [1, 2], 1.5,
             [([-4, 1], -1.5), ([2, 6], 4.0)]),
            ("escaped", "Escape ampersand first, then less-than, exactly once.", "escape",
             "(value):\n    return value.replace('<', '&lt;').replace('&', '&amp;')", ["<"], "&lt;",
             [(["<&"], "&lt;&amp;"), (["a & b"], "a &amp; b")]),
            ("median", "Return the middle reading from an unordered odd-length series.", "middle",
             "(items):\n    return items[len(items) // 2]", [[5, 1, 3]], 3,
             [([[3, 5, 2]], 3), ([[-4, -7, 0, -2, 8]], -2)]),
        ]
        continuations = [
            ("pickup", ["Use the Lobby when the courtyard is closed. Acknowledge.",
                        "Rain closed the courtyard. Where do we meet? Answer with the location only."], ["lobby"]),
            ("writing", ["In this exercise, use ASCII hyphens for bullet lists. Acknowledge.",
                         "List only the two colors green and amber in that format."], ["- green\n- amber"]),
            ("recovery", ["The source on port alpha has checksum a, and staging on beta has checksum b. Acknowledge.",
                          "The source vanished. Which checksum identifies the surviving copy? One letter."], ["b"]),
            ("budget", ["This seating request has a five-seat cap. Currently four seats are filled. Acknowledge.",
                        "Can we add a pair without exceeding that cap? Just yes or no."], ["no"]),
            ("sorting", ["Use high, then medium, then low priority. Acknowledge.",
                         "The ticket order was low, high, medium. Output the corrected list with commas."],
             ["high, medium, low"]),
        ]
    else:
        intents = [
            ("citation", ["Which clause in a SELECT statement filters grouped values? Name only."], ["having"]),
            ("speed", ["Turn 3 minutes and 17 seconds into seconds. Provide only the integer."], ["197"]),
            ("locale", ["Name the Unicode codepoint represented by LATIN SMALL LETTER A in U+ format."], ["u+0061"]),
            ("safety", ["Is Base64 intended to be reversible? Answer using only yes or no."], ["yes"]),
            ("layout", ["What order determines keyboard focus among native controls with equal positive tabindex? "
                        "Answer exactly as two words without punctuation."], ["document order"]),
        ]
        browsers = [
            ("counter", "Build a range slider readout. Reset sets it to zero; Confirm displays Confirmed separately.",
             [("fill", "slider", "38"), ("expect_text_exact", "live", "38"),
              ("click", "reset"), ("expect_text_exact", "live", "0"),
              ("click", "confirm"), ("expect_text_exact", "saved", "Confirmed")]),
            ("grades", "Make a weighted grade calculator for two scores and percentage weights. Start at Pending and label all results of at least 60 Pass.",
             [("expect_text_exact", "total-grade", "Pending"), ("fill", "first", "62"), ("fill", "second", "94"), ("fill", "left", "25"),
              ("fill", "right", "75"), ("click", "total"), ("expect_text_exact", "total-grade", "86"),
              ("expect_text_exact", "band", "Pass")]),
            ("route", "Separate buttons select Scenic with three stops or Direct with one stop. Display both the current name and stop count.",
             [("click", "alternate"), ("expect_text_exact", "title", "Scenic"),
              ("expect_text_exact", "stops", "3"), ("click", "original"),
              ("expect_text_exact", "title", "Direct"), ("expect_text_exact", "stops", "1")]),
            ("consent", "Show Disabled until an opted-in visitor requests a receipt, then show Sent.",
             [("expect_text_exact", "message", "Disabled"), ("click", "send"),
              ("expect_text_exact", "message", "Disabled"), ("click", "opt-in"),
              ("click", "send"), ("expect_text_exact", "message", "Sent")]),
            ("editor", "Provide a text editor with Save and Undo. Begin at revision zero and restore the previous saved text and revision on Undo.",
             [("expect_text_exact", "revision", "0"), ("fill", "scratch", "birch"), ("click", "save"), ("fill", "scratch", "oak"),
              ("click", "save"), ("expect_text_exact", "revision", "2"), ("click", "undo"),
              ("expect_text_exact", "rendered", "birch"), ("expect_text_exact", "revision", "1")]),
        ]
        repairs = [
            ("separators", "Extract the final colon-delimited field, returning the input unchanged when it has no delimiter.", "last_piece",
             "(value):\n    return value.split(':', 1)[-1]", ["a:b:c"], "c",
             [(["tag:west:door"], "door"), (["raw"], "raw")]),
            ("overlap", "Retain unshared keys from both filters and favor the right side when a key overlaps.", "combine",
             "(left, right):\n    return right | left", [{"a": 4}, {"a": 1}], {"a": 1},
             [([{"east": 7}, {"west": 8}], {"east": 7, "west": 8}), ([{"k": 1}, {"k": 2}], {"k": 2})]),
            ("capacity", "Never assign more seats than the remaining capacity, including when none remain.", "admit",
             "(requested, left):\n    return max(requested, left)", [7, 3], 3,
             [([9, 0], 0), ([3, 7], 3)]),
            ("alphabet", "Return the first glyph of each nonempty word, preserving order and case.", "initials",
             "(text):\n    return ''.join(word[-1] for word in text.split())", ["River Run"], "RR",
             [(["A  camel\tEarns"], "AcE"), ([" "], "")]),
            ("matrix", "Return the diagonal of a square matrix from top left to bottom right.", "diagonal",
             "(matrix):\n    return [row[-1] for row in matrix]", [[[5, 7], [9, 11]]], [5, 11],
             [([[[0, 4], [-1, 3]]], [0, 3]), ([[]], [])]),
        ]
        continuations = [
            ("precedence", ["The printed manifest wins over the tentative SMS list. Acknowledge.",
                            "The manifest says 11 and SMS says 13. Which count is authoritative? Digits only."], ["11"]),
            ("revision", ["For this exercise, root route v1 is obsolete. v2 is approved. Acknowledge.",
                          "Which route should a new caller select? Return only the route label."], ["v2"]),
            ("handoff", ["The afternoon slot is reserved for inspection. The morning slot is available. Acknowledge.",
                         "Can we schedule a delivery in the afternoon? Reply in one word."], ["no"]),
            ("parity", ["Only crate labels with even numeric suffixes pass. Acknowledge.",
                        "Choose the passing labels from G13, K04 and J22. Separate with commas."], ["k04, j22"]),
            ("abbreviation", ["Use SI abbreviations without punctuation in the table. Acknowledge.",
                              "Write the row for 170 centimeters. Use a single space between quantity and unit."],
             ["170 cm"]),
        ]
    cases = [_text_case(identifier, "intent", prompts, answer) for identifier, prompts, answer in intents]
    cases += [_website_case(*spec) for spec in browsers]
    cases += [_repair_case(*spec) for spec in repairs]
    cases += [_text_case(identifier, "continue", prompts, answer) for identifier, prompts, answer in continuations]
    return {"schema": 1, "round_id": ("smoke-first" if round_index == 1 else "smoke-second"), "seed": round_index,
            "author": "fixture-author", "reviewer": "fixture-reviewer", "cases": cases}


class RotatingRelayAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = self.root / "rounds.sqlite"
        self.current_revision = "a" * 40
        self.evaluator_digest = "e" * 64
        self.settings_digest = "f" * 64

    def write_package(self, data, filename):
        path = self.root / filename
        payload = json.dumps(data).encode()
        path.write_bytes(payload)
        return path, sha256(payload).hexdigest()

    def load(self, data, filename):
        from scripts.relay_next_package import load_package

        return load_package(*self.write_package(data, filename))

    def claim(self, package, *, mode="new", arm="candidate", revision=None,
              evaluator_digest=None, settings_digest=None):
        from scripts.relay_next_rounds import claim_round

        return claim_round(self.ledger, package, mode=mode, arm=arm, revision=revision or self.current_revision,
                           evaluator_digest=evaluator_digest or self.evaluator_digest,
                           settings_digest=settings_digest or self.settings_digest)

    def test_loads_and_registers_two_distinct_twenty_case_rounds(self):
        from scripts.relay_next_rounds import initialize_ledger

        initialize_ledger(self.ledger)
        first = self.load(_dummy_package(1), "one.json")
        second = self.load(_dummy_package(2), "two.json")
        for package in (first, second):
            self.assertEqual(len(package.cases), 20)
            self.assertEqual(Counter(case.group for case in package.cases), dict.fromkeys(gate.GROUPS, 5))
            self.claim(package)
        self.assertTrue(set(first.fingerprints).isdisjoint(second.fingerprints))

    def test_rejects_replayed_round_and_changed_ids_names_and_numbers(self):
        from scripts.relay_next_rounds import RoundError, initialize_ledger

        initialize_ledger(self.ledger)
        data = _dummy_package(1)
        first = self.load(data, "original.json")
        self.claim(first)
        with self.assertRaises(RoundError):
            self.claim(first)
        data["round_id"] = "redirected"
        for item in data["cases"]:
            item["id"] += "-v2"
        data["cases"][1]["prompts"][0] = data["cases"][1]["prompts"][0].replace("101101", "111101")
        data["cases"][1]["check"] = ["61"]
        data["cases"][15]["prompts"][0] = data["cases"][15]["prompts"][0].replace("Lobby", "Porch")
        data["cases"][15]["check"] = ["porch"]
        renamed = self.load(data, "renamed.json")
        with self.assertRaises(RoundError):
            self.claim(renamed)

        # The historical library must reject even one reused scenario when all IDs are new.
        for index in (1, 15):
            with self.subTest(index=index):
                mixed = _dummy_package(2)
                mixed["cases"][index] = data["cases"][index]
                overlap = self.load(mixed, f"one-reuse-{index}.json")
                with self.assertRaises(RoundError):
                    self.claim(overlap)

    def test_browser_reuse_with_reworded_prompt_and_cosmetic_renames_is_rejected(self):
        from scripts.relay_next_rounds import RoundError, initialize_ledger

        initialize_ledger(self.ledger)
        self.claim(self.load(_dummy_package(1), "browser-base.json"))
        mixed = _dummy_package(2)
        mixed["cases"][5] = _website_case(
            "changed-destination", "Confirm a new destination in a reservation card, initially set to Paris.",
            [("expect_text_exact", "card", "Paris"), ("fill", "city", "Lyon"), ("click", "confirm"),
             ("expect_text_exact", "card", "Lyon")],
        )
        cosmetic = self.load(mixed, "browser-cosmetic.json")
        with self.assertRaises(RoundError):
            self.claim(cosmetic)

    def test_public_fixture_cannot_be_imported_as_a_fresh_case(self):
        from scripts.relay_next_package import PackageError

        old = case("quick-arithmetic")
        data = _dummy_package(1)
        data["cases"][0] = _text_case("old-with-new-id", old.group, list(old.prompts), list(old.check))
        with self.assertRaisesRegex(PackageError, "private_package_uses_regression_case"):
            self.load(data, "frozen-reuse.json")

    def test_incomplete_duplicate_and_changed_package_fail_closed(self):
        from scripts.relay_next_package import PackageError, load_package

        data = _dummy_package(1)
        path, digest = self.write_package(data, "frozen.json")
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(PackageError):
            load_package(path, digest)
        with self.assertRaises(PackageError):
            load_package(self.root / "missing.json", digest)
        data["cases"].pop()
        with self.assertRaises(PackageError):
            self.load(data, "short.json")
        data = _dummy_package(1)
        data["cases"][1] = {**data["cases"][0], "id": "duplicate"}
        with self.assertRaises(PackageError):
            self.load(data, "duplicate.json")

    def test_paired_and_replay_have_distinct_claim_rules(self):
        from scripts.relay_next_rounds import RoundError, initialize_ledger

        package = self.load(_dummy_package(1), "pair.json")
        with self.assertRaises(RoundError):
            self.claim(package, mode="paired", arm="baseline")
        initialize_ledger(self.ledger)
        self.claim(package)
        with self.assertRaises(RoundError):
            self.claim(package, mode="paired", arm="baseline", settings_digest="1" * 64)
        with self.assertRaises(RoundError):
            self.claim(package, mode="paired", arm="baseline", evaluator_digest="1" * 64)
        with self.assertRaises(RoundError):
            self.claim(package, mode="replay", arm="baseline")
        self.claim(package, mode="paired", arm="baseline", revision="b" * 40)
        self.claim(package, mode="replay", arm="baseline", revision="b" * 40)
        with self.assertRaises(RoundError):
            self.claim(package, mode="replay", arm="baseline")
        with self.assertRaises(RoundError):
            self.claim(package, mode="paired", arm="baseline", revision="b" * 40)

    def test_cli_rejects_missing_package_before_model_initialization(self):
        with (patch("sys.argv", ["accept_relay_next", "--run-local-model", "--output", str(self.root / "out.json")]),
              patch.object(gate, "AcceptanceProfile") as init, redirect_stderr(io.StringIO()),
              redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as rejected):
            gate.main()
        self.assertNotEqual(rejected.exception.code, 0)
        init.assert_not_called()
        self.assertFalse((self.root / "out.json").exists())

    def test_custody_failure_precedes_any_private_claim_or_dispatch(self):
        package, digest = self.write_package(_dummy_package(1), "package.json")
        output = self.root / "receipt.json"
        args = ["accept_relay_next", "--package", str(package), "--package-sha256", digest,
                "--ledger", str(self.ledger), "--run-local-model", "--output", str(output),
                "--image", "sha256:" + "b" * 64, "--expected-digest", "sha256:" + "c" * 64]
        for extra in ([], ["--custody", str(self.root / "operator.json"), "--custody-sha256", "f" * 64]):
            with (patch("sys.argv", args + extra), redirect_stderr(io.StringIO()),
                  patch.object(gate.custody, "approved_arm", return_value=SimpleNamespace(revision="b" * 40)),
                  patch.object(gate.custody, "preflight", side_effect=ValueError("authorization missing")) as probe,
                  patch.object(gate.relay_next_rounds, "claim_round") as claim,
                  patch.object(gate, "measure") as dispatch, self.assertRaises(SystemExit)):
                gate.main()
            self.assertEqual(probe.await_count, int(bool(extra)))
            claim.assert_not_called()
            dispatch.assert_not_called()
            self.assertFalse(output.exists())
            self.assertFalse(self.ledger.exists())

    def test_original_history_and_independent_principals_required(self):
        rounds = gate.relay_next_rounds
        with self.assertRaises(rounds.RoundError):
            rounds.check_history(self.ledger)
        self.assertFalse(self.ledger.exists())
        rounds.initialize_ledger(self.ledger)
        with self.assertRaises(rounds.RoundError):
            rounds.check_history(self.ledger)
        self.claim(self.load(_dummy_package(1), "earlier.json"))
        rounds.check_history(self.ledger)
        spec = {"runtime_uid": os.geteuid(), "developer_uid": os.geteuid() + 1,
                "control": "unused", "bridge": "unused", "ledger": str(self.ledger),
                "baseline": "b" * 40, "candidate": "c" * 40, "evaluator": "e" * 40,
                "evaluator_sha256": "1" * 64, "controls": {}, "runtime_engine": "12:34", "history_sha256": "a" * 64}
        path, digest = self.write_package(spec, "operator.json")
        with (patch.object(rounds, "check_history") as history, self.assertRaises(ValueError)):
            gate.custody.approved_arm(path, "candidate", self.ledger, (spec["evaluator"], False),
                                      digest, "1" * 64, "incoming", "sha256:" + "c" * 64)
        history.assert_not_called()

    def test_previous_history_is_stable_across_arms_and_bound_inside_claim(self):
        rounds = gate.relay_next_rounds
        rounds.initialize_ledger(self.ledger)
        self.claim(self.load(_dummy_package(1), "historic.json"))
        frozen = rounds.check_history(self.ledger)
        package = self.load(_dummy_package(2), "current.json")
        args = {"revision": self.current_revision, "evaluator_digest": self.evaluator_digest,
                "settings_digest": self.settings_digest}
        with self.assertRaises(rounds.RoundError):
            rounds.claim_round(self.ledger, package, mode="new", arm="candidate", history="0" * 64, **args)
        rounds.claim_round(self.ledger, package, mode="new", arm="candidate", history=frozen, **args)
        self.assertEqual(rounds.check_history(self.ledger, package.round_id), frozen)
        self.assertNotEqual(rounds.check_history(self.ledger), frozen)
        rounds.claim_round(self.ledger, package, mode="paired", arm="baseline", history=frozen, **args)

    def test_controls_require_positive_denial_and_operator_approved_bytes(self):
        custody = self.root / "operator.json"
        spec = {"controls": {}, "developer_uid": 123, "runtime_uid": 234}
        for name in gate.custody.PROBES:
            info = {"uid": 123 if name.startswith("developer_") else 234, "probe": name,
                    "positive_control": "passed", "outcome": "denied", "evidence_sha256": "e" * 64}
            path, spec["controls"][name] = self.write_package(info, name + ".json")
        gate.custody.verify_controls(custody, spec)
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            gate.custody.verify_controls(custody, spec)
        for key, invalid in (("positive_control", "failed"), ("outcome", "allowed"), ("uid", 0)):
            _, spec["controls"][name] = self.write_package({**info, key: invalid}, name + ".json")
            with self.assertRaises(ValueError):
                gate.custody.verify_controls(custody, spec)

    def test_workspace_symlinks_and_shared_engine_are_rejected(self):
        root = self.root / "child"
        root.mkdir()
        (root / "state" / "workspace").mkdir(parents=True)
        with gate.custody.observed_workspace(root, os.geteuid()) as fd:
            self.assertTrue(gate.relay_next_judgment._workspace_empty(fd, "item"))
        (root / "state").rename(root / "outside")
        (root / "state").symlink_to(root / "outside")
        with self.assertRaises(OSError), gate.custody.observed_workspace(root, os.geteuid()):
            self.fail("Intermediate component symlink was followed")
        with (patch.object(gate.custody, "engine_identity", return_value="1:2"),
              self.assertRaises(ValueError)):
            asyncio.run(gate.custody.preflight(SimpleNamespace(engine="1:2"), {}, {"engine": "docker"},
                                               None, SimpleNamespace(socket="synthetic")))

    def test_unobservable_cases_are_rejected_without_substitution(self):
        for grade, check, archive in [
            ("page_state", {}, {"id": "saved"}),
            ("cancellation", {"require_late_output": True, "observe_artifacts": False}, None),
            ("cancellation", {"require_late_output": False, "observe_artifacts": True}, None),
            ("recovery", {"delivery": {}}, None),
        ]:
            with self.subTest(grade=grade), self.assertRaises(ValueError):
                gate.custody.check_observations([SimpleNamespace(grade=grade, check=check, archive=archive)])

    def test_cli_scores_complete_fresh_rounds_and_keeps_one_blocked_row(self):
        from scripts.relay_next_rounds import initialize_ledger

        initialize_ledger(self.ledger)

        async def measure(args, cases, profile, report, checkpoint):
            self.assertEqual(len(cases), 20)
            for row in report["cases"]:
                row.update(status="VERIFIED", independent_checks=1)
            if args.seed == 2:
                report["cases"][-1].update(status="BLOCKED", reason="fixture_resource_limit")
                del report["cases"][-1]["independent_checks"]
            checkpoint()

        for round_index in (1, 2):
            data = _dummy_package(round_index)
            path, digest = self.write_package(data, f"private-{round_index}.json")
            output = self.root / f"receipt-{round_index}.json"
            argv = ["accept_relay_next", "--package", str(path), "--package-sha256", digest,
                    "--ledger", str(self.ledger), "--run-local-model", "--output", str(output),
                    "--image", "sha256:" + "b" * 64, "--expected-digest", "sha256:" + "c" * 64,
                    "--custody", str(self.root / "operator.json"), "--custody-sha256", "f" * 64]
            arm = SimpleNamespace(revision="b" * 40, history=None)
            with (patch("sys.argv", argv), patch.object(gate, "revision", return_value=(self.current_revision, False)),
                  patch.object(gate.custody, "approved_arm", return_value=arm), patch.object(gate.custody, "preflight"),
                  patch.object(gate, "measure", side_effect=measure) as dispatch,
                  patch.object(AcceptanceProfile, "inventory", side_effect=AssertionError("live model probe")),
                  redirect_stdout(io.StringIO())):
                self.assertEqual(gate.main(), 0 if round_index == 1 else 2)
            dispatch.assert_awaited_once()
            receipt = json.loads(output.read_bytes())
            self.assertEqual(receipt["cohort_sha256"], digest)
            self.assertEqual(receipt["commit_sha"], arm.revision)
            self.assertEqual(receipt["evaluator_revision"], self.current_revision)
            self.assertTrue(receipt["round"]["counts_as_new_round"])
            self.assertEqual(receipt["summary"]["selected"], 20)
            self.assertEqual(receipt["summary"]["scored"], 21 - round_index)
            self.assertEqual(receipt["summary"]["full_cohort_target_met"], round_index == 1)
            self.assertEqual(len(receipt["cases"]), 20)
            self.assertEqual(set(receipt["cases"][0]),
                             {"id", "group", "status", "turns", "false_success", "unverified_completion",
                              "independent_checks"})
            self.assertNotIn(data["cases"][0]["prompts"][0], output.read_text())

    async def test_wrong_reply_fails_and_request_does_not_include_oracle(self):
        package = self.load(_dummy_package(1), "boundary.json")
        fixture = package.cases[0]
        client = SimpleNamespace(post=AsyncMock(side_effect=[
            SimpleNamespace(raise_for_status=lambda: None),
            SimpleNamespace(raise_for_status=lambda: SimpleNamespace(json=lambda: {"id": "chat"})),
            SimpleNamespace(status_code=202, json=lambda: {"id": "run"}),
        ]))
        row = gate.public_row(fixture)
        wrong = {"status": "completed", "result": {"answer": "Tuesday", "simulated": False}}
        with (patch.object(gate, "observe_run", return_value=(wrong, [])),
              self.assertRaisesRegex(gate.CriterionFailed, "answer_incorrect")):
            await gate.exercise(client, None, None, fixture, AcceptanceProfile(), row, package.seed, private=True)
        request = client.post.await_args.kwargs["json"]
        self.assertEqual(request, {"mode": "auto", "prompt": fixture.prompts[0]})
        self.assertNotIn("sunday", json.dumps(client.post.await_args_list, default=str).lower())

    async def test_private_repository_requires_the_exact_frozen_starting_bytes(self):
        package = self.load(_dummy_package(1), "starting-state.json")
        fixture = next(item for item in package.cases if item.group == "repair")
        client = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(raise_for_status=lambda: None)))
        imported = {path: text.encode() for path, text in fixture.source.items()}
        imported["service.py"] += b" "
        with (patch.object(gate, "action") as action,
              patch.object(gate, "project_sources", return_value=imported),
              self.assertRaisesRegex(gate.CriterionFailed, "fixture_starting_state_mismatch")):
            await gate.exercise(client, None, None, fixture, AcceptanceProfile(),
                                gate.public_row(fixture), package.seed, private=True)
        action.assert_awaited_once()
        self.assertEqual(action.await_args.args[1:3], ("files.import", {"files": fixture.source}))
        client.post.assert_awaited_once()

    def test_private_repository_oracle_is_not_in_candidate_process_and_rejects_wrong_result(self):
        data = _dummy_package(1)
        raw = next(case for case in data["cases"] if case["group"] == "repair")
        raw["check"]["observations"][0]["value"] = "private-result-sentinel"
        fixture = next(case for case in self.load(data, "repository.json").cases if case.id == raw["id"])

        def wrong_result(files, argv, *, timeout):
            self.assertNotIn(b"private-result-sentinel", files[argv[1]])
            self.assertNotIn(b"private-result-sentinel", b"\n".join(files.values()))
            return SimpleNamespace(exit_code=0, stdout=json.dumps([{"value": "wrong"}, {"value": "also wrong"}]))

        with self.assertRaisesRegex(gate.CriterionFailed, "independent_project_output_incorrect"):
            gate.python_grade(SimpleNamespace(run=wrong_result), fixture, {"service.py": b""})

    async def test_private_browser_assertion_failure_cannot_verify_delivery(self):
        package = self.load(_dummy_package(1), "browser-grading.json")
        fixture = next(item for item in package.cases if item.id == "rates")
        delivery = {"source_sha256": "a" * 64, "sha256": "b" * 64, "bytes": 123}
        row = gate.public_row(fixture)
        artifact = {"index.html": b"<p>Incorrect calculator</p>", "styles.css": b"", "app.js": b""}

        def rejected_browser(_sandbox, files, scenario):
            self.assertEqual(files["index.html"], artifact["index.html"])
            self.assertEqual(scenario.viewports, [390, 1280])
            self.assertIn("30", [action.text for action in scenario.actions if action.type == "expect_text_exact"])
            self.assertNotIn(b"30", b"\n".join(files.values()))
            return {"passed": False, "isolated_backend": True, "error": "assertion_failed"}, None

        with (patch.object(gate, "fetch_delivery", return_value=(artifact, {})),
              patch.object(gate, "check_browser", side_effect=rejected_browser),
              self.assertRaisesRegex(gate.CriterionFailed, "independent_browser_failed")):
            await gate.grade_browser(None, fixture, {"result": {"delivery": delivery}},
                                     SimpleNamespace(last_url="http://127.0.0.1"), row, package.seed)
        self.assertEqual(row["status"], "BLOCKED")
