"""Project-only lab projection, typed symptom triage and abstention on ungraded work."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

from fastapi.testclient import TestClient

from backend.app import create_app
from lab.observations import analyze_observations
from memory.store import Store
from memory.task_observations import collect_outcomes, validate_observations


PRIVATE = "never-serialize-private-source-or-provider-message"


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(closing(Store(":memory:")))
        self.runs = self.store.conversations
        self.other = self.runs.create_project("other", "Private project", actor="admin")
        self.chat = self.runs.create_conversation("default", PRIVATE, actor="operator")["id"]

    def task(self, *, status="failed", code="execution_failed", events=(), project="default"):
        chat = self.chat if project == "default" else self.runs.create_conversation(project, PRIVATE, actor="operator")["id"]
        run = self.runs.create_run(project, chat, PRIVATE, "direct", 1000, actor="operator")["id"]
        self.runs.start(run)
        for kind, event in events:
            self.runs.event(run, kind, event)
        if status == "completed":
            self.runs.finish(run, "completed", result={"answer": PRIVATE})
        else:
            self.runs.finish(run, status, error={"code": code, "message": PRIVATE, "retryable": False})
        return run

    def packet(self, limit=64):
        return collect_outcomes(self.store._db, project="default", limit=limit)

    @staticmethod
    def design_attempt(attempt, digest, *, provider="local", **overrides):
        return [
            ("model.call", {"node_id": "design", "attempt": attempt, "output_tokens": 32,
                            "provider": provider, "simulated": provider == "mock", "model": PRIVATE}),
            ("engineering.draft_diagnostic", {"node_id": "design", "category": "browser_effect_missing",
                                              "attempt": attempt, "output_tokens": 32, "draft_digest": digest,
                                              "query": PRIVATE, "argv": [PRIVATE], **overrides}),
        ]

    def test_repeated_web_design_rejection_is_one_text_free_planning_observation(self):
        first, second = self.design_attempt(1, "a"*64), self.design_attempt(2, "b"*64)
        mixed = first + self.design_attempt(2, "c"*64, category=PRIVATE) + second
        run = self.task(code="verification_failed", events=mixed + first + second)
        self.task(code="verification_failed", events=first + self.design_attempt(2, "d"*64, provider="mock"))
        self.task(code="verification_failed", events=first + second, project="other")
        # Inspect the actual SQLite boundary as well as the final report.
        projected = []
        db = self.store._db
        factory = db.row_factory
        try:
            def capture(cursor, row):
                projected.extend(row)
                return factory(cursor, row) if factory else row
            db.row_factory = capture
            packet = self.packet()
        finally:
            db.row_factory = factory
        report = analyze_observations(packet)
        self.assertEqual(report["sampled"], 2)
        self.assertEqual(report["categories"]["planning"], 1)
        self.assertEqual(report["simulated_categories"]["planning"], 1)
        self.assertEqual(report["unclassified_terminal_failures"], 0)
        finding, = report["findings"]
        self.assertEqual((finding["signal"], finding["count"]), ("browser_effect_missing", 1))
        self.assertEqual(finding["refs"], [r["ref"] for r in packet["rows"] if r["provenance"] == "local_reported"])
        self.assertEqual(finding["root_cause_status"], "hypothesis")
        self.assertTrue(finding["next_check"] and finding["counterevidence"])
        self.assertEqual(report["reproducibility"]["replayed"], 0)
        self.assertNotIn(run, json.dumps([packet, report]))
        for private in (PRIVATE, "a"*64, "b"*64, "c"*64, "d"*64):
            self.assertNotIn(private, json.dumps([projected, packet, report]))

    def test_live_and_reverse_failures_have_distinct_evidence_and_no_payload(self):
        def attempt(category, number, letter):
            return self.design_attempt(number, letter * 64, category=category)

        typing, switch = "browser_live_text_missing", "browser_reverse_coverage"
        for code in (typing, switch):
            events = attempt(code, 1, "a") + attempt(code, 2, "b")
            self.task(code="verification_failed", events=events)
            self.task(code="verification_failed", status="completed", events=events)
            self.task(code="verification_failed", events=events, project="other")
            self.task(code="verification_failed", events=attempt(code, 1, "c") + attempt(code, 2, "c"))
            self.task(code=code)
        self.task(code="verification_failed", events=attempt(typing, 1, "d") + attempt(switch, 2, "e"))
        self.task(code="verification_failed", events=attempt("other", 1, "f") + attempt("other", 2, "a"))
        packet = self.packet()
        report = analyze_observations(packet)
        self.assertEqual(report["categories"]["planning"], 2)
        self.assertEqual({r["signal"]: r["count"] for r in report["findings"]}, {typing: 1, switch: 1})
        self.assertEqual(report["unclassified_terminal_failures"], 6)
        for private in (PRIVATE, "a" * 64, "b" * 64, "draft_digest"):
            self.assertNotIn(private, json.dumps([packet, report]))

    def test_each_repeated_browser_signal_needs_its_own_pair_of_rejections(self):
        def conflict(n, letter):
            return self.design_attempt(n, letter * 64, category="browser_state_conflict")

        missing = self.design_attempt(1, "a"*64)
        self.task(code="verification_failed", events=missing + conflict(2, "b"))
        self.task(code="verification_failed", events=conflict(1, "c") + conflict(2, "c"))
        self.task(code="verification_failed", events=conflict(1, "d") + conflict(2, "e"))
        self.task(code="verification_failed", events=missing + self.design_attempt(2, "f"*64)
                  + conflict(3, "c") + conflict(4, "d"))
        self.task(code="browser_state_conflict")
        packet = self.packet()
        report = analyze_observations(packet)
        self.assertEqual(report["categories"]["planning"], 2)
        self.assertEqual(report["unclassified_terminal_failures"], 3)
        self.assertEqual({v["signal"]: v["count"] for v in report["findings"]},
                         {"browser_effect_missing": 1, "browser_state_conflict": 2})
        for mutation in ({"source": "task"}, {"source": "automation"}, {"status": "completed"}):
            row = {**packet["rows"][0], "signals": ["browser_state_conflict"], **mutation}
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_observations({"version": 1, "rows": [row]})

    def test_nul_terminated_prefixes_cannot_alias_a_different_design_or_terminal_code(self):
        first = self.design_attempt(1, "a"*64)
        second = self.design_attempt(2, "b"*64)
        self.task(code="verification_failed\0other", events=first + second)
        for index, field in ((0, "provider"), (0, "node_id"), (1, "category"), (1, "node_id"), (1, "draft_digest")):
            events = list(second)
            kind, detail = events[index]
            events[index] = (kind, {**detail, field: detail[field] + "\0other"})
            self.task(code="verification_failed", events=first + events)
        self.task(code="verification_failed", events=first + second)
        report = analyze_observations(self.packet())
        self.assertEqual(report["unclassified_terminal_failures"], 6)
        self.assertEqual(report["categories"]["planning"], 1)

    def test_web_design_evidence_must_be_distinct_valid_bound_and_terminal(self):
        first, second = self.design_attempt(1, "a"*64), self.design_attempt(2, "b"*64)
        invalid = [
            first, first + first, first + self.design_attempt(2, "a"*64),
            first + self.design_attempt(1, "b"*64), first + second[1:],
            first + [("model.call", {**second[0][1], "node_id": "other"}), second[1]],
            first + second + [("ignored", {})]*48,
        ]
        for field, value in (("category", "browser_reload_missing"), ("category", PRIVATE), ("node_id", "other"),
                             ("attempt", True), ("attempt", "2"), ("output_tokens", 0), ("output_tokens", 32.0),
                             ("output_tokens", 33), ("draft_digest", "A"*64), ("draft_digest", "f"*63),
                             ("draft_digest", "0"*64 + "\u0000" + PRIVATE)):
            invalid.append(first + [second[0], (second[1][0], {**second[1][1], field: value})])
        for events in invalid:
            self.task(code="verification_failed", events=events)
        self.task(status="completed", events=first + second)
        self.task(code="execution_failed", events=first + second)
        self.task(code="browser_effect_missing")
        packet = self.packet()
        report = analyze_observations(packet)
        self.assertEqual(report["sampled"], len(invalid) + 3)
        self.assertEqual(report["unclassified_terminal_failures"], len(invalid) + 2)
        self.assertEqual(report["findings"], [])
        for mutation in ({"source": "task"}, {"source": "automation"}, {"status": "completed"}):
            row = {**packet["rows"][0], "signals": ["browser_effect_missing"], **mutation}
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                analyze_observations({"version": 1, "rows": [row]})

    def test_seven_observed_categories_and_empty_unknown_denials(self):
        source = sha256(PRIVATE.encode()).hexdigest()
        frozen = ("repository.receipt", {"tool": "repository.verify", "outcome": "returned", "check_status": "failed",
                  "diagnostic": "tests_failed", "source_sha256": source, "base": "c"*64,
                  "declared_cases": 2, "argv": ["python", "-m", "unittest", "discover"]})
        local = ("model.call", {"provider": "local", "simulated": False, "model": PRIVATE})
        self.task(code="invalid_plan", events=[local])
        self.task(events=[frozen, local])
        self.task(events=[frozen, local])
        self.task(events=[("tool.receipt", {"status": "error", "error": {"code": "invalid_call", "message": PRIVATE}})])
        self.task(status="completed", events=[("memory.retrieved", {"method": "lexical_fallback", "sources": [PRIVATE]})])
        self.task(code="model_unavailable")
        self.task(status="interrupted")
        self.task(code="deadline")
        self.task(code=PRIVATE, events=[("tool.receipt", {"status": "error", "error": {"code": "capability_denied"}})])
        synthetic = self.task(code="invalid_plan", events=[("model.call", {"provider": "mock", "simulated": False})])
        foreign = self.task(code="deadline", project="other")
        self.task(status="completed", events=[frozen, ("repository.receipt", {"tool": "repository.verify",
                  "outcome": "returned", "check_status": "passed", "diagnostic": "passed"})])
        packet = self.packet()
        self.assertEqual(validate_observations(packet), packet)
        report = analyze_observations(packet)
        self.assertEqual(report["categories"], {"planning": 1, "coding": 2, "tool_use": 1, "memory": 1,
                                               "model_routing": 1, "reliability": 1, "execution": 1})
        self.assertEqual(report["simulated_categories"]["planning"], 1)
        self.assertEqual(report["unclassified_terminal_failures"], 1)
        self.assertEqual(report["reproducibility"]["replayed"], 0)
        groups = report["reproducibility"]["repeated_check_bindings"]
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0]["observations"], len(set(groups[0]["refs"]))), (2, 2))
        for item in report["findings"]:
            self.assertEqual(item["root_cause_status"], "hypothesis")
            self.assertTrue(item["next_check"] and item["counterevidence"])
        public = json.dumps([packet, report])
        for private in (PRIVATE, self.chat, synthetic, foreign, source):
            self.assertNotIn(private, public)
        self.assertEqual(self.packet(1)["rows"], packet["rows"][:1])
        with self.assertRaises(KeyError):
            collect_outcomes(self.store._db, project="missing")
        with self.assertRaises(ValueError):
            self.packet(True)

    def test_packet_rejects_unknown_fields_labels_duplicate_evidence_and_unbound_signature(self):
        self.task(code="invalid_plan")
        packet = self.packet()
        row = packet["rows"][0]
        for mutation in ({"error": PRIVATE}, {"provenance": "real"}, {"signals": [PRIVATE]},
                         {"ref": "../private"}, {"check": "a"*64}, {"signals": ["invalid_plan"]*2}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                analyze_observations({"version": 1, "rows": [{**row, **mutation}]})
        with self.assertRaises(ValueError):
            analyze_observations({"version": 1, "rows": [row, row]})
        with self.assertRaises(ValueError):
            analyze_observations({"version": True, "rows": []})

    def test_records_legacy_task_without_retaining_its_error(self):
        self.store.create_task("legacy-run", "default", PRIVATE, actor="operator")
        self.store.set_task("legacy-run", "failed", error=PRIVATE)
        result = self.packet()
        self.assertEqual(result["rows"][0]["source"], "task")
        self.assertEqual(result["rows"][0]["signals"], [])
        self.assertNotIn(PRIVATE, json.dumps(result))


class ProjectObservationApiTests(unittest.TestCase):
    def test_collects_actual_failed_local_route_and_real_mock_completion_separately(self):
        with TemporaryDirectory() as root:
            keys = {name + "_TOKEN": secrets.token_urlsafe(32) for name in ("OPERATOR", "ADMIN", "VIEWER")}
            config = dict(keys, DATA_DIR=str(Path(root) / "state"), RELAY_AUTOMATIONS_DISABLED="1",
                          MODEL_PROVIDER="local", MODEL_LOCAL_NAME="unavailable-test-model",
                          MODEL_LOCAL_URL="http://127.0.0.1:1/v1", MODEL_FALLBACK="")
            auth = {"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}
            for provider in ("local", "mock"):
                config["MODEL_PROVIDER"] = provider
                app = create_app(config)
                with TestClient(app, headers=auth) as api:
                    base = "/api/projects/default/conversations"
                    chat = api.post(base, json={"title": PRIVATE}).raise_for_status().json()["id"]
                    job = api.post(base + "/" + chat + "/messages",
                                   json={"mode": "direct", "prompt": PRIVATE}).raise_for_status().json()
                    run_url = base + "/" + chat + "/runs/" + job["id"]
                    deadline = monotonic() + 10
                    while monotonic() < deadline:
                        row = api.get(run_url).raise_for_status().json()
                        if row["status"] not in ("queued", "running"):
                            break
                        sleep(.03)
                    if provider == "local":
                        self.assertEqual((row["status"], row["error"]["code"]), ("failed", "model_unavailable"))
                    else:
                        self.assertEqual(row["status"], "completed")
            with closing(Store(Path(root) / "state" / "workbench.sqlite3")) as store:
                packet = collect_outcomes(store._db, project="default")
            report = analyze_observations(packet)
            self.assertEqual(report["outcomes"], {"completed": 1, "failed": 1})
            self.assertEqual(report["provenance"]["simulated"], 1)
            self.assertEqual(report["categories"]["model_routing"], 1)
            self.assertNotIn(PRIVATE, json.dumps(packet))

    def test_successful_scheduled_read_is_a_deterministic_local_observation(self):
        with TemporaryDirectory() as root:
            config = {name + "_TOKEN": secrets.token_urlsafe(32) for name in ("OPERATOR", "ADMIN", "VIEWER")}
            config.update(DATA_DIR=root, MODEL_PROVIDER="mock")
            auth = {"Authorization": "Bearer " + config["ADMIN_TOKEN"]}
            path = "/api/projects/default/automations"
            definition = {"title": PRIVATE, "trigger": {"kind": "event", "event": "project.observe"},
                          "steps": [{"id": "read", "action": "project.summary"}],
                          "budget": {"max_tokens": 0, "max_cost_usd": 0, "max_steps": 1,
                                     "timeout_seconds": 15, "max_attempts": 1}}
            with TestClient(create_app(config), headers=auth) as api:
                api.post("/api/automations/kill-switch", json={"enabled": True}).raise_for_status()
                proposal = api.post(path + "/review", json=definition).raise_for_status().json()
                approved = api.post(path, json={"definition": proposal["definition"],
                                               "approval": proposal["approval"]}).raise_for_status().json()
                run = api.post(path + "/" + approved["id"] + "/run",
                               json={"idempotency_key": "observe-once"}).raise_for_status().json()
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    row = api.get(path + "/runs/" + run["id"]).raise_for_status().json()
                    if row["status"] not in ("queued", "running"):
                        break
                    sleep(.03)
                self.assertEqual(row["status"], "completed")
            with closing(Store(Path(root) / "workbench.sqlite3")) as store:
                packet = collect_outcomes(store._db, project="default")
            self.assertNotIn(PRIVATE, json.dumps(packet))
            tracked, = packet["rows"]
            self.assertEqual((tracked["source"], tracked["provenance"], tracked["status"]),
                             ("automation", "deterministic", "completed"))
