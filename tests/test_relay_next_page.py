"""Page acceptance through real authenticated endpoints and scripted browser transport."""

import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from execution.protocol import digest, fingerprint
from models import Gateway
from scripts import relay_next_page as page, relay_next_restore, system_archive
from scripts.accept_development import ObservedDelivery, services
from scripts.accept_repository_model import CriterionFailed, action, observe_run


PROJECT = "/api/projects/default"
def sensor(title, factor):
    return {"index.html": f"""<!doctype html>
<h1>{title}</h1><label>Offset <input id="offset" type="number"></label>
<label>Fence <input id="fence" type="number" value="5"></label>
<button id="measure">Measure</button><output id="signal">2</output>
<script>
const offset = document.querySelector("#offset");
document.querySelector("#measure").onclick = () => {{
    document.querySelector("#signal").textContent = Number(offset.value) + {factor};
}};
</script>
"""}


IMPORTED = sensor("Imported sensor", 4)
SAVED = sensor("Saved sensor", 15)
OLDER = sensor("Archive sensor", 7)
PREVIEW = ("On the preview page index.html, set #offset to 8, "
           "leave #fence unchanged, click #measure once, and report the number shown in #signal.")
IMPORT = PREVIEW.replace("preview page", "imported page")
CLARIFICATION = IMPORT.replace("set #offset to", "set the field to")
QUESTION = "Which field should I change? Give its exact label or ID, along with any missing button or result details."


class BrowserFixture:
    """A scripted browser adapter. No fixture page JavaScript executes on the host."""

    def __init__(self):
        self.actions = []

    def run(self, files, argv, **options):
        if argv[0] != "browser":
            raise AssertionError("Unexpected sandbox operation")
        exam = json.loads(argv[1])
        views = []
        for width in exam["viewports"]:
            checks = [{"type": "http_status", "passed": True}]
            for step in exam["actions"]:
                kind = step["type"]
                check = {"type": kind, "passed": True}
                if kind == "fill_click_read_number":
                    saved = files == {path: text.encode() for path, text in SAVED.items()}
                    after = "23" if saved else "12"
                    self.actions.append((saved, step["text"]))
                    if step.get("expected") is not None:
                        raise AssertionError("Protected answer passed into Relay's action")
                    check["observation"] = {
                        "before": "2", "after": after, "unchanged_before": "5", "unchanged_after": "5",
                    }
                elif kind == "expect_text":
                    check["passed"] = step["text"].encode() in files["index.html"]
                else:
                    raise AssertionError(f"Unexpected browser action: {kind}")
                checks.append(check)
            if exam["require_responsive"]:
                checks.append({"type": "responsive", "passed": True})
            views.append({"width": width, "height": 800, "document_width": width, "status": 200, "checks": checks})
        return SimpleNamespace(exit_code=0, stdout=json.dumps({
            "passed": True, "error": None, "screenshot": True, "isolated_backend": False, "viewports": views,
        }), duration_ms=1, artifacts={"preview.png": b"\x89PNG\r\n\x1a\nscripted"})


def case(prompts, steps, *, files=None, saved=None):
    files = IMPORTED if files is None else files
    saved = saved or {}
    state, check = page.validate({
        "state_sha256": page.state_digest(fingerprint({path: content.encode() for path, content in files.items()}), saved),
        **({"import_files": files} if files else {}),
        **({"saved": saved} if saved else {}),
    }, {"steps": steps})
    return SimpleNamespace(prompts=prompts, state=state, check=check)


def row():
    return {"turns": []}


def interaction(target, *, after="12", revision=None, selector="#offset"):
    return {"kind": "interact", "target": target, "before": "2", "after": after, "unchanged": "5",
            "operation": {"selector": selector, "unchanged_selector": "#fence",
                          "control_selector": "#measure", "result_selector": "#signal", "text": "8"},
            **({"revision": revision} if revision else {})}


