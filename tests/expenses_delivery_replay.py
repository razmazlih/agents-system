"""Exercise the CPU-only expense acceptance with scripted local HTTP and Chromium."""

import argparse
import asyncio
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from scripts import accept_expenses as expenses, accept_website as website
from scripts.validation_evidence import revision, write_receipt
from tests.website_delivery_replay import ReviewedStaticSandbox, listening


MODEL = "relay-scripted-expenses"
HTML = """<!doctype html>
<html lang="he" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>הוצאות</title><link rel="stylesheet" href="styles.css">
<main><h1>הוצאות</h1>
<label>תיאור <input id="description"></label>
<label>סכום <input id="amount" type="number" step="0.01"></label>
<button id="save" type="button">שמירה</button>
<p>סכום כולל <output id="total"></output></p>
<ul id="expenses"></ul></main><script src="app.js"></script></html>
"""
CSS = """body { font: 1rem system-ui; margin: 1rem; }
main { max-width: 40rem; margin: auto; }
label { display: block; padding: 0.3rem 0; }
input, button { max-width: 100%; font: inherit; }
li button { margin-inline-start: 0.35rem; }
"""
JS = """const get = id => document.getElementById(id);
const storage = 'relay-expenses-demo';
let expenses = [];
let selected = -1;
try { expenses = JSON.parse(localStorage.getItem(storage)) || []; } catch {}
function render() {
  const rows = get('expenses');
  rows.replaceChildren();
  for (const [index, entry] of expenses.entries()) {
    const row = document.createElement('li');
    row.textContent = entry.description + ' ' + (entry.cents / 100).toFixed(2);
    for (const [kind, label, action] of [
      ['edit', 'עריכה', () => {
        selected = index;
        get('description').value = entry.description;
        get('amount').value = (entry.cents / 100).toFixed(2);
      }],
      ['delete', 'מחיקה', () => { expenses.splice(index, 1); selected = -1; save(); }]
    ]) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = kind;
      button.textContent = label;
      button.onclick = action;
      row.append(button);
    }
    rows.append(row);
  }
  const sum = expenses.reduce((total, entry) => total + entry.cents, 0);
  get('total').textContent = (sum / 100).toFixed(2);
}
function save() {
  try { localStorage.setItem(storage, JSON.stringify(expenses)); } catch {}
  get('description').value = '';
  get('amount').value = '';
  render();
}
get('save').onclick = () => {
  const description = get('description').value.trim();
  const cents = Math.round(get('amount').valueAsNumber * 100);
  if (!description || !Number.isSafeInteger(cents) || cents <= 0) return;
  const entry = {description, cents};
  if (selected < 0) expenses.push(entry);
  else expenses[selected] = entry;
  selected = -1;
  save();
};
render();
"""
BUILD = {"index.html": HTML, "styles.css": CSS, "app.js": JS}
BROKEN = {**BUILD, "app.js": JS.replace("(sum / 100)", "(sum / 50)")}
SEARCH = {
    **BUILD,
    "index.html": HTML.replace('<ul id="expenses">', '<label>חיפוש <input id="search"></label>\n<ul id="expenses">'),
    "app.js": JS.replace("    const row =", """    const query = get('search').value.trim().toLowerCase();
    if (!entry.description.toLowerCase().includes(query)) continue;
    const row =""").replace("\nrender();", "\nget('search').oninput = render;\nrender();"),
}


class ExpensesSandbox(ReviewedStaticSandbox):
    def validate_files(self, files):
        website.need(any(files == {name: text.encode() for name, text in source.items()}
                         for source in (BUILD, BROKEN, SEARCH)), "unreviewed_expenses_fixture_bytes")


