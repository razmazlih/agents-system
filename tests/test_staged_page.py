"""A fresh browser build uses full files without granting additional tools."""
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from agents import AgentRegistry
from models import RunBudget
from orchestration.engineering import EngineeringRun, EngineeringPlan
from orchestration.reports import EngineeringProposalRejected


class StagedPageTests(IsolatedAsyncioTestCase):
    async def build(self, cutoffs):
        self.saved, self.calls, self.events = [], [], []
        self.checkpoints = []

        async def generate(**kwargs):
            data = json.loads(kwargs["prompt"])
            self.calls.append(data.get("target_file"))
            text = {
                "index.html": '<html><link href="app.css"><input id="x"><button id="save">Store</button>'
                              '<output id="result"></output><script src="app.js"></script></html>',
                "app.js": "save.onclick = () => result.textContent = x.value",
                "app.css": "body {margin:0}",
                None: json.dumps({"design": "Store the value", "browser": {"actions": [
                    ["fill", "#x", "dawn"], ["click_expect_change", "#save", "#result", "dawn"]]}}),
            }[self.calls[-1]]
            truncated = len(self.calls) <= cutoffs
            return SimpleNamespace(text="partial" if truncated else text, truncated=truncated,
                                   model="fixture", provider="local", simulated=False,
                                   input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        async def dispatch(project, operation, args):
            self.assertEqual(operation, "engineering.explore")
            self.assertEqual(args["action"]["name"], "inspect")
            self.saved.append(args["edits"])
            return {"base": "b"*64, "action": "inspect", "ok": True, "candidate_revision": "a"*64}

        runner = EngineeringRun(SimpleNamespace(call=dispatch), SimpleNamespace(uses_ollama=True, generate=generate),
                                AgentRegistry.load())
        return await runner._work(EngineeringPlan().nodes[1], "Build a website for storing a phrase.",
                                  {"base": "b"*64, "files": []}, {"conversation":"a"*32, "fresh":True},
                                  "local", "run", RunBudget(), lambda k,d: self.events.append((k,d)),
                                  context=[], replies=[], memory=None, state=None, persist=self.checkpoints.append)

    async def test_complete_files_only_cross_the_broker_boundary(self):
        for cutoffs in (0, 1):
            result = await self.build(cutoffs)
            self.assertEqual(self.calls, ["index.html"]*(1+cutoffs)+["app.js", "app.css", None])
            self.assertEqual([len(batch) for batch in self.saved], [1,2,3])
            self.assertTrue(self.checkpoints[0]["staged_page"])
            self.assertNotIn("partial", str(self.saved))
            self.assertEqual(result["contract"]["browser"]["actions"][1]["text"], "dawn")

    async def test_exhausted_source_never_dispatched(self):
        with self.assertRaises(EngineeringProposalRejected):
            await self.build(4)
        self.assertFalse(self.saved)

    def test_replay_target_is_a_single_observed_leaf(self):
        from orchestration.engineering import _dynamic_classes, _scenario_browser_proposal, _scenario_plan_schema
        from orchestration.reports import InvalidReport
        names = _dynamic_classes([{"path": "view.js", "content": """
            label.className = 'city-name'; label.textContent = "never send this";
            row.className = "city-row selected";"""}])
        self.assertEqual(names, [".city-name", ".city-row"])
        shape = _scenario_plan_schema(dynamic_classes=names)
        result = shape["properties"]["scenarios"]["items"]["properties"]["result"]
        self.assertEqual(result["anyOf"][1]["enum"], names)

        def proposal(selector):
            return _scenario_browser_proposal({"design": "Record a city", "scenarios": [
                {"button": "#save", "fields": {"#city": "Lisbon"}, "result": selector, "after": "Lisbon"},
            ]}, dynamic_classes=names)

        self.assertIn(".city-name", str(proposal(".city-name")))
        for selector in [".invented", ".city-name, body", "body", ".city-name div"]:
            with self.assertRaises(InvalidReport):
                proposal(selector)

    async def test_competing_listeners_require_a_new_complete_script(self):
        calls = []
        fixed = "control.onclick = () => update();"
        async def generate(**kwargs):
            calls.append(kwargs["system"])
            text = fixed if len(calls) > 1 else "control.addEventListener('click', save); " + fixed
            return SimpleNamespace(text=text, truncated=False, model="fixture", provider="local",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
        runner = EngineeringRun(None, SimpleNamespace(uses_ollama=True, generate=generate), AgentRegistry.load())
        result = await runner._page_source(EngineeringPlan().nodes[1], {"requirements": "Update a score."},
                                           "app.js", {"index.html": "<button>Score</button>"}, RunBudget(),
                                           lambda *_: None)
        self.assertIn("mixes click listeners", calls[1])
        self.assertEqual(result["content"].strip(), fixed)

    def test_dynamic_value_extraction_excludes_captions_and_unrelated_nodes(self):
        from orchestration.engineering import _value_classes
        markers = _value_classes([{"path": "app.js", "content": """
            title.className = 'item-label'; title.textContent = entry.name;
            help.className = 'button'; help.textContent = 'Read more';
            row.className = 'wrapper'; other.textContent = entry.value;
        """}])
        self.assertEqual(markers, [".item-label"])