class RelayNextPageTests(unittest.IsolatedAsyncioTestCase):
    async def test_import_and_clarification_use_normal_chat_with_unchanged_source(self):
        sandbox = BrowserFixture()
        fixture = case((IMPORT, CLARIFICATION),
                       [interaction("import"), {"kind": "clarify", "answers": [QUESTION]}])
        report = row()
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
                checks = await page.exercise(client, sandbox, publication, PROJECT, fixture, None, report, 1)
                self.assertEqual(publication.publish_count, 0)
        self.assertEqual(checks, 3)
        self.assertEqual(sandbox.actions, [(False, "8")])
        self.assertTrue(report["page_states_preserved"])
        self.assertEqual(report["preflight"]["observed_state_sha256"], fixture.state["state_sha256"])

    async def test_source_mismatch_fails_before_any_conversation_dispatch(self):
        sandbox = BrowserFixture()
        fixture = case((IMPORT,), [interaction("import")])
        report = row()
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
                await action(client, "files.import", {"files": SAVED}, approved=True, scope=PROJECT)
                with self.assertRaisesRegex(CriterionFailed, "page_starting_state_mismatch"):
                    await page.exercise(client, sandbox, publication, PROJECT, fixture, None, report, 1)
                index = (await client.get(PROJECT + "/conversations")).raise_for_status().json()
                self.assertEqual(index, [])
        self.assertEqual(report["turns"], [])
        self.assertEqual(report["preflight"]["status"], "FAILED")

    async def test_wrong_result_is_rejected_despite_real_scoped_broker_dispatch(self):
        sandbox = BrowserFixture()
        fixture = case((IMPORT,), [interaction("import", after="47")])
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
                with self.assertRaisesRegex(CriterionFailed, "page_observation_wrong"):
                    await page.exercise(client, sandbox, publication, PROJECT, fixture, None, row(), 1)
        self.assertEqual(sandbox.actions, [(False, "8")])

    async def test_matching_numeric_output_cannot_hide_wrong_controls(self):
        sandbox = BrowserFixture()
        fixture = case((IMPORT,), [interaction("import", selector="#another-field")])
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
                with self.assertRaisesRegex(CriterionFailed, "page_selection_unconfirmed"):
                    await page.exercise(client, sandbox, publication, PROJECT, fixture, None, row(), 1)
        self.assertEqual(sandbox.actions, [(False, "8")])

    async def test_saved_page_is_retained_by_normal_delivery_and_selected_over_import(self):
        def send(request):
            payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
            latest = "Saved sensor" in payload.get("requirements", "")
            title, sources = ("Saved sensor", SAVED) if latest else ("Archive sensor", OLDER)
            if "browser_test_date" in payload:
                result = {"summary": "Sensor", "design": f"Show the {title} heading.",
                          "steps": ["Create HTML."], "source_files": ["index.html"],
                          "browser": {"actions": [{"type": "expect_text", "selector": "h1", "text": title}]}}
            else:
                result = {"edits": [{"path": "index.html", "content": sources["index.html"]}]}
            return httpx.Response(200, json={"model": "fixture:local",
                                             "choices": [{"message": {"content": json.dumps(result)},
                                                          "finish_reason": "stop"}],
                                             "usage": {"prompt_tokens": 120, "completion_tokens": 30}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture:local"},
                                   transport=httpx.MockTransport(send))
        sandbox = BrowserFixture()
        root = Path(self.enterContext(TemporaryDirectory(dir="/tmp"))).resolve()
        original = root / "original"
        original.mkdir(mode=0o700)
        for component in ("state", "broker"):
            (original / component).mkdir(mode=0o700)
        self.enterContext(patch("backend.app.Gateway.from_env", return_value=gateway))
        if sys.platform != "linux":
            self.enterContext(patch.object(system_archive, "HOST_PLATFORM", "linux"))
            self.enterContext(patch("scripts.system_archive.open", side_effect=lambda *_:
                                    io.BytesIO(b"11 5 8:1 / / rw - ext4 /dev/device rw\n")))
        async with services(original, sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
            base = PROJECT + "/conversations"
            conversation = (await client.post(base, json={"title": "Approved saved fixture"})).raise_for_status().json()["id"]
            revisions = []
            for title, files in (("Archive sensor", OLDER), ("Saved sensor", SAVED)):
                submitted = await client.post(f"{base}/{conversation}/messages", json={
                    "mode": "engineering", "prompt": f"Build a static page from index.html that shows {title}."})
                run_id = submitted.raise_for_status().json()["id"]
                previous_run, _ = await observe_run(client, f"{base}/{conversation}/runs/{run_id}", timeout=10)
                self.assertEqual(previous_run["status"], "completed", previous_run.get("error"))
                delivery = previous_run["result"]["delivery"]
                revisions.append({"run_id": run_id, "revision": delivery["revision"],
                                  "source_sha256": delivery["source_sha256"], "archive_sha256": delivery["sha256"]})
                actual = await page._download_manifest(delivery, publication.last_url)
                self.assertEqual(actual, {path: digest(content.encode()) for path, content in files.items()})
            saved = {"conversation_id": conversation, "revisions": revisions}
        bundles = root / "bundles"
        bundles.mkdir(mode=0o700)
        fixture_path = bundles / "sensor-snapshot"
        pin = system_archive.backup(original / "state", original / "broker", fixture_path)["manifest_sha256"]
        fresh = root / "fresh"
        fresh.mkdir(mode=0o700)
        restored = relay_next_restore.restore({"id": "sensor-snapshot", "format": "system", "project": "default",
                                               "sha256": pin}, bundles, fresh)
        async with services(restored, sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
            fixture = case((PREVIEW, IMPORT), [interaction("preview", after="23", revision=delivery["revision"]),
                                                interaction("import")], saved=saved)
            report = row()
            self.assertEqual(await page.exercise(client, sandbox, publication, PROJECT, fixture, None, report, 1), 3)
            self.assertEqual(sandbox.actions, [(True, "8"), (False, "8")])
            self.assertEqual(publication.publish_count, 0)
            self.assertTrue(report["page_states_preserved"])
            self.assertEqual(report["preflight"]["observed_state_sha256"], fixture.state["state_sha256"])
            bad = case((PREVIEW,), [interaction("preview", after="23", revision=revisions[0]["revision"])], saved=saved)
            # A historical ID that cannot be selected must stop before submitting the task turn.
            rejected = row()
            with self.assertRaisesRegex(CriterionFailed, "page_selection_unsupported_before_dispatch"):
                await page.exercise(client, sandbox, publication, PROJECT, bad, None, rejected, 1)
            self.assertEqual(rejected["turns"], [])
            self.assertEqual(rejected["preflight"]["status"], "FAILED")

    async def test_missing_saved_page_fails_before_dispatch(self):
        saved = {"conversation_id": "1" * 32, "revisions": [{"run_id": "2" * 32, "revision": "3" * 32,
                                                             "source_sha256": "4" * 64, "archive_sha256": "5" * 64}]}
        fixture = case((PREVIEW,), [interaction("preview")], files={}, saved=saved)
        sandbox, report = BrowserFixture(), row()
        with TemporaryDirectory(dir="/tmp") as root:
            async with services(Path(root), sandbox, broker_factory=page.ObservedPageBroker) as (client, publication):
                with self.assertRaisesRegex(CriterionFailed, "page_preflight_unavailable"):
                    await page.exercise(client, sandbox, publication, PROJECT, fixture, None, report, 1)
                self.assertEqual((await client.get(PROJECT + "/conversations")).json(), [])
        self.assertEqual(report["turns"], [])

    async def test_separate_download_requires_exact_issued_zip_and_manifest(self):
        publication = ObservedDelivery()
        try:
            old = publication.publish("default", {"index.html": b"Original"})
            files = {"examples/result.txt": b"Separate demonstration"}
            fresh = publication.publish("default", files, entry=None)
            artifact = {**fresh, "source_sha256": fingerprint(files)}
            observed = await page._download_manifest(artifact, publication.last_url)
            self.assertEqual(observed, {name: digest(data) for name, data in files.items()})
            self.assertNotEqual(artifact["sha256"], old["sha256"])
            with self.assertRaisesRegex(CriterionFailed, "unobserved_page_download"):
                await page._download_manifest(artifact, old["download_url"])
            with self.assertRaisesRegex(CriterionFailed, "page_download_archive_mismatch"):
                await page._download_manifest({**artifact, "sha256": "0" * 64}, publication.last_url)
            with self.assertRaisesRegex(CriterionFailed, "page_download_source_mismatch"):
                await page._download_manifest({**artifact, "source_sha256": "0" * 64}, publication.last_url)
        finally:
            publication.close()

    def test_clarification_cannot_pass_with_mutation_or_guard_observation(self):
        success = {"status": "completed", "strategy": "local_page", "result": {"answer": QUESTION}}
        step = {"kind": "clarify", "answers": (QUESTION.casefold(),)}
        page._clarification(success, [], [{"operation": "browser.check", "typed": True,
                                          "guard": "selector_ambiguous"}], False, step)
        for calls, published in [
            ([{"operation": "files.write"}], False),
            ([{"operation": "browser.check", "typed": True, "guard": "selector_ambiguous",
               "observation": {"before": "1", "after": "2"}}], False),
            ([], True),
        ]:
            with self.subTest(calls=calls, published=published):
                with self.assertRaisesRegex(CriterionFailed, "page_clarification_changed_state"):
                    page._clarification(success, [], calls, published, step)
