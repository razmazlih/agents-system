"""Keep mixed and private turns out of direct public searches and check custom provider review."""

from urllib.parse import parse_qs, urlsplit
from unittest import TestCase

from integrations.net import HTTPResponse
from integrations.research_plan import refinement, refinement_scope
from tests import test_research_traversal as fixture


class ChatResearchPrivacyTests(TestCase):
    call = fixture.ResearchTraversalTests.call
    send = fixture.ResearchTraversalTests.send
    direct = fixture.ResearchTraversalTests.direct

    def setUp(self):
        fixture.ResearchTraversalTests.setUp(self)
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True, "follow_links": True,
                   "adaptive_research": True, "secondary_search": True})
        self.reads = []
        self.source = "https://museum.example.org/opening-hours"

        async def read(method, url, *, allowed_hosts, headers, body, **options):
            self.reads.append(url)
            host = urlsplit(url).hostname
            self.assertEqual((method, tuple(allowed_hosts), set(headers), body), ("GET", (host,), {"Accept"}, None))
            if host == "mwmbl.org" and urlsplit(url).path == "/api/v1/search/":
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            if host == "html.duckduckgo.com":
                response = f'<a class="result__a" href="{self.source}">Published opening hours</a>'
            else:
                self.assertEqual(url, self.source)
                response = "<p>The museum opens at 10:00 on Tuesday.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, response.encode(), url)

        self.transport.request = read

    def fresh_run(self, prompt):
        conversation = self.call("POST", "/conversations", {"title": "Scoped public inquiry"}, status=201)
        self.chat = "/conversations/" + conversation["id"]
        return self.call("GET", self.send(prompt))

    def assert_local(self, run, question):
        self.assertEqual((run["status"], run["error"]["code"]), ("failed", "research_public_question_required"))
        self.assertTrue(run["plan"]["individual_query_review"])
        self.assertEqual(run["plan"]["public_subquestion"], question)
        self.assertFalse({"approval", "web_search"} & run["plan"].keys())
        self.assertEqual(self.call("GET", "/integrations")["approvals"], [])
        self.call("POST", "/integrations/approvals/" + run["id"] + "/decision", {"approve": True}, status=404)
        self.assertEqual(self.reads, [])

    def test_personal_narrative_stays_local_and_only_a_separate_public_turn_is_sent(self):
        examples = (
            ("אני בעל חשבון בנק בסניף ארגמן.", "מהן שעות הפתיחה העדכניות של מוזיאון תל אביב לאמנות?"),
            ("I booked a trip to Copperwick last week.", "What are the current opening hours of Cedar Observatory?"),
        )
        for narrative, question in examples:
            with self.subTest(narrative=narrative):
                self.reads.clear()
                run = self.fresh_run(narrative + " " + question)
                self.assert_local(run, question)
                follow = self.call("GET", self.send("What about Sundays?"))
                self.assertNotEqual((follow.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
                search = self.direct(question)["plan"]["web_search"]
                self.assertNotIn(narrative, str(search))
                self.assertEqual(len(self.reads), 4, self.reads)
                secondary = urlsplit(self.reads[3])
                self.assertEqual(secondary.hostname, "mwmbl.org")
                secondary_query, = parse_qs(secondary.query)["s"]
                self.assertIn(f"Mwmbl search query: {secondary_query}", search["destinations"])
                self.assertNotIn(narrative, secondary_query)
                variant = refinement(question, adaptive=True)
                self.assertIn(refinement_scope(variant), search["destinations"])
                second_search = urlsplit(self.reads[2])
                self.assertEqual(second_search.hostname, "html.duckduckgo.com")
                self.assertEqual(parse_qs(second_search.query), {"q": [variant]})
                first = urlsplit(self.reads[0])
                self.assertEqual(first.hostname, "html.duckduckgo.com")
                self.assertEqual(parse_qs(first.query), {"q": [question]})
                self.assertEqual(self.reads[1], self.source)
                self.assertNotIn(narrative, str(self.reads))

    def test_private_unresolved_opted_out_and_secret_prompts_never_enter_research(self):
        for text in (
            "I booked a trip to Copperwick. What are the current prices there?",
            "הזמנתי טיסה עם עצירה בארגמן. מה המחיר הנוכחי שם?",
            "מה התעריף העדכני של כרטיס הטיסה שהזמנתי?",
            "מה המחיר העדכני להחלפת כרטיס שאיבדתי בסניף ארגמן?",
            "מה המחיר העדכני של הכרטיס בחשבוני בסניף ארגמן?",
            "What is the current rate for the flight I reserved yesterday?",
            "Please do not search the web. What are the current opening hours of Cedar Observatory?",
            "בלי חיפוש באינטרנט. מהן שעות הפתיחה העדכניות של מוזיאון תל אביב לאמנות?",
            "API_KEY=synthetic-placeholder. What are the current opening hours of Cedar Observatory?",
            "Contact fixture@example.org. What are the current opening hours of Cedar Observatory?",
            "Read https://localhost/protected. What are the current opening hours of Cedar Observatory?",
        ):
            with self.subTest(prompt=text):
                self.reads.clear()
                run = self.fresh_run(text)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
                approvals = self.call("GET", "/integrations")["approvals"]
                self.assertNotIn(run["id"], {item["id"] for item in approvals})

    def test_only_custom_provider_can_review_a_separable_question_without_the_background(self):
        self.call("POST", "/integrations", {"id": "custom", "kind": "web", "config": {
            "search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True}}, status=201)
        self.call("POST", "/integrations/custom/state", {"enabled": True})
        for background, question in (
            ("I booked a tour last month; ", "Does Northport Ferries still accept bicycles on Sundays?"),
            ("הזמנתי כרטיס בשבוע שעבר — ", "באילו ימים רכבת הצפון פועלת כעת?"),
            ("The printed timetable is outdated: ", "Which departure from Cedar Observatory runs tomorrow?"),
        ):
            with self.subTest(question=question):
                self.reads.clear()
                run = self.fresh_run(background + question)
                review = run["plan"]["approval"]
                self.assertTrue(run["plan"]["individual_query_review"])
                self.assertEqual(review["arguments"]["query"], question)
                self.assertEqual(self.reads, [])
                self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
                self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True}, status=409)
                finished = self.call("GET", self.chat + "/runs/" + run["id"])
                self.assertEqual(finished["result"]["research"]["request_coverage"], "partial")
                count = len(self.reads)
                follow = self.call("GET", self.send("What about Sundays?"))
                self.assertNotEqual((follow.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(len(self.reads), count)
                self.assertEqual(parse_qs(urlsplit(self.reads[0]).query)["q"], [question])
                self.assertNotIn(background.strip(), str(self.reads))

    def test_minimization_preserves_scope_and_never_exposes_a_private_reference(self):
        for text in (
            "I booked a tour. What are the current opening hours of Cedar Observatory? Exclude holidays.",
            "I bought a timetable. When does Cedar Observatory open today? When does Cedar Observatory close today?",
            "I bought a timetable for Saturdays only. What are the current opening hours of Cedar Observatory?",
            "הזמנתי כרטיס אתמול — באילו ימים הרכבת מגיעה לשם כעת?",
            "I bought a timetable; could you check the current opening hours there?",
        ):
            with self.subTest(prompt=text):
                self.reads.clear()
                run = self.fresh_run(text)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