def answer(messages, responses):
    system = messages[0]["content"]
    request = json.loads(messages[-1]["content"])
    if system.startswith("Software delivery intent"):
        current_turn = request["request"]
        follow_up = current_turn.startswith(expenses.FOLLOW_UP.splitlines()[0])
        website.need(follow_up or current_turn.startswith(expenses.BUILD.splitlines()[0]),
                     "unexpected_expense_classification_request")
        if follow_up:
            website.need(request["current_artifact_kind"] == "engineering", "missing_expense_artifact_in_context")
        responses.append("intent")
        return {"intent": "edit" if follow_up else "build", "target": "current" if follow_up else "source"}
    follow_up = request["requirements"] == expenses.FOLLOW_UP
    website.need(follow_up or request["requirements"] == expenses.BUILD, "unexpected_expense_requirements")
    if "browser_test_date" in request:
        responses.append("design_search" if follow_up else "design_build")
        source = ["index.html", "app.js"] if follow_up else list(BUILD)
        existing = {row["path"] for row in request["workspace"]["files"]}
        website.need(existing == (set(BUILD) if follow_up else set()), "unexpected_previous_expense_source")
        actions = [
            expenses.fill("#description", "Fixture"), expenses.fill("#amount", "8.25"), expenses.click("#save"),
            expenses.exact("#total", "8.25"),
        ]
        if follow_up:
            actions += [expenses.fill("#search", "FIX"),
                        {"type": "expect_text", "selector": "#expenses > :only-child", "text": "Fixture"}]
        return {"summary": "הוצאות", "design": "Static local expense project.", "steps": ["Implement the expense controls."],
                "browser": {"server": "static", "entry": ".", "actions": actions}, "source_files": source}
    if request.get("failure_evidence"):
        responses.append("repair_total")
        evidence = request["failure_evidence"]
        evidence = json.loads(evidence) if isinstance(evidence, str) else evidence
        website.need(not follow_up and any(
            item["action"]["selector"] == "#total" and item["observed_text"] == "16.50"
            for item in evidence.get("failed_actions", [])
        ), "missing_expense_calculation_failure_evidence")
        edits = {"app.js": BUILD["app.js"]}
    elif follow_up:
        responses.append("edit_search")
        edits = {name: text for name, text in SEARCH.items() if text != BUILD[name]}
    else:
        responses.append("generate_broken")
        edits = BROKEN
    return {"edits": [{"path": path, "content": text} for path, text in edits.items()]}


def provenance(run, events, model):
    calls = [row["detail"] for row in events if row["kind"] == "model.call"]
    website.need(calls and all(row["provider"] == "local" and row["model"] == model for row in calls),
                 "missing_local_fixture_transport_calls")
    checks = [row["detail"]["ok"] for row in events if row["kind"] == "engineering.checked"]
    return {"model_calls": len(calls), "broker_checks": checks}


async def replay(chromium, report):
    responses = report["scripted_responses"] = []

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            try:
                website.need(self.path == "/v1/chat/completions", "unexpected_fixture_provider_path")
                size = int(self.headers.get("Content-Length", "0"))
                website.need(0 < size <= 100_000, "unexpected_fixture_request_size")
                payload = json.loads(self.rfile.read(size))
                result = answer(payload["messages"], responses)
                output_tokens = 20 if responses[-1] == "intent" else 100
                response = {
                    "model": MODEL, "choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 150, "completion_tokens": output_tokens},
                }
                body = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (KeyError, ValueError, IndexError, TypeError) as exc:
                responses.append("provider_error:" + str(exc))
                self.send_error(400)

    with TemporaryDirectory(prefix="relay-expenses-", dir="/tmp") as root, listening(Fixture) as origin:
        settings = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": MODEL, "MODEL_LOCAL_URL": origin + "/v1",
                    "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1", "TASK_TIMEOUT_SECONDS": "90", "TASK_TOKENS": "36000"}
        sandbox = ExpensesSandbox("expenses", chromium)
        await expenses.attempt(Path(root), sandbox, settings, MODEL, report, provenance=provenance, run_seconds=100)
        website.need([turn["broker_checks"] for turn in report["turns"]] == [[False, True], [True]],
                     "expense_repair_history")
        try:
            await asyncio.to_thread(expenses.grade, sandbox, {name: text.encode() for name, text in BROKEN.items()},
                                    expenses.challenge())
        except website.Failed as exc:
            website.need(str(exc) == "expense_browser_behavior_failed", "invalid_expense_negative_control")
            report["bad_archive_rejected"] = True
        else:
            raise website.Failed("invalid_expense_archive_passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", default="chromium")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    chromium = shutil.which(args.chromium)
    if not chromium:
        parser.error("Install Chromium or specify its executable")
    sha, dirty = revision()
    report = {"commit_sha": sha, "dirty": dirty, "status": "FAILED",
              "provider": "scripted HTTP", "browser": "Chromium against reviewed fixture bytes"}
    try:
        asyncio.run(replay(chromium, report))
        report["status"] = "VERIFIED"
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        report["reason"] = str(exc)
    write_receipt(args.output, report)
    print(report["status"], report.get("reason", args.output))
    return int(report["status"] != "VERIFIED")


if __name__ == "__main__":
    raise SystemExit(main())
