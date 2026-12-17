"""Exercise automatic chat research through the production API and an offline web fixture."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from threading import Event
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, quote, urlsplit

from fastapi.testclient import TestClient

from backend.app import create_app
from models import Gateway
from backend.chat_research import research_source_limit
from integrations import research, sports
from integrations.net import HTTPResponse, NetworkDenied
from integrations.research import _model_claims, _supports_answer
from integrations.research_destinations import LINKED_SOURCE_SCOPE, review_scope
from integrations.research_plan import ResearchLimits
from orchestration.capacity import JobCapacity
from tests.test_integrations import Fixture, WEB
from tests.test_sports_research import schedule


class ChatResearchTests(unittest.TestCase):
    question = "What is the latest count in the brown bird census?"
    named_source = "Check https://en.wikipedia.org/wiki/Bird_census"
    project = "/api/projects/default"

    def setUp(self):
        data = self.enterContext(TemporaryDirectory())
        self.roles = {role: secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        settings = {role + "_TOKEN": token for role, token in self.roles.items()}
        self.web = Fixture()
        self.settings = {**settings, "DATA_DIR": data, "MODEL_PROVIDER": "mock"}
        self.server = self.enterContext(ExitStack())
        self.start_server()
        conversation = self.call("POST", "/conversations", {"title": "Bird counts"}, status=201)
        self.chat = "/conversations/" + conversation["id"]

    def start_server(self):
        app = create_app(self.settings, integration_transport=self.web)
        self.api = self.server.enter_context(TestClient(app))

    def call(self, method, route, body=None, *, role="OPERATOR", status=200, project=None):
        response = self.api.request(method, (project or self.project) + route, json=body,
                                    headers={"Authorization": "Bearer " + self.roles[role]})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def profile(self, enabled=True, *, project=None, config=WEB):
        self.call("POST", "/integrations", {"id": "public-web", "kind": "web", "config": config},
                  project=project, role="ADMIN", status=201)
        if enabled:
            self.call("POST", "/integrations/public-web/state", {"enabled": True}, project=project, role="ADMIN")

    def send(self, text, **fields):
        run = self.call("POST", self.chat + "/messages", {"prompt": text, **fields}, status=202)
        return self.chat + "/runs/" + run["id"]

    def wait_for(self, read, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = read()
            if predicate(state):
                return state
            time.sleep(.02)
        self.fail(f"Chat did not reach expected state. Last response: {state!r}")

    def approvals(self):
        return self.call("GET", "/integrations")["approvals"]

    def direct_search(self, record):
        self.assertEqual(record["status"], "completed", record.get("error"))
        self.assertNotIn("approval", record["plan"])
        search = record["plan"]["web_search"]
        self.assertEqual((search["integration"], search["revision"], search["status"]), ("chat-web", 1, "completed"))
        research_result = record["result"]["research"]
        self.assertEqual(research_result["mode"], "direct")
        self.assertNotIn("approval", research_result)
        self.assertTrue(research_result["note_id"])
        self.assertEqual(self.approvals(), [])
        return search

    def pending(self):
        approvals = self.wait_for(self.approvals, bool)
        self.assertEqual(len(approvals), 1)
        item = approvals[0]
        self.assertEqual((item["capability"], item["status"]), ("research.run", "pending"))
        self.assertEqual(item["arguments"]["query"], self.question)
        self.assertEqual(item["integration"], "public-web")
        self.assertEqual(self.web.calls, [])
        return "/integrations/approvals/" + item["id"] + "/decision"

    def activity(self, run):
        return [event["detail"] for event in self.call("GET", run + "/events")
                if event["kind"] == "research.activity"]

    def test_long_question_stays_local_and_custom_review_keeps_late_conditions(self):
        from orchestration.web_intent import public_search_text
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        question = ("Which public libraries offer Sunday access in Northport as of 2033-09-18? "
                    "Include requirements for visitors attending without a library card. "
                    "Check the building and the reading room separately, including whether an adult "
                    "can request a book on site. Give the dates of the schedule and of the latest "
                    "service notice. Check whether entry requires a prior reservation for Room 19B.")
        self.assertGreater(len(question), 360)
        blocked = self.finished(self.send(question))
        self.assertEqual(blocked["error"]["code"], "research_public_question_required")
        self.assertNotIn("approval", blocked["plan"])
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])
        # An explicitly installed profile retains individual review of the exact shortened scope.
        self.profile(config={"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True})
        path = self.send(question)
        review = self.call("GET", path)["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertEqual(self.web.calls, [])
        self.assertEqual(review["arguments"]["query"], question)
        self.assertIn(public_search_text(question), str(review["destinations"]))
        self.assertIn("19B", public_search_text(question))
        self.assertEqual(review["review_scope"]["queries"][0], public_search_text(question))

        async def search(method, url, **kwargs):
            parts = urlsplit(url)
            self.assertEqual((method, parts.hostname), ("GET", "html.duckduckgo.com"))
            self.assertEqual(parse_qs(parts.query)["q"], [review["review_scope"]["queries"][0]])
            return HTTPResponse(202, {"content-type": "text/html"}, b"", url)

        with patch.object(self.web, "request", side_effect=search) as sent:
            self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True}, role="ADMIN")
            result = self.finished(path)
        self.assertEqual(result["status"], "completed", result.get("error"))
        sent.assert_awaited_once()

    def test_planned_article_title_never_replaces_the_primary_query(self):
        from integrations.secondary_discovery import query_scope, search_query, wiki_query_scope

        question = "Look up who starred in The Crown season 3?"
        subject = "The Crown"
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True, "adaptive_research": True,
                   "secondary_search": True, "public_index": True}, role="ADMIN")
        calls = []

        async def plan(query, *args, select_subject, **kwargs):
            self.assertEqual(query, question)
            select_subject(subject)
            return 3

        async def read(method, url, **kwargs):
            parts = urlsplit(url)
            params = parse_qs(parts.query)
            self.assertEqual(method, "GET")
            if parts.hostname == "html.duckduckgo.com":
                calls.append(("primary", params["q"][0]))
                return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
            if parts.hostname == "mwmbl.org":
                calls.append(("secondary", params["s"][0]))
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            if parts.hostname == "en.wikipedia.org":
                calls.append(("article", params["srsearch"][0]))
                return HTTPResponse(200, {"content-type": "application/json"}, b'{"query":{"search":[]}}', url)
            self.fail(f"Unexpected research destination {parts.hostname}")

        with (patch("backend.chat_research.research_source_limit", side_effect=plan) as planned,
              patch.object(self.web, "request", side_effect=read)):
            result = self.finished(self.send(question))
        planned.assert_awaited_once()
        search = self.direct_search(result)
        secondary = search_query(question)
        self.assertIn(query_scope(secondary), search["destinations"])
        self.assertIn(wiki_query_scope(subject), search["destinations"])
        self.assertEqual(calls, [("primary", question), ("secondary", secondary), ("article", subject)])

    def test_complex_question_can_read_more_than_three_result_pages_directly(self):
        question = ("Check online for current Cedar ferry prices, travel times and accessibility "
                    "for visitors traveling between Northport and Harbor Point.")
        urls = [f"https://publisher-{index}.example/ferries" for index in range(8)]
        fetched = []

        async def read(method, url, **kwargs):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Cedar ferry guide</a>' for href in urls)
            else:
                if urlsplit(url).hostname == "en.wikipedia.org":
                    return HTTPResponse(200, {"content-type": "application/json"}, b'{"query":{"search":[]}}', url)
                if urlsplit(url).hostname == "mwmbl.org":
                    return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
                self.assertIn(url, urls)
                fetched.append(url)
                body = "<p>An unrelated archive of pottery exhibitions.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        with patch.object(self.web, "request", read):
            result = self.finished(self.send(question))
        search = self.direct_search(result)
        self.assertGreater(search["arguments"]["limit"], 3)
        self.assertIn("GET up to 16 public HTTPS URLs from search results", search["destinations"])
        self.assertIn(LINKED_SOURCE_SCOPE, search["destinations"])
        scope = review_scope(search["arguments"], search["destinations"])
        self.assertEqual(scope["pages"], 16)
        self.assertIn("html.duckduckgo.com", scope["hosts"])
        self.assertEqual(scope["other"], [])
        self.assertGreater(len(set(fetched)), 3)
        transcript = self.call("GET", self.chat)
        saved = next(run for run in transcript["runs"] if run["id"] == result["id"])
        self.assertEqual(saved.get("web_sources", []), [])
        self.assertNotIn("pottery", transcript["messages"][-1]["content"])
        self.assertEqual(len(fetched), len(urls))

    def test_operator_can_grant_and_revoke_adaptive_discovery_for_compound_queries(self):
        policy = "/integrations/chat-search/policy"
        question = ("Check online for current Cedar ferry prices, travel times and accessibility "
                    "for visitors traveling between Northport and Harbor Point.")
        urls = [f"https://publisher-{n}.example/ferry" for n in range(18)]
        fetched = []
        secondary_searches_at = []

        async def read(method, url, **kwargs):
            host = urlsplit(url).hostname
            if host == "mwmbl.org":
                secondary_searches_at.append(len(fetched))
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            if host == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Ferry archive</a>' for href in urls)
            else:
                self.assertIn(url, urls)
                fetched.append(url)
                body = "Archived map of local pottery exhibitions."
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        self.call("POST", policy, {"enabled": True, "adaptive_research": True}, status=403)
        self.call("POST", policy, {"enabled": True, "adaptive_research": True, "secondary_search": True}, role="ADMIN")
        with patch.object(self.web, "request", read):
            result = self.finished(self.send(question))
            self.assertEqual(result["status"], "completed", result.get("error"))
            self.assertEqual(fetched, urls[:16])
            self.assertEqual(secondary_searches_at, [12])
            self.assertEqual(result["result"]["research"]["trace"]["stop_reason"], "page_budget")
            count = len(fetched)
            self.call("POST", policy, {"enabled": True, "adaptive_research": False}, role="ADMIN")
            limited = self.finished(self.send(question))
            search = self.direct_search(limited)
            self.assertEqual(search["arguments"]["limit"], 3)
            self.assertLessEqual(limited["result"]["research"]["trace"]["page_reads"], 3)
            self.assertLessEqual(len(fetched) - count, 3)
            self.assertEqual(secondary_searches_at, [12])

    def test_standing_grant_continues_to_an_independent_publisher_after_ten_reads(self):
        urls = [f"https://publisher-{index}.example/lake" for index in range(16)]
        fetched = []
        day = datetime.now(timezone.utc).date().isoformat()

        async def read(method, url, **kwargs):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Lake-81 price</a>' for href in urls)
            else:
                self.assertIn(url, urls)
                fetched.append(url)
                body = (f"As of {day}, Lake-81 costs USD 26." if url != urls[11]
                        else f"Ticket office records show Lake-81 costs USD 26 as of {day}.")
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "adaptive_research": True}, role="ADMIN")
        self.assertEqual(self.call("GET", "/integrations")["features"]["research_pages"], 16)
        with patch.object(self.web, "request", read):
            result = self.finished(self.send('What is the price of "Lake-81" today?'))
        self.assertEqual(fetched, urls[:12])
        ledger = result["result"]["research"]["assessment"]
        self.assertEqual(ledger["status"], "supported", ledger)
        self.direct_search(result)
        self.assertEqual(self.call("GET", self.send(self.named_source))["plan"]["approval"]["status"], "pending")

    def test_pasted_source_grant_reads_all_literal_public_urls_without_a_search(self):
        policy = "/integrations/chat-search/policy"
        settings = {"enabled": True, "pasted_sources": True}
        self.call("POST", policy, settings, status=403)
        self.call("POST", policy, settings, role="ADMIN")
        self.server.close()
        self.start_server()
        self.assertTrue(self.call("GET", "/integrations")["features"]["pasted_sources"])
        sources = [f"https://publisher-{i}.example/atlas" for i in range(16)]
        reads = []

        async def read(method, url, *, headers, body, **kwargs):
            self.assertEqual((method, set(headers), body), ("GET", {"Accept"}, None))
            self.assertIn(url, sources)
            reads.append(url)
            return HTTPResponse(200, {"content-type": "text/html"}, b"<p>Atlas annual public report.</p>", url)

        with patch.object(self.web, "request", read):
            result = self.finished(self.send("Summarize " + " ".join(sources)))
            self.assertEqual(reads, sources)
            self.assertEqual(self.direct_search(result)["arguments"]["sources"], sources)
            self.assertEqual([item["id"] for item in result["result"]["sources"]][-1], "S16")
            for url in ("https://localhost/atlas", "https://publisher-0.example/atlas?token=synthetic"):
                blocked = self.finished(self.send("Summarize " + url))
                self.assertNotEqual(blocked.get("strategy"), "research")
            self.assertEqual(reads, sources)
            self.call("POST", policy, {"enabled": True}, role="ADMIN")
            receipt = self.call("GET", self.send(self.named_source))["plan"]["approval"]
            self.assertEqual(receipt["status"], "pending")
            self.assertEqual(reads, sources)

    def test_explicit_navigation_limits_override_the_broadest_project_grant(self):
        start, target = "https://archive.example/entry", "https://archive.example/visit"
        self.call("POST", "/integrations/chat-search/policy", {
            "enabled": True, "pasted_sources": True, "follow_links": True, "linked_sites": True}, role="ADMIN")
        visited = []

        async def read(method, url, **kwargs):
            visited.append(url)
            if url == start:
                return HTTPResponse(302, {"location": "/visit"}, b"", url)
            return HTTPResponse(200, {"content-type": "text/html"}, b"<p>Visiting hours are changing.</p>", url)

        with patch.object(self.web, "request", read):
            for question in ("Search online for updates from Elm Hall using only DuckDuckGo",
                             "What are the current opening hours of Elm Hall without sharing this text with a search engine?",
                             "חפש את שעות הפתיחה של מוזיאון העצים בלי לשלוח את השאלה למנוע חיפוש",
                             "חפש מידע על הכנס רק דרך גוגל",
                             f"What is the hostname in {start} ?", f"Does the URL {start} use HTTPS?",
                             f"מה שם המתחם בכתובת {start} ?", f"מה הפרוטוקול של הקישור {start} ?"):
                with self.subTest(question=question):
                    visited.clear()
                    self.finished(self.send(question))
                    self.assertEqual(visited, [])
            for question in (f"Read {start} and do not follow redirects.",
                             f"קרא {start} בלי לעקוב אחרי הפניות."):
                with self.subTest(question=question):
                    visited.clear()
                    self.finished(self.send(question))
                    self.assertEqual(visited, [start])
            visited.clear()
            self.direct_search(self.finished(self.send("Read " + start)))
            self.assertEqual(visited, [start, target])

    def test_public_site_navigation_binds_the_project_grant_and_follows_evidence_without_sending_the_question(self):
        start = "https://directory.example/harbor"
        bulletin = "https://bulletin.example/harbor-services"
        tariff = "https://port.example/harbor-fares"
        pages = {
            start: (f'<a href="{bulletin}">Harbor ferry fares</a> '
                    '<a href="https://unrelated.example/event?ref=hint">Harbor ferry fares</a> '
                    '<a href="https://127.0.0.1/ferry">Harbor ferry fares</a>'),
            bulletin: f'For Harbor ferry fares see <a href="{tariff}">published Harbor ferry fares</a>.',
            tariff: 'Harbor ferry fares cost USD 24. <a href="https://deep.example/ferry">More ferry fares</a>',
        }
        visited = []

        async def read(method, url, *, headers, body, **kwargs):
            self.assertEqual((method, set(headers), body), ("GET", {"Accept"}, None))
            visited.append(url)
            return HTTPResponse(200, {"content-type": "text/html"}, pages[url].encode(), url)

        path = "/integrations/chat-search/policy"
        grant = {"enabled": True, "pasted_sources": True, "follow_links": True}
        browse = dict(grant, linked_sites=True)
        query = "What are the Harbor ferry fares starting from " + start + " ?"
        self.call("POST", path, grant, role="ADMIN")
        with patch.object(self.web, "request", read):
            self.direct_search(self.finished(self.send(query)))
            self.assertEqual(visited, [start])
            self.call("POST", path, browse, status=403)
            self.call("POST", path, browse, role="ADMIN")
            self.server.close()
            self.start_server()
            self.assertTrue(self.call("GET", "/integrations")["features"]["linked_sites"])
            result = self.finished(self.send(query))
            receipt = self.direct_search(result)
            self.assertEqual(visited, [start, start, bulletin, tariff])
            self.assertEqual(receipt["arguments"]["sources"], [start])
            self.assertIn(tariff, [source["url"] for source in result["result"]["sources"]])
            visited.clear()
            self.direct_search(self.finished(self.send(query.removesuffix(" ?") + "?")))
            self.assertEqual(visited, [start, bulletin, tariff])
            for direct in ("Summarize " + start, "What are the Harbor ferry fares only on " + start + " ?",
                           "According to " + start + ", what are the prices?",
                           "לפי " + start + " מה מחיר הנסיעה?",
                           "Based on " + start + " find the ferry fare",
                           "על פי " + start + " מצא את המחיר",
                           "What are the Harbor ferry fares starting from " + start + " and stay on this site?",
                           "מה מחיר הנסיעה לפי המידע באתר " + start + " והישאר באותו אתר?",
                           start + "?", "What is on this page " + start + "?",
                           "What can be learned from " + start + " and nowhere else?",
                           "מה כתוב בקישור " + start + " ?",
                           "מה מופיע רק בדף " + start + " ?"):
                visited.clear()
                self.direct_search(self.finished(self.send(direct)))
                self.assertEqual(visited, [start])
            for restricted in (dict(browse, follow_links=False), grant):
                visited.clear()
                self.call("POST", path, restricted, role="ADMIN")
                self.assertFalse(self.call("GET", "/integrations")["features"]["linked_sites"])
                self.direct_search(self.finished(self.send(query)))
                self.assertEqual(visited, [start])

            # Revoke just the extra scope after planning. Even the initial GET
            # must stop when the approved plan is no longer current.
            self.call("POST", path, browse, role="ADMIN")
            state = self.api.app.state.integrations.state
            dispatch = state.start_chat_search

            def revoke(profile, *args, **kwargs):
                state.set_automatic_chat_search(profile["project"], True, "admin", follow_links=True, pasted_sources=True)
                return dispatch(profile, *args, **kwargs)

            visited.clear()
            with patch.object(state, "start_chat_search", side_effect=revoke):
                self.assertEqual(self.finished(self.send(query))["error"]["code"], "research_invalidated")
            self.assertEqual(visited, [])

    def test_reprints_and_topical_mentions_require_another_read_before_price_is_corroborated(self):
        question = 'What is the price of "Lake-81" today?'
        urls = [f"https://publisher-{index}.example/lake" for index in range(5)]
        fetched = []
        day = datetime.now(timezone.utc).date().isoformat()
        statement = f"As of {day}, Lake-81 costs USD 26."

        async def read(method, url, **kwargs):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Lake-81 price</a>' for href in urls)
            else:
                fetched.append(url)
                if url in urls[:2]:
                    body = statement
                elif url == urls[2]:
                    body = "Lake-81 opened a ticket office on Monday."
                else:
                    body = f"Ticket office records show Lake-81 costs USD 26 as of {day}."
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        with patch("backend.chat_research.research_source_limit", AsyncMock(return_value=5)), \
                patch.object(self.web, "request", read):
            result = self.finished(self.send(question))
        self.direct_search(result)
        self.assertEqual(fetched, urls[:4])
        ledger = result["result"]["research"]["assessment"]
        self.assertEqual(ledger["status"], "supported", ledger)
        self.assertTrue(ledger["duplicates"])

    def test_named_document_returns_two_literal_settings_and_their_locations_without_inference(self):
        url = "https://docs.example.org/defaults"
        question = "What are the values of INDEX_WIDTH and PAGE_LIMIT in " + url + "?"
        doc = b"Defaults\nINDEX_WIDTH = 64\nPAGE_LIMIT = 512\n"
        read = AsyncMock(return_value=HTTPResponse(200, {"content-type": "text/plain"}, doc, url))
        path = self.send(question)
        approval = self.call("GET", path)["plan"]["approval"]
        with patch.object(self.web, "request", read):
            self.call("POST", "/integrations/approvals/" + approval["id"] + "/decision",
                      {"approve": True}, role="ADMIN")
        answer = self.finished(path)["result"]
        self.assertEqual(read.await_count, 1)
        self.assertIn("PAGE\\_LIMIT = 512", answer["answer"])
        ledger = answer["research"]["assessment"]
        self.assertEqual(ledger["status"], "supported")
        for row in ledger["findings"]:
            self.assertEqual(row["kind"], "explicit")
            excerpt = answer["sources"][0]["excerpt"]
            self.assertEqual(excerpt[row["start"]:row["end"]], row["quote"])

    def finished(self, run):
        return self.wait_for(lambda: self.call("GET", run),
                             lambda item: item["status"] in {"completed", "failed", "cancelled"})

    def test_exact_approved_query_returns_source_to_same_chat(self):
        self.profile()
        # Previous conversation content must stay out of the search provider's request.
        self.finished(self.send("Remember my private nickname is Nightjar."))
        run = self.send(self.question)
        decision = self.pending()
        stored = self.call("GET", run)
        self.assertIn(stored["plan"]["approval"]["id"], decision)
        self.call("POST", decision, {"approve": True}, status=403)
        self.assertEqual(self.web.calls, [])
        approval = self.call("POST", decision, {"approve": True}, role="ADMIN")
        self.assertEqual(approval["status"], "completed")
        self.assertIn("SHA-256", approval["result"]["report"])
        self.assertEqual(self.finished(run)["status"], "completed")
        chat = self.call("GET", self.chat)
        history = chat["messages"]
        self.assertNotIn("web_sources", chat["runs"][0])
        cards = chat["runs"][-1]["web_sources"]
        self.assertEqual(cards, [{k: src[k] for k in ("id", "title", "url", "excerpt")}
                                 for src in approval["result"]["sources"]])
        self.assertEqual(self.activity(run), [{"stage": "search", "host": "en.wikipedia.org"},
                                              {"stage": "fetch", "host": "en.wikipedia.org"},
                                              {"stage": "search", "host": "en.wikipedia.org"}, {"stage": "synthesize"}])
        self.assertEqual(history[-1]["run_id"], run.rsplit("/", 1)[1])
        self.assertEqual(history[-1]["role"], "assistant")
        self.assertIn("Source excerpts", history[-1]["content"])
        self.assertNotIn("SHA-256", history[-1]["content"])
        self.assertIn("exactly 17 birds", history[-1]["content"])
        self.assertIn("https://en.wikipedia.org/wiki/Bird_census", history[-1]["content"])
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(len(self.web.calls), 3)
        self.assertNotIn("Nightjar", repr(self.web.calls))

    def test_discovery_drops_private_links_before_read_receipt_and_chat(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        safe = "https://bulletin.example/tariff?region=west&id=42"
        private = (
            "https://bulletin.example/tariff?%74oken=fixture-private",
            "https://bulletin.example/tariff?name=person%2540example.com",
            "https://bulletin.example/tariff?claim=" + "v9" * 38,
        )
        calls = []
        async def sources(method, url, **kwargs):
            calls.append(url)
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Tariff bulletin</a>' for href in (*private, safe))
                return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)
            self.assertEqual(url, safe)
            return HTTPResponse(200, {"content-type": "text/csv"}, b"Region,Tariff\nWest,8 EUR\n", url)

        with patch.object(self.web, "request", sources):
            run = self.send("Check online for the published tariff for west zone ferries.")
            result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(calls[1:], [safe])
        self.assertEqual([src["url"] for src in result["result"]["sources"]], [safe])
        chat = self.call("GET", self.chat)
        self.assertIn("West", chat["messages"][-1]["content"])
        for target in private:
            self.assertNotIn(target, repr(result) + repr(self.approvals()) + repr(chat))

    def test_operator_weather_search_never_requests_approval_or_redispatches_a_retry(self):
        question = "מה מזג האוויר היום?"
        request_id = secrets.token_hex(16)
        state = self.api.app.state.integrations.state
        calls = []

        async def unavailable(method, url, *, allowed_hosts, headers, body, **options):
            host = urlsplit(url).hostname
            calls.append(host)
            self.assertEqual((method, tuple(allowed_hosts), set(headers), body), ("GET", (host,), {"Accept"}, None))
            if host == "html.duckduckgo.com":
                return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
            self.assertEqual(host, "mwmbl.org")
            return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)

        with patch.object(state, "request", wraps=state.request) as request, \
                patch.object(state, "claim", wraps=state.claim) as claim, \
                patch.object(self.web, "request", unavailable):
            run = self.send(question, request_id=request_id)
            request.assert_not_called()
            claim.assert_not_called()
            result = self.finished(run)
            search = self.direct_search(result)
            self.assertEqual(search["arguments"]["query"], question)
            self.assertIn("לא הצלחתי לאמת", result["result"]["answer"])
            self.assertEqual(result["result"]["sources"], [])
            self.assertEqual((calls[0], calls[-1]), ("html.duckduckgo.com", "mwmbl.org"))
            events = self.call("GET", run + "/events")
            self.assertNotIn("research.review", {event["kind"] for event in events})
            self.assertIn("research.activity", {event["kind"] for event in events})
            self.server.close()
            self.start_server()
            count = len(calls)
            self.assertEqual(self.send(question, request_id=request_id), run)
            self.assertEqual(self.finished(run)["result"], result["result"])
            self.call("POST", "/integrations/approvals/" + result["id"] + "/decision",
                      {"approve": True}, role="ADMIN", status=404)
            self.assertEqual(len(calls), count)
            self.assertEqual(self.approvals(), [])

    def test_interrupted_direct_search_does_not_redispatch_or_offer_a_decision_on_restart(self):
        # Simulate losing the worker after its network call and before its terminal transaction.
        state = self.api.app.state.integrations.state
        submission = secrets.token_hex(16)
        with patch.object(state, "finish_chat_search") as lost, \
                patch.object(self.web, "request", side_effect=NetworkDenied("blocked")) as transport:
            route = self.send(self.question, request_id=submission)
            self.wait_for(lambda: lost.call_count, bool)
            self.assertEqual(self.call("GET", route)["plan"]["web_search"]["status"], "executing")
            self.server.close()
            self.start_server()
            self.assertEqual(self.send(self.question, request_id=submission), route)
            after = self.call("GET", route)
            self.assertEqual((after["status"], after["plan"]["web_search"]["status"]), ("interrupted", "interrupted"))
            self.assertFalse(after["resumable"])
            self.assertEqual(transport.await_count, 1)
            self.assertEqual(self.approvals(), [])
            self.assertEqual([m["role"] for m in self.call("GET", self.chat)["messages"]], ["user"])

    def test_limited_search_discovers_dated_weather_when_dedicated_provider_fails(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        question = "מה המזג אוויר באשדוד היום?"
        url = "https://forecast.example.com/ashdod"
        calls = []
        day = datetime.now(timezone.utc).date().isoformat()

        async def weather(method, target, *, allowed_hosts, headers, **options):
            calls.append(target)
            self.assertEqual(method, "GET")
            self.assertNotIn("Authorization", headers)
            if len(calls) == 1:
                self.assertEqual(tuple(allowed_hosts), ("geocoding-api.open-meteo.com",))
                return HTTPResponse(503, {}, b"", target)
            if len(calls) == 2:
                self.assertEqual(tuple(allowed_hosts), ("html.duckduckgo.com",))
                body = f'<a class="result__a" href="{url}">Ashdod weather</a>'
            else:
                self.assertEqual(target, url)
                self.assertEqual(tuple(allowed_hosts), ("forecast.example.com",))
                body = f"<title>תחזית אשדוד</title><p>באשדוד בתאריך {day} צפויות 20 מעלות.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), target)

        with patch.object(self.web, "request", weather):
            run = self.send(question)
            result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        receipt = self.direct_search(result)
        self.assertEqual(receipt["arguments"], {"query": question, "sources": [], "limit": 3, "adaptive": True})
        self.assertIn("GET up to 3 public HTTPS URLs from search results", receipt["destinations"])
        self.assertEqual(len(calls), 3)
        self.assertIn("20 מעלות", result["result"]["answer"])
        self.assertEqual(self.activity(run), [
            {"stage": "search", "host": "geocoding-api.open-meteo.com"},
            {"stage": "search", "host": "html.duckduckgo.com"},
            {"stage": "fetch", "host": "forecast.example.com"}, {"stage": "synthesize"},
        ])

    def test_codex_competitors_read_official_pages_directly(self):
        question = "תמצא מתחרים לאפליקציה קודקס"
        urls = [f"https://raw.githubusercontent.com/{repo}/main/README.md" for repo in
                ("anthropics/claude-code", "github/copilot-cli", "google-gemini/gemini-cli")]
        calls = []

        searches = []
        async def read(method, target, *, allowed_hosts, headers, **limits):
            self.assertEqual(method, "GET")
            if urlsplit(target).hostname == "html.duckduckgo.com":
                self.assertEqual(tuple(allowed_hosts), ("html.duckduckgo.com",))
                searches.append(parse_qs(urlsplit(target).query)["q"][0])
                return HTTPResponse(200, {"content-type": "text/html"}, b"<p>No additional results</p>", target)
            if urlsplit(target).hostname == "mwmbl.org":
                self.assertEqual(tuple(allowed_hosts), ("mwmbl.org",))
                self.assertEqual(parse_qs(urlsplit(target).query), {"s": [question]})
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", target)
            self.assertEqual(tuple(allowed_hosts), ("raw.githubusercontent.com",))
            self.assertIn(target, urls)
            self.assertNotIn("Authorization", headers)
            calls.append(target)
            # The first publisher is unavailable. The next published pages still provide evidence.
            status = 503 if target == urls[0] else 200
            return HTTPResponse(status, {"content-type": "text/plain"}, b"A coding assistant for the terminal.", target)

        with patch.object(self.web, "request", read):
            result = self.finished(self.send(question))
        search = self.direct_search(result)
        for url in urls:
            self.assertIn("GET " + url, search["destinations"])
        self.assertEqual(calls, urls)
        self.assertIn(question, searches)
        self.assertEqual({s["url"] for s in result["result"]["sources"]}, set(urls[1:]))
        self.assertNotIn(urls[0], result["result"]["answer"])

    def test_unknown_hebrew_topic_recovers_through_language_matched_search(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        question = "חפש באינטרנט מידע על נדידת חסידות"
        wiki_host = "he.wikipedia.org"
        article_title = "נדידת חסידות"
        page = f"https://{wiki_host}/wiki/" + quote("נדידת_חסידות")
        for status in (200, 202):
            calls = []

            async def read(method, target, *, allowed_hosts, headers, **limits):
                host = urlsplit(target).hostname
                self.assertEqual((method, tuple(allowed_hosts)), ("GET", (host,)))
                self.assertNotIn("Authorization", headers)
                calls.append(target)
                if host == "html.duckduckgo.com":
                    self.assertEqual(parse_qs(urlsplit(target).query)["q"], [question])
                    return HTTPResponse(status, {"content-type": "text/html"}, b"<p>No results</p>", target)
                self.assertEqual((host, urlsplit(target).path), (wiki_host, "/w/api.php"))
                params = parse_qs(urlsplit(target).query)
                if params.get("list") == ["search"]:
                    payload = {"query": {"search": [{"title": article_title, "snippet": "Unverified preview"}]}}
                else:
                    self.assertEqual(params["prop"], ["extracts"])
                    self.assertEqual(params["titles"], [article_title])
                    self.assertEqual(params["explaintext"], ["1"])
                    self.assertLessEqual(int(params["exchars"][0]), 1200)
                    payload = {"query": {"pages": [{"pageid": 42, "ns": 0, "title": article_title,
                                                    "extract": "חסידות נודדות בלהקות."}]}}
                return HTTPResponse(200, {"content-type": "application/json"}, json.dumps(payload).encode(), target)

            with self.subTest(status=status), patch.object(self.web, "request", read):
                run = self.send(question)
                result = self.finished(run)
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual(len(calls), 3)
                self.assertEqual([s["url"] for s in result["result"]["sources"]], [page])
                self.assertIn("חסידות נודדות בלהקות", result["result"]["answer"])
                self.assertNotIn("Unverified preview", result["result"]["answer"])

    def test_wikipedia_requires_an_extract_for_the_selected_article(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        for page in ({"ns": 0, "title": "Storks", "missing": True},
                     {"pageid": 42, "ns": 0, "title": "Storks", "extract": ""},
                     {"pageid": 42, "ns": 0, "title": "Cranes", "extract": "A different bird."}):
            with self.subTest(page=page):
                read = AsyncMock(side_effect=[
                    HTTPResponse(202, {"content-type": "text/html"}, b"", ""),
                    HTTPResponse(200, {"content-type": "application/json"},
                                 b'{"query":{"search":[{"title":"Storks","snippet":"A preview."}]}}', ""),
                    HTTPResponse(200, {"content-type": "application/json"},
                                 json.dumps({"query": {"pages": [page]}}).encode(), ""),
                ])
                with patch.object(self.web, "request", read):
                    result = self.finished(self.send("Search for stork migration"))
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual(result["result"]["sources"], [])
                self.assertIn("could not verify", result["result"]["answer"])
                self.assertNotIn("A preview", result["result"]["answer"])
                self.assertEqual(read.await_count, 3)
                self.assertEqual(parse_qs(urlsplit(read.await_args.args[1]).query)["titles"], ["Storks"])

    def test_unreadable_primary_results_and_empty_fallback_finish_without_citations(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        read = AsyncMock(side_effect=[
            HTTPResponse(200, {"content-type": "text/html"},
                         b'<a class="result__a" href="https://archive.example.org/storks">Storks</a>', ""),
            HTTPResponse(503, {}, b"", ""),
            HTTPResponse(200, {"content-type": "application/json"}, b'{"query":{"search":[]}}', ""),
        ])
        with patch.object(self.web, "request", read):
            result = self.finished(self.send("Search for stork migration"))
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["result"]["sources"], [])
        self.assertIn("could not verify", result["result"]["answer"])
        self.assertEqual([urlsplit(call.args[1]).hostname for call in read.await_args_list],
                         ["html.duckduckgo.com", "archive.example.org", "en.wikipedia.org"])

    def test_search_egress_denial_does_not_trigger_secondary_search(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        with patch.object(self.web, "request", side_effect=NetworkDenied("policy rejected request")) as read:
            result = self.finished(self.send("Search for stork migration"))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["plan"]["web_search"]["error"]["code"], "destination_denied")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(read.await_count, 1)
        self.assertEqual(urlsplit(read.await_args.args[1]).hostname, "html.duckduckgo.com")

    def test_operator_installed_chat_web_with_default_settings_still_requires_review(self):
        config = {"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True}
        self.call("POST", "/integrations", {"id": "chat-web", "kind": "web", "config": config},
                  role="ADMIN", status=201)
        self.call("POST", "/integrations/chat-web/state", {"enabled": True}, role="ADMIN")
        run = self.send(self.question)
        self.assertEqual(self.call("GET", run)["plan"]["approval"]["status"], "pending")
        self.assertEqual(self.web.calls, [])

    def test_limited_search_cannot_expand_to_other_routes_on_retry_or_official_topics(self):
        policy = "/integrations/chat-search/policy"
        self.call("POST", policy, {"enabled": True}, role="ADMIN")
        async def challenged(method, url, **options):
            self.assertTrue(url.startswith("https://html.duckduckgo.com/html/?"))
            self.web.calls.append(url)
            return HTTPResponse(202, {"content-type": "text/html"}, b"", url)

        with patch.object(self.web, "request", challenged):
            record = self.finished(self.send(self.question))
            self.assertEqual(record["status"], "completed", record)
        self.assertEqual(len(self.web.calls), 1)
        self.assertEqual(record["result"]["sources"], [])
        self.assertIn("search_unavailable", record["result"]["research"]["trace"]["errors"])
        with patch.object(self.web, "request", challenged):
            for question in (self.question, "תמצא מתחרים לאפליקציה קודקס"):
                search = self.direct_search(self.finished(self.send(question)))
                self.assertEqual(search["arguments"]["query"], question)
                for excluded in ("wikipedia.org", "raw.githubusercontent.com", "mwmbl.org"):
                    self.assertNotIn(excluded, str(search["destinations"]))
        self.assertEqual(len(self.web.calls), 3)
        self.call("POST", policy, {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        self.assertTrue(self.call("GET", "/integrations")["features"]["expanded_discovery"])

    def test_public_index_recovers_from_primary_outage_using_only_fetched_publisher_evidence(self):
        question = "מהן שעות הפתיחה במוזיאון ארגמן?"
        keywords = "מוזיאון ארגמן שעות פתיחה"
        publisher = "https://museum.example/visiting"
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True, "adaptive_research": True,
                   "public_index": True}, role="ADMIN")
        calls = []

        async def read(method, url, *, allowed_hosts, headers, body, **options):
            parts = urlsplit(url)
            calls.append(parts.hostname)
            self.assertEqual((method, tuple(allowed_hosts), set(headers), body), ("GET", (parts.hostname,), {"Accept"}, None))
            if parts.hostname == "html.duckduckgo.com":
                return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
            if parts.hostname == "www.bing.com":
                self.assertEqual(parts.path, "/search")
                self.assertEqual(parse_qs(parts.query), {"q": [keywords], "setlang": ["he"], "cc": ["il"]})
                page = ('<li class="b_algo"><h2><a href="https://other.example/waves">Ocean tides</a></h2></li>'
                        f'<li class="b_algo"><h2><a href="{publisher}">{keywords}</a></h2>'
                        '<p>שעת הפתיחה היא 06:03</p></li>')
            else:
                self.assertEqual(url, publisher)
                page = "<title>מוזיאון ארגמן</title><p>שעות הפתיחה של מוזיאון ארגמן הן 09:30 עד 16:30.</p>"
            return HTTPResponse(200, {"content-type": "text/html; charset=utf-8"}, page.encode(), url)

        with patch.object(self.web, "request", read):
            record = self.finished(self.send(question))
        search = self.direct_search(record)
        self.assertEqual(calls, ["html.duckduckgo.com", "www.bing.com", "museum.example"])
        self.assertIn("GET https://www.bing.com/search", search["destinations"])
        self.assertIn("Bing search query: " + keywords, search["destinations"])
        sources = record["result"]["sources"]
        self.assertEqual([row["url"] for row in sources], [publisher])
        self.assertIn("09:30", sources[0]["excerpt"])
        self.assertNotIn("06:03", str(record["result"]))

    def test_translated_performer_only_cites_the_calendar_after_exact_directory_match(self):
        calls = []
        person, alias = "גאות סגולה", "Violet Tide"
        year = datetime.now(timezone.utc).year
        calendar = "https://www.songkick.com/artists/1435-violet-tide/calendar"

        async def read(method, url, *, allowed_hosts, headers, body, **options):
            parts = urlsplit(url)
            calls.append(parts.hostname)
            self.assertEqual((method, tuple(allowed_hosts), body), ("GET", (parts.hostname,), None))
            self.assertFalse(set(headers) - {"Accept", "User-Agent"})
            if parts.hostname in ("www.mevalim.co.il", "keeponapp.com"):
                return HTTPResponse(404, {"content-type": "text/html"}, b"", url)
            if parts.hostname == "he.wikipedia.org":
                self.assertEqual(parse_qs(parts.query)["titles"], [person])
                doc = {"query": {"pages": [{"title": person, "ns": 0, "pageprops": {"wikibase_item": "Q987"},
                                            "langlinks": [{"lang": "en", "title": alias}]}]}}
            elif parts.hostname == "www.wikidata.org":
                self.assertEqual(parse_qs(parts.query)["entity"], ["Q987"])
                snak = {"property": "P3478", "snaktype": "value", "datatype": "external-id",
                        "datavalue": {"type": "string", "value": "1435"}}
                doc = {"claims": {"P3478": [{"id": "Q987$fixture", "type": "statement", "rank": "normal",
                                             "mainsnak": snak}]}}
            elif url == "https://www.songkick.com/artists/1435/calendar":
                return HTTPResponse(301, {"location": calendar}, b"", url)
            else:
                self.assertEqual(url, calendar)
                body = f"<p>Unfortunately there are no concert dates for {alias} scheduled in {year}.</p>"
                return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)
            return HTTPResponse(200, {"content-type": "application/json"}, json.dumps(doc).encode(), url)

        with patch.object(self.web, "request", read):
            record = self.finished(self.send(f"מתי ההופעה הבאה של {person}?", mode="auto"))
        self.direct_search(record)
        self.assertEqual(calls, ["www.mevalim.co.il", "keeponapp.com", "he.wikipedia.org",
                                 "www.wikidata.org", "www.songkick.com", "www.songkick.com"])
        reply = record["result"]
        self.assertEqual(reply["research"]["trace"]["page_reads"], len(calls))
        self.assertEqual([row["url"] for row in reply["sources"]], [calendar])
        self.assertEqual(reply["research"]["assessment"]["status"], "partial")
        for term in (str(year), person, "Songkick", "[S1]"):
            self.assertIn(term, reply["answer"])

    def test_saved_search_policy_does_not_acquire_an_unrequested_public_index(self):
        policy = "/integrations/chat-search/policy"
        grant = {"enabled": True, "expanded_discovery": True, "adaptive_research": True}
        self.call("POST", policy, {**grant, "public_index": True}, role="ADMIN")
        for setting in ({"public_index": False}, {}):
            with self.subTest(setting=setting):
                self.call("POST", policy, {**grant, **setting}, role="ADMIN")
                self.server.close()
                self.start_server()
                self.assertFalse(self.call("GET", "/integrations")["features"]["public_index"])
                calls = []

                async def read(method, url, **options):
                    host = urlsplit(url).hostname
                    calls.append(host)
                    if host == "html.duckduckgo.com":
                        return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
                    self.assertEqual(host, "en.wikipedia.org")
                    return HTTPResponse(200, {"content-type": "application/json"}, b'{"query":{"search":[]}}', url)

                with patch.object(self.web, "request", read):
                    search = self.direct_search(self.finished(self.send("What are the opening hours of Alder Museum?")))
                self.assertEqual(calls, ["html.duckduckgo.com", "en.wikipedia.org"])
                self.assertNotIn("bing.com", str(search["destinations"]))
                self.assertNotIn("Bing search query:", str(search["destinations"]))

    def test_private_or_local_appearance_questions_never_reach_a_public_index(self):
        self.assertTrue(self.call("GET", "/integrations")["features"]["public_index"])
        with patch.object(self.web, "request", new_callable=AsyncMock) as outbound:
            for question in ("מתי דנה לוי מופיעה ביומן מחלקת שכר?", "מתי מופיע חיוב בכרטיס של יוסי לוי?",
                             "מתי מופיעה ההודעה בקובץ payroll.py?", "מתי ההודעה מופיעה?"):
                with self.subTest(question=question):
                    result = self.finished(self.send(question))
                    self.assertNotEqual((result.get("plan") or {}).get("strategy"), "research")
                    outbound.assert_not_awaited()
        self.assertEqual(self.approvals(), [])

    def test_missing_web_transport_blocks_default_and_saved_search_without_fallback(self):
        policy = "/integrations/chat-search/policy"
        available = self.web
        for configured in (False, True):
            with self.subTest(configured=configured):
                if configured:
                    self.call("POST", policy, {"enabled": True, "expanded_discovery": True}, role="ADMIN")
                self.server.close()
                self.web = object()
                with patch("integrations.net.PublicHTTP.request", new_callable=AsyncMock) as outbound:
                    self.start_server()
                    features = self.call("GET", "/integrations")["features"]
                    for key in ("automatic_chat_search", "expanded_discovery", "follow_links",
                                "adaptive_research", "secondary_search", "pasted_sources"):
                        self.assertFalse(features[key], key)
                    self.call("POST", policy, {"enabled": True}, role="ADMIN", status=403)
                    run = self.finished(self.send(self.question))
                    self.assertEqual(run["error"]["code"], "research_unavailable")
                    self.assertNotIn("approval", run["plan"])
                    overview = self.call("GET", "/integrations")
                    self.assertEqual((overview["integrations"], overview["approvals"]), ([], []))
                    self.server.close()
                    outbound.assert_not_awaited()
                self.web = available
                self.start_server()
                restored = self.call("GET", "/integrations")["features"]
                self.assertTrue(restored["automatic_chat_search"])
                self.assertTrue(restored["expanded_discovery"])
                self.assertEqual(restored["follow_links"], not configured)

    def test_public_search_defaults_on_and_explicit_opt_out_survives_restart(self):
        policy = "/integrations/chat-search/policy"
        self.call("POST", policy, {"enabled": False}, status=403)
        defaults = self.call("GET", "/integrations")["features"]
        for key in ("automatic_chat_search", "expanded_discovery", "follow_links", "adaptive_research", "secondary_search"):
            self.assertTrue(defaults[key], key)
        self.assertFalse(defaults["pasted_sources"])
        self.call("POST", policy, {"enabled": False}, role="ADMIN")
        self.server.close()
        self.start_server()
        self.assertFalse(self.call("GET", "/integrations")["features"]["automatic_chat_search"])
        self.call("POST", "/projects", {"id": "other", "title": "Other"}, project="/api", status=201)
        other = self.call("GET", "/integrations", project="/api/projects/other")
        self.assertTrue(other["features"]["automatic_chat_search"])
        self.call("POST", policy, {"enabled": True}, status=403)
        blocked = self.finished(self.send(self.question))
        self.assertEqual(blocked["error"]["code"], "research_disabled")
        self.assertNotIn("approval", blocked["plan"])
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])
        self.call("POST", policy, {"enabled": True}, role="ADMIN")
        self.assertTrue(self.call("GET", "/integrations")["features"]["automatic_chat_search"])

    def test_revoking_link_permission_before_dispatch_stops_without_request(self):
        policy = "/integrations/chat-search/policy"
        grant = {"enabled": True, "expanded_discovery": True, "follow_links": True}
        self.call("POST", policy, grant, role="ADMIN")
        state = self.api.app.state.integrations.state
        start = state.start_chat_search

        def revoke_then_start(profile, *args, **kwargs):
            state.set_automatic_chat_search(profile["project"], True, "admin", expanded=True, follow_links=False)
            return start(profile, *args, **kwargs)

        with patch.object(state, "start_chat_search", side_effect=revoke_then_start) as dispatch:
            record = self.finished(self.send(self.question))
        dispatch.assert_called_once()
        self.assertEqual(record["error"]["code"], "research_invalidated")
        self.assertNotIn("approval", record["plan"])
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])
        features = self.call("GET", "/integrations")["features"]
        self.assertEqual([features[key] for key in ("automatic_chat_search", "expanded_discovery", "follow_links")],
                         [True, True, False])

    def test_concurrent_fresh_chats_share_a_profile_and_get_distinct_approvals(self):
        other = self.call("POST", "/conversations", {"title": "Another check"}, status=201)
        chats = [self.chat, "/conversations/" + other["id"]]
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = list(pool.map(lambda chat: self.call("POST", chat + "/messages", {"prompt": self.named_source},
                                                        status=202), chats))
        overview = self.call("GET", "/integrations")
        self.assertEqual([row["id"] for row in overview["integrations"]], ["chat-web"])
        self.assertTrue(all(row["status"] == "pending" for row in overview["approvals"]))
        self.assertEqual({row["id"] for row in overview["approvals"]}, {run["id"] for run in runs})
        self.assertEqual(self.web.calls, [])

    def test_installing_restricted_web_profile_invalidates_default(self):
        run = self.send(self.named_source)
        self.profile(enabled=False)
        self.assertEqual(self.finished(run)["error"]["code"], "research_invalidated")
        self.assertEqual(self.finished(self.send(self.question))["error"]["code"], "research_unavailable")
        self.assertEqual(self.web.calls, [])

    def test_removing_default_web_profile_keeps_it_off(self):
        run = self.send(self.named_source)
        response = self.api.request("DELETE", self.project + "/integrations/chat-web", json={"confirm": "chat-web"},
                                    headers={"Authorization": "Bearer " + self.roles["ADMIN"]})
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.finished(run)["error"]["code"], "research_invalidated")
        self.assertEqual(self.finished(self.send(self.question))["error"]["code"], "research_unavailable")
        self.assertEqual(self.web.calls, [])

    def test_annotated_questions_stay_in_chat(self):
        self.profile()
        pairs = [{"quote": "Private text at https://internal.invalid/.", "comment": "Explain the link."}]
        result = self.finished(self.send(self.question, replies=pairs))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])
        self.assertEqual(self.call("GET", self.chat)["messages"][-2]["replies"], pairs)

    def test_administrator_denial_does_not_fetch_or_publish_a_source(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        denied = self.call("POST", decision, {"approve": False}, role="ADMIN")
        self.assertEqual(denied["status"], "denied")
        result = self.finished(run)
        self.assertEqual(result["error"]["code"], "research_denied")
        self.assertEqual(self.activity(run), [])
        self.assertEqual(self.web.calls, [])
        self.assertNotIn("exactly 17 birds", str(self.call("GET", self.chat)["messages"]))

    def test_cancelling_pending_chat_invalidates_external_approval(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        self.assertEqual(self.activity(run), [])
        stopped = self.call("POST", run + "/cancel")
        self.assertEqual(stopped["status"], "cancelled")
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(self.web.calls, [])

    def test_stop_during_routing_is_scoped_and_no_execution_follows(self):
        started, stopped = Event(), Event()
        request_id = secrets.token_hex(16)
        endpoint = self.chat + "/messages/receipts/" + request_id + "/cancel"

        async def routing(*args, **kwargs):
            started.set()
            try:
                await asyncio.sleep(5)
            finally:
                stopped.set()

        with patch("backend.conversations.select_strategy", routing), ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.call, "POST", self.chat + "/messages",
                                   {"prompt": self.question, "request_id": request_id}, status=409)
            self.assertTrue(started.wait(5))
            self.assertEqual(self.call("POST", endpoint, role="ADMIN", status=409)["code"], "submission_missing")
            self.assertFalse(stopped.is_set())
            self.assertEqual(self.call("POST", endpoint), {"status": "cancelled", "run_id": None})
            self.assertTrue(stopped.is_set())
            self.assertEqual(response.result(timeout=5)["code"], "submission_cancelled")
            self.assertEqual(self.call("POST", endpoint), {"status": "cancelled", "run_id": None})
            replay = self.call("POST", self.chat + "/messages",
                               {"prompt": self.question, "request_id": request_id}, status=409)
            self.assertEqual(replay["code"], "submission_cancelled")
        self.assertEqual(self.call("GET", self.chat)["runs"], [])
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.finished(self.send("22 + 3"))["status"], "completed")

    def test_shutdown_drains_shielded_planning_without_staging_a_review(self):
        started, stopped = Event(), Event()

        async def late_plan(*args, **kwargs):
            started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                stopped.set()
                return 3

        supervisor = self.api.app.state.conversation_runs
        with patch("backend.chat_research.research_source_limit", late_plan), ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.call, "POST", self.chat + "/messages",
                                   {"prompt": self.question, "request_id": secrets.token_hex(16)}, status=503)
            self.assertTrue(started.wait(5))
            self.api.portal.call(supervisor.close)
            self.assertTrue(stopped.is_set())
            self.assertFalse(supervisor.submissions)
            self.assertEqual(response.result(timeout=5)["code"], "submission_interrupted")
        self.assertEqual(self.call("GET", self.chat)["runs"][0]["status"], "interrupted")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_stop_by_receipt_after_dispatch_interrupts_source_planning(self):
        self.profile()
        started, stopped = Event(), Event()
        request_id = secrets.token_hex(16)
        endpoint = self.chat + "/messages/receipts/" + request_id + "/cancel"

        async def planning(*args, **kwargs):
            started.set()
            try:
                await asyncio.sleep(5)
            finally:
                stopped.set()

        with patch("backend.chat_research.research_source_limit", planning), ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.send, self.question, request_id=request_id)
            self.assertTrue(started.wait(5))
            result = self.call("POST", endpoint)
            self.assertEqual(result["status"], "cancelled")
            self.assertTrue(stopped.is_set())
            run = response.result(timeout=5)
            self.assertTrue(run.endswith(result["run_id"]))
            self.assertEqual(self.finished(run)["status"], "cancelled")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_stop_interrupts_active_search_before_next_source(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        started, stopped = Event(), Event()

        async def pending_search(*args, **kwargs):
            started.set()
            try:
                await asyncio.sleep(5)
            finally:
                stopped.set()

        with patch.object(self.web, "request", pending_search), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.call, "POST", decision, {"approve": True}, role="ADMIN")
            self.assertTrue(started.wait(5))
            self.assertEqual(self.call("POST", run + "/cancel")["status"], "cancelled")
            self.assertTrue(stopped.is_set())
            receipt = result.result(timeout=5)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["error"]["code"], "chat_cancelled")
        self.assertEqual(self.finished(run)["status"], "cancelled")
        self.assertEqual(self.activity(run), [{"stage": "search", "host": "en.wikipedia.org"}])
        self.assertEqual(self.web.calls, [])
        self.assertEqual(self.finished(self.send("14 + 19"))["status"], "completed")

    def test_stop_automatic_search_rejects_new_reads_after_late_response(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "adaptive_research": True}, role="ADMIN")
        started = Event()
        calls = []

        async def late_response(method, url, **kwargs):
            calls.append(url)
            started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                return HTTPResponse(200, {"content-type": "text/html"},
                                    b'<a class="result__a" href="https://publisher.example/lake">Lake</a>', url)
            raise TimeoutError("Automatic request did not stop")

        with patch.object(self.web, "request", late_response):
            run = self.send('What is the price of "Lake-81" today?')
            self.assertTrue(started.wait(5))
            self.assertEqual(self.call("POST", run + "/cancel")["status"], "cancelled")
            receipt = self.wait_for(lambda: self.call("GET", run)["plan"]["web_search"],
                                    lambda row: row["status"] != "executing")
        self.assertEqual(len(calls), 1)
        self.assertEqual(receipt["error"]["code"], "chat_cancelled")
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(self.finished(run)["status"], "cancelled")
        self.assertEqual(self.approvals(), [])

    def test_cancelling_after_approval_preserves_receipt_without_reviving_chat(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        started = Event()
        gather = research.run

        async def completed_before_stop(*args, **kwargs):
            # A completed operation cannot be recalled. Simulate late delivery of its receipt.
            answer = await gather(*args, **kwargs)
            started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                return answer
            raise TimeoutError("Completed operation did not receive the stop signal")

        with patch.object(research, "run", completed_before_stop), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.call, "POST", decision, {"approve": True}, role="ADMIN")
            self.assertTrue(started.wait(5))
            before = self.activity(run)
            self.assertEqual(before[0], {"stage": "search", "host": "en.wikipedia.org"})
            self.assertEqual(before[-1], {"stage": "synthesize"})
            self.assertEqual(self.call("POST", run + "/cancel")["status"], "cancelled")
            receipt = result.result(timeout=5)
        self.assertEqual(receipt["status"], "completed")
        self.assertTrue(receipt["result"]["note_id"])
        self.assertEqual(self.finished(run)["status"], "cancelled")
        self.assertEqual(self.finished(run)["plan"]["approval"]["status"], "completed")
        self.assertEqual(self.activity(run), before)
        self.assertEqual([msg["role"] for msg in self.call("GET", self.chat)["messages"]], ["user"])

    def test_checking_named_source_fetches_only_the_approved_url(self):
        url = "https://en.wikipedia.org/wiki/Bird_census"
        self.profile(config={**WEB, "search_provider": "brave"})
        run = self.send("בדוק כמה ציפורים נספרו לפי המקור " + url)
        approvals = self.wait_for(self.approvals, bool)
        self.assertEqual(len(approvals), 1)
        item = approvals[0]
        self.assertEqual(item["arguments"]["sources"], [url])
        self.assertEqual(item["destinations"], [url])
        self.assertEqual(self.web.calls, [])
        decision = "/integrations/approvals/" + item["id"] + "/decision"
        self.call("POST", decision, {"approve": True}, role="ADMIN")
        result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        self.assertIn("קטעים מהמקורות", result["result"]["answer"])
        self.assertIn("**מקורות**", result["result"]["answer"])
        self.assertIn("exactly 17 birds", result["result"]["answer"])
        self.assertEqual([call[1] for call in self.web.calls], [url])
        self.assertEqual(self.activity(run), [{"stage": "fetch", "host": "en.wikipedia.org"},
                                              {"stage": "synthesize"}])

    def test_attempted_hosts_and_successful_sources_are_distinct(self):
        self.profile()
        first = "https://example.com/missing?page=3"
        second = "https://en.wikipedia.org/wiki/Bird_census"
        run = self.send(f"Compare {first} and {second}")
        review = self.approvals()[0]
        original = self.web.request

        async def unavailable(method, url, **kwargs):
            if url == first:
                return HTTPResponse(503, {}, b"", url)
            return await original(method, url, **kwargs)

        with patch.object(self.web, "request", unavailable):
            self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True}, role="ADMIN")
        self.assertEqual(self.activity(run), [{"stage": "fetch", "host": "example.com"},
                                              {"stage": "fetch", "host": "en.wikipedia.org"}, {"stage": "synthesize"}])
        self.assertEqual([item["url"] for item in self.finished(run)["result"]["sources"]], [second])

    def test_restart_invalidates_pending_search_without_resending_it(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        self.server.close()
        self.start_server()
        record = self.finished(run)
        self.assertEqual(record["error"]["code"], "research_invalidated")
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(self.approvals()[0]["status"], "invalidated")
        self.assertEqual(self.web.calls, [])

    def test_expired_review_releases_chat_for_another_message(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        with patch("memory.conversation_research.now", return_value="9999-01-01T00:00:00+00:00"):
            expired = self.call("GET", run)
        self.assertEqual(expired["error"]["code"], "research_expired")
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(self.finished(self.send("Explain bird migration."))["status"], "completed")
        self.assertEqual(self.web.calls, [])

    def test_auto_local_answer_cannot_be_promoted_by_either_classifier(self):
        self.profile()
        prompts = (
            ("The three shifts are 14, 22 and 31 hours. How long altogether?", None),
            ("Correction! The last shift is 20 hours, not 31. What is the new total?", "56"),
            ("במשחק הזה מוסיפים 7 לסכום הרגיל. לפי הכלל, כמה הם 6 ועוד 13?", "26"),
            ("בלי שימוש ברשת. חשב את המכפלה של 19 ושל 12.", None),
            ("Translate into Hebrew: Build a calculator app.", None),
            ("תרגם לאנגלית: בנה אתר משחקים", None),
            ("תרגם לאנגלית את המשפט ״בנה משחק״.", None),
        )
        with patch("backend.strategy_routing._classify") as software, patch(
                "backend.conversation_runs.select_research_query") as lookup:
            for prompt, expected in prompts:
                with self.subTest(prompt=prompt):
                    path = self.send(prompt)
                    run = self.finished(path)
                    self.assertEqual(run["status"], "completed", run.get("error"))
                    self.assertEqual(run["mode"], "auto")
                    kinds = {event["kind"] for event in self.call("GET", path + "/events")}
                    self.assertFalse(kinds & {"delivery.route", "execution.action", "research.review"})
                    if expected:
                        self.assertEqual(run["result"]["answer"], expected)
                        self.assertEqual(run["usage"]["calls"], 0)
                        self.assertEqual(run["result"]["verification"]["status"], "passed")
            software.assert_not_awaited()
            lookup.assert_not_awaited()
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_power_and_followup_share_a_verified_calculation_without_other_routes(self):
        self.profile()
        with patch("backend.strategy_routing._classify") as software, patch(
                "backend.conversation_runs.select_research_query") as lookup:
            for prompt, expected in (
                ("כמה זה 60 אחרי שמוסיפים 40 פחות 20", "80"),
                ("תסביר", "100 - 20 = 80"),
                ("Start with 13, add 5, then multiply by 4", "72"),
                ("Explain", "18 * 4 = 72"),
                ("כמה זה 20 כפול 80 בחזקת 10?", str(20 * 80**10)),
                ("תראה לי את החישוב", f"80 ^ 10 = {80**10}"),
                ("Calculate (8 - 2)^3 / 5", "216/5"),
                ("Show your work", "6 ^ 3 = 216"),
                ("Explain the calculation", "216 / 5 = 216/5"),
            ):
                path = self.send(prompt)
                result = self.finished(path)
                self.assertEqual(result["status"], "completed")
                self.assertIn(expected, result["result"]["answer"])
                self.assertEqual(result["result"]["verification"]["status"], "passed")
                self.assertEqual(result["usage"]["calls"], 0)
                self.assertEqual(result["plan"]["mode"], "direct")
                events = self.call("GET", path + "/events")
                self.assertIn("arithmetic", [e["detail"].get("method") for e in events if e["kind"] == "plan.route"])
            software.assert_not_awaited()
            lookup.assert_not_awaited()
        self.assertEqual(self.web.calls, [])
        self.assertEqual(self.approvals(), [])

    def test_interpreted_arithmetic_replays_the_checked_expression_only(self):
        from backend.math_interpretation import checked_expression

        question = "Calculate the product of 12 and the difference between 18 and 11"
        for expression in ("12 * (18 - 99)", "12 * 18", "12 * (18 - 11) + 11", "12 * (18 - 11); run()", "84"):
            self.assertIsNone(checked_expression(question, expression))
        request = checked_expression(question, "12 * (18 - 11)")
        self.assertTrue(request.verified_steps())
        self.profile()
        gateway = self.api.app.state.integrations.gateway
        with patch.object(gateway, "settings", SimpleNamespace(provider="local")), patch(
                "backend.math_interpretation.propose", new=AsyncMock(return_value=request)) as propose:
            for prompt, expected in ((question, "84"), ("Explain", "12 * 7 = 84"), ("תסביר", "18 - 11 = 7")):
                run = self.finished(self.send(prompt))
                self.assertEqual(run["status"], "completed")
                self.assertIn(expected, run["result"]["answer"])
                self.assertEqual(run["result"]["verification"]["status"], "needs_review")
                self.assertEqual([c["status"] for c in run["result"]["verification"]["criteria"]],
                                 ["passed", "unverified"])
            propose.assert_awaited_once()
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_network_exclusion_precedes_public_extraction_and_fallback(self):
        self.profile()
        for question in ("No network. Check https://en.wikipedia.org/wiki/Transit",
                         "Without using the network, what is the latest weather in Paris?",
                         "What are the current opening hours at Cedar Hall without going online?",
                         "מה שעות הפתיחה של מוזיאון הדקל בלי לצאת לרשת?",
                         "ללא גישה לרשת, מה מזג האוויר בלונדון היום?"):
            with self.subTest(question=question):
                run = self.finished(self.send(question))
                self.assertNotEqual(run.get("strategy"), "research")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_standing_opt_out_is_local_to_the_conversation(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        original = self.chat
        for prompt in ("לא לחפש ברשת בשיחה הזאת", "בלי להשתמש ברשת בשיחה הזאת",
                       "Never use the web", "Never go online"):
            with self.subTest(prompt=prompt):
                chat = self.call("POST", "/conversations", {"title": "Local only"}, status=201)
                self.chat = "/conversations/" + chat["id"]
                for question in (prompt, self.question):
                    run = self.finished(self.send(question))
                    self.assertEqual(run["status"], "completed")
                    self.assertNotEqual(run.get("strategy"), "research")
                self.assertEqual(self.web.calls, [])
                self.assertEqual(self.approvals(), [])
        self.chat = original

        async def empty_index(method, url, **kwargs):
            return HTTPResponse(200, {"content-type": "text/html"}, b"", url)

        with patch.object(self.web, "request", side_effect=empty_index) as outbound:
            control = self.finished(self.send(self.question))
            self.assertEqual((control["status"], control["strategy"]), ("completed", "research"))
            outbound.assert_awaited()

    def test_conversation_exclusion_blocks_implicit_research_past_the_context_window(self):
        self.profile()
        for prompt in ("From now on, do not browse. Explain migration.", *(["2 + 8"] * 7)):
            self.assertEqual(self.finished(self.send(prompt))["status"], "completed")
        blocked = self.finished(self.send(self.question))
        self.assertEqual(blocked["status"], "completed")
        self.assertIn("Web search is off", blocked["result"]["answer"])
        self.assertEqual(blocked["usage"]["calls"], 0)
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])
        self.send("Search the web for the latest brown bird census.")
        self.assertEqual(self.approvals()[0]["status"], "pending")
        self.assertEqual(self.web.calls, [])

    def test_ordinary_chat_stays_local_with_search_enabled(self):
        self.profile()
        self.assertEqual(self.finished(self.send("Explain why birds have feathers."))["status"], "completed")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_missing_topic_uses_local_history_and_asks_for_clarification_if_needed(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        gateway = self.api.app.state.integrations.gateway
        question = "Can you explain this?"
        with patch.object(gateway, "generate", wraps=gateway.generate) as generate:
            run = self.send(question)
            clarification = self.finished(run)
            self.assertEqual(clarification["status"], "completed", clarification)
            answer = "What topic do you mean?"
            self.assertEqual(clarification["result"]["answer"], answer)
            fragments = [event["detail"]["text"] for event in self.call("GET", run + "/events")
                         if event["kind"] == "answer_delta"]
            self.assertEqual("".join(fragments), answer)
            generate.assert_not_awaited()

            topic = "Explain the leaves of a binary tree."
            self.assertEqual(self.finished(self.send(topic))["status"], "completed")
            self.assertEqual(self.finished(self.send("Tell me more"))["status"], "completed")
            request = generate.await_args.kwargs
            self.assertIn("relevant conversation context", request["system"])
            self.assertIn(topic, request["prompt"])
            self.assertFalse(request["allow_external"])
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_local_chat_ignores_a_classifier_that_would_force_search(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        gateway = self.api.app.state.integrations.gateway
        original = Gateway.from_env({"MODEL_PROVIDER": "mock"}).generate
        classify = AsyncMock(return_value=SimpleNamespace(text='{"intent":"current"}', simulated=False))

        async def generate(**request):
            self.assertFalse(request["allow_external"])
            if request["agent"] == "research":
                return await classify(**request)
            return await original(**request)

        prompts = (
            "מה קורה?", "היי, מה נשמע?", "בוקר טוב, מה קורה היום?", "What's up?", "Hey there, how are you?",
            "למד אותי עץ בינארי", "אפשר ללמד אותי איך עובד עץ בינארי?",
            "Could you teach me about binary trees?", "Show me how binary search works",
            "תמציא לי סיפור על חדשות מהיום", "Write a poem about today's news",
            "מה חדש?", "Tell me more", "What should I learn today?", "What's the latest Python release? Don't browse.",
            'הודעה ״נשארו 6 כרטיסים במלאי.״ מה נאמר?',
            'The note says "Check online for the new bid." What did the sender request?',
            'The brief reads “Read https://press.example/bulletin”',
        )
        with patch.object(gateway, "settings", Gateway.from_env({"MODEL_PROVIDER": "local"}).settings), patch.object(gateway, "generate", generate):
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    conversation = self.call("POST", "/conversations", {"title": "Local chat"}, status=201)
                    self.chat = "/conversations/" + conversation["id"]
                    run = self.send(prompt)
                    self.assertEqual(self.approvals(), [])
                    result = self.finished(run)
                    self.assertEqual(result["status"], "completed", result)
                    self.assertNotEqual(result.get("strategy"), "research")
                    self.assertEqual(self.activity(run), [])
                    messages = self.call("GET", self.chat)["messages"]
                    self.assertEqual([row["role"] for row in messages], ["user", "assistant"])
                    self.assertEqual(messages[0]["content"], prompt)
        self.assertEqual(self.web.calls, [])
        classify.assert_not_awaited()

    def test_today_news_uses_only_current_relevant_evidence(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        today = datetime.now(timezone.utc).date()
        yesterday = today - timedelta(days=1)
        host = "bulletin.example.org"
        articles = {
            "tv": (date(2018, 1, 2), "ערוץ חדשות מהיום", "ערוץ הטלוויזיה שידר את הסרט מעבורת הכסף."),
            "archive": (yesterday, "עדכון חדשות", "העירייה פתחה גשר להולכי רגל בנמל הצפוני."),
            "today": (today, "עדכון חדשות", "העירייה פתחה קו מעבורת חדש לנמל הצפוני."),
            "other": (today, "עדכון חדשות", "העירייה פתחה קו מעבורת חדש לנמל הדרומי."),
        }
        general = "תספר לי חדשות מהיום"
        for question, paths, status in (
            (general, ["tv", "archive", "today"], 200),
            (general, ["tv", "archive"], 200),
            (general, [], 202),
            (general + " על הנמל הצפוני", ["other", "archive", "today"], 200),
        ):
            calls = []

            async def read(method, url, *, allowed_hosts, headers, **limits):
                target = urlsplit(url)
                calls.append(target.hostname)
                self.assertEqual((method, tuple(allowed_hosts)), ("GET", (target.hostname,)))
                self.assertNotIn("Authorization", headers)
                if target.hostname == "html.duckduckgo.com":
                    self.assertEqual(parse_qs(target.query)["q"], [question])
                    body = "".join(f'<a class="result__a" href="https://{host}/{path}">{articles[path][1]}</a>'
                                   for path in paths)
                    return HTTPResponse(status, {"content-type": "text/html"}, body.encode(), url)
                self.assertEqual(target.hostname, host)
                day, title, passage = articles[target.path.lstrip("/")]
                body = (f'<head><title>{title}</title><meta property="article:published_time" content="{day}"></head>'
                        f'<article><time datetime="{day}">{day}</time><p>{day} · {passage}</p></article>')
                return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

            with self.subTest(paths=paths, status=status), patch.object(self.web, "request", read):
                conversation = self.call("POST", "/conversations", {"title": "News"}, status=201)
                self.chat = "/conversations/" + conversation["id"]
                run = self.send(question)
                result = self.finished(run)
                self.assertEqual(result["status"], "completed", result)
                chat = self.call("GET", self.chat)
                answer = chat["messages"][-1]["content"]
                sources = chat["runs"][-1].get("web_sources", [])
                if "today" in paths:
                    self.assertIn(articles["today"][2], answer)
                    self.assertIn(f"https://{host}/today", answer)
                    self.assertEqual([row["url"] for row in sources], [f"https://{host}/today"])
                else:
                    self.assertIn("לא הצלחתי לאמת", answer)
                    self.assertEqual(sources, [])
                for rejected in ("tv", "archive", "other"):
                    self.assertNotIn(articles[rejected][2], answer)
                self.assertTrue(calls)
                self.assertTrue(set(calls) <= {"html.duckduckgo.com", host}, calls)

    def test_hebrew_rain_uses_the_direct_open_meteo_route_first(self):
        question = "ירד היום גשם בגן יבנה?"
        day = datetime.now(timezone.utc).date().isoformat()
        geocoding = {"results": [{"name": "גן יבנה", "country_code": "IL", "latitude": 31.8, "longitude": 34.7}]}
        forecast = {
            "current": {"time": day + "T02:15", "temperature_2m": 21}, "current_units": {"temperature_2m": "°C"},
            "daily": {"time": [day], "temperature_2m_min": [15], "temperature_2m_max": [22]},
            "daily_units": {"temperature_2m_min": "°C", "temperature_2m_max": "°C"},
            "hourly": {"time": [f"{day}T{hour:02}:00" for hour in range(4)], "rain": [8, 1, 0.5, 9]},
            "hourly_units": {"rain": "mm"},
        }
        hosts = ["geocoding-api.open-meteo.com", "api.open-meteo.com"]
        calls = []

        async def read(method, url, *, allowed_hosts, headers, **limits):
            target = urlsplit(url)
            calls.append(target.hostname)
            self.assertEqual((method, tuple(allowed_hosts)), ("GET", (target.hostname,)))
            self.assertNotIn("Authorization", headers)
            if target.hostname == hosts[0]:
                self.assertEqual(parse_qs(target.query)["name"], ["גן יבנה"])
                payload = geocoding
            else:
                self.assertEqual(target.hostname, hosts[1])
                self.assertEqual(parse_qs(target.query)["hourly"], ["rain"])
                payload = forecast
            return HTTPResponse(200, {"content-type": "application/json"}, json.dumps(payload).encode(), url)

        with patch.object(self.web, "request", read):
            run = self.send(question)
            result = self.finished(run)
        search = self.direct_search(result)
        self.assertEqual(search["arguments"]["query"], question)
        self.assertEqual(calls, hosts)
        answer = result["result"]["answer"]
        self.assertIn("1.5 מ״מ", answer)
        self.assertIn("גן יבנה", answer)
        source, = result["result"]["sources"]
        self.assertEqual(urlsplit(source["url"]).hostname, hosts[1])
        self.assertIn(source["url"], answer)

    def test_disabled_profile_never_uses_another_projects_enabled_search(self):
        other = self.call("POST", "/projects", {"id": "other", "title": "Other"}, project="/api", status=201)
        foreign_project = "/api/projects/" + other["id"]
        self.profile(project=foreign_project)
        self.profile(enabled=False)
        result = self.finished(self.send(self.question))
        self.assertEqual(result["error"]["code"], "research_unavailable")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.call("GET", "/integrations", project=foreign_project)["approvals"], [])
        self.assertEqual(self.web.calls, [])

    def test_last_match_and_followup_reuse_only_the_immediately_preceding_public_search(self):
        self.finished(self.send("שמי אלון."))
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        data = json.dumps(schedule(datetime.now(timezone.utc))).encode()
        response = HTTPResponse(200, {"content-type": "application/json"}, data, sports.selection(question).url)
        with patch.object(self.web, "request", return_value=response) as read:
            result = self.finished(self.send(question))
        receipt = self.direct_search(result)
        self.assertEqual(read.await_args.args[:2], ("GET", sports.selection(question).url))
        self.assertNotIn("אלון", repr(read.await_args))
        self.assertEqual(receipt["arguments"]["query"], question)
        self.assertIn("מול ריאל מדריד", result["result"]["answer"])
        followup = "ומול מי?"
        with patch.object(self.web, "request", side_effect=NetworkDenied("policy rejected request")) as blocked:
            failed = self.finished(self.send(followup))
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn("אלון", repr(blocked.await_args_list))
        receipt = failed["plan"]["web_search"]
        self.assertEqual(receipt["arguments"], {"query": f"{question} {followup}", "limit": 4, "sources": [], "adaptive": True})
        self.assertEqual(self.call("GET", self.chat)["messages"][-1]["content"], followup)
        # Failure breaks public context continuity even when an older search succeeded.
        self.assertNotEqual(self.finished(self.send(followup)).get("strategy"), "research")
        self.assertEqual(self.web.calls, [])
        self.assertEqual(self.approvals(), [])

    def test_changed_public_condition_is_pinned_to_this_conversation_and_reviewed(self):
        self.profile()
        question = "What are the current opening hours of Cedar Observatory on Sundays?"
        correction = "What about Saturdays instead of Sundays?"
        page = "https://en.wikipedia.org/wiki/Cedar_Observatory"
        day = datetime.now(timezone.utc).date().isoformat()

        async def observatory(method, url, *, allowed_hosts, headers, **options):
            self.web.calls.append(url)
            self.assertEqual((method, tuple(allowed_hosts)), ("GET", ("en.wikipedia.org",)))
            self.assertNotIn("Authorization", headers)
            if urlsplit(url).path == "/w/api.php":
                media = "application/json"
                body = b'{"query":{"search":[{"title":"Cedar Observatory","snippet":"Opening hours"}]}}'
            else:
                self.assertEqual(url, page)
                media = "text/html"
                body = (f"<title>Cedar Observatory</title><p>As of {day}, Cedar Observatory's opening hours "
                        "are 10:00–17:00 on Sundays and 12:00–20:00 on Saturdays.</p>").encode()
            return HTTPResponse(200, {"content-type": media}, body, url)

        original = self.send(question)
        with patch.object(self.web, "request", observatory):
            self.call("POST", "/integrations/approvals/" + original.rsplit("/", 1)[1] + "/decision",
                      {"approve": True}, role="ADMIN")
            first = self.finished(original)
        self.assertEqual(first["status"], "completed", first)
        self.assertEqual([source["url"] for source in first["result"]["sources"]], [page])
        count = len(self.web.calls)

        # A different project starts with the same operator and an enabled web
        # profile, but never receives the first project's query or source name.
        other = self.call("POST", "/projects", {"id": "schedule", "title": "Schedule"}, project="/api", status=201)
        other_path = "/api/projects/" + other["id"]
        self.profile(project=other_path)
        foreign_chat = self.call("POST", "/conversations", {"title": "Times"}, project=other_path, status=201)
        foreign_run = self.call("POST", "/conversations/" + foreign_chat["id"] + "/messages",
                                {"prompt": correction}, project=other_path, status=202)
        self.assertNotEqual((foreign_run.get("plan") or {}).get("strategy"), "research")
        self.assertEqual(self.call("GET", "/integrations", project=other_path)["approvals"], [])
        self.assertEqual(len(self.web.calls), count)

        # Enable standing project approval. Replacing one condition still
        # requires the operator to review the new query.
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True, "expanded_discovery": True},
                  role="ADMIN")
        followup = self.send(correction)
        updated = self.call("GET", followup)
        self.assertTrue(updated["plan"]["individual_query_review"])
        review = updated["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertEqual(review["arguments"]["query"], question.replace("Sundays", "Saturdays"))
        self.assertEqual(len(self.web.calls), count)
        with patch.object(self.web, "request", observatory):
            self.call("POST", "/integrations/approvals/" + review["id"] + "/decision",
                      {"approve": True}, role="ADMIN")
            revised = self.finished(followup)
        self.assertEqual(revised["status"], "completed", revised)
        self.assertIn("12\\:00–20\\:00 on Saturdays", revised["result"]["answer"])
        self.assertEqual([source["url"] for source in revised["result"]["sources"]], [page])

    def test_approved_schedule_is_cited_before_general_search(self):
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        url = sports.selection(question).url
        async def request(method, target, *, headers, allowed_hosts, **opts):
            self.assertEqual(method, "GET")
            self.assertNotIn("Authorization", headers)
            self.assertEqual((tuple(allowed_hosts), target), ((sports.HOST,), url))
            self.assertLessEqual(opts["max_bytes"], 524_288)
            payload = json.dumps(schedule(datetime.now(timezone.utc))).encode()
            return HTTPResponse(200, {"content-type": "application/json"}, payload, target)

        with patch.object(self.web, "request", wraps=request) as read:
            run = self.send(question)
            result = self.finished(run)
        read.assert_awaited_once()
        self.assertEqual(result["status"], "completed", result.get("error"))
        answer = result["result"]["answer"]
        self.assertIn("כבשה 3 שערים וספגה שני שערים", answer)
        self.assertIn("מול ריאל מדריד", answer)
        self.assertIn("[S1]", answer)
        self.assertIn(url, answer)
        self.assertIn({"reason": "independent_source_missing"}, result["result"]["research"]["assessment"]["gaps"])
        self.assertIn({"stage": "fetch", "host": sports.HOST}, self.activity(run))

    def test_unverified_schedule_does_not_cite_a_match_preview(self):
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        page = "https://football.example.com/preview"
        calls = []

        async def request(method, target, **options):
            calls.append(target)
            if target == sports.selection(question).url:
                return HTTPResponse(503, {}, b"", target)
            if len(calls) == 2:
                body = f'<a class="result__a" href="{page}">Match preview</a>'.encode()
            elif target == page:
                body = b"<p>The final score has yet to be confirmed.</p>"
            else:
                return HTTPResponse(503, {}, b"", target)
            return HTTPResponse(200, {"content-type": "text/html"}, body, target)

        with patch.object(self.web, "request", request):
            result = self.finished(self.send(question))
        self.assertEqual(len(calls), 3)
        self.assertEqual((calls[0], calls[-1]), (sports.selection(question).url, page))
        self.assertEqual(urlsplit(calls[1]).hostname, "html.duckduckgo.com")
        self.assertEqual(result["status"], "completed")
        answer = result["result"]["answer"]
        self.assertIn("לא הצלחתי לאמת", answer)
        self.assertEqual(result["result"]["sources"], [])
        self.assertNotIn(page, answer)
        self.assertNotIn(sports.HOST, answer)

    def test_custom_discovery_profile_gets_no_new_destination(self):
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        self.profile(config={"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True})
        run = self.send(question)
        pending = self.call("GET", "/integrations")["approvals"][0]
        self.assertNotIn(sports.HOST, str(pending["destinations"]))
        with patch.object(self.web, "request", return_value=HTTPResponse(202, {"content-type": "text/html"}, b"", "")) as send:
            self.call("POST", "/integrations/approvals/" + pending["id"] + "/decision", {"approve": True}, role="ADMIN")
        result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["result"]["sources"], [])
        self.assertEqual(send.call_count, 1)


class ResearchSourceBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_planner_can_only_select_a_whole_public_name_already_in_the_question(self):
        from integrations.secondary_discovery import bound_article, wiki_query_scope

        gateway = SimpleNamespace(settings=SimpleNamespace(provider="local"), generate=AsyncMock())
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        goal = "What time does Silver Canyon close in June?"
        for topic, accepted in (("Silver Canyon", True), ("Canyo", False), ("Invented", False),
                                ("https://unknown.example/", False), (42, False), ("", False)):
            with self.subTest(topic=topic):
                selected = []
                gateway.generate.return_value = SimpleNamespace(
                    text=json.dumps({"sources": 3, "subject": topic}), simulated=False, truncated=False)
                await research_source_limit(goal, gateway, capacity, ResearchLimits(), select_subject=selected.append)
                self.assertEqual(selected, ["Silver Canyon"] if accepted else [])
                self.assertFalse(gateway.generate.call_args.kwargs["allow_external"])
                self.assertEqual(gateway.generate.call_args.kwargs["prompt"], goal)
        valid = wiki_query_scope("Silver Canyon")
        self.assertEqual(bound_article(goal, [valid], "legacy"), "Silver Canyon")
        for other in ([], [valid + " extra"], [wiki_query_scope("Lake")], [valid, wiki_query_scope("June")]):
            self.assertIsNone(bound_article(goal, other, "legacy"))
        self.assertIsNone(bound_article("Where is my account Silver Canyon?", [valid], "legacy"))

    async def test_instant_and_weak_lookup_save_the_optional_source_planning_call(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(provider="local"), generate=AsyncMock())
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        limits = ResearchLimits(pages=5)
        for strength in ("instant", "weak"):
            count = await research_source_limit("Current tide?", gateway, capacity, limits, strength=strength)
            self.assertGreaterEqual(count, 2)
            self.assertLessEqual(count, 3)
        gateway.generate.assert_not_awaited()

    async def test_only_bounded_local_integer_decisions_change_the_budget(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        limits = ResearchLimits(pages=5)
        question = "What is the latest bird count?"
        for output, expected in (({"sources": 5}, 5), ({"sources": 2}, 2), ({"sources": False}, 4),
                                 ({"sources": 6}, 4), ({"sources": 1}, 4), ({"sources": 4, "url": "x"}, 4)):
            with self.subTest(output=output):
                gateway.generate.return_value = SimpleNamespace(text=json.dumps(output), simulated=False)
                self.assertEqual(await research_source_limit(question, gateway, capacity, limits), expected)
                self.assertFalse(gateway.generate.call_args.kwargs["allow_external"])
                capacity.require_space()

    async def test_operator_limit_applies_with_planning_disabled(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        limits = ResearchLimits(pages=1, model_calls=0)
        question = "Compare current ferry prices and departure times in Northport and Southport for this weekend."
        self.assertEqual(await research_source_limit(question, gateway, capacity, limits), 1)
        for maximum in (1, 2):
            fixed = ResearchLimits(pages=maximum)
            self.assertEqual(await research_source_limit(question, gateway, capacity, fixed), maximum)
        gateway.generate.assert_not_awaited()


class GroundedAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def test_which_question_requires_the_requested_kind_of_answer(self):
        gateway = SimpleNamespace(generate=AsyncMock())
        for returned, expected in (("person", False), ("building", True), (None, False)):
            answer = "City Hall won." if expected else "The architect was Maya."
            claim = {"text": answer, "quote": answer}
            verdict = {"supported": True, "requested_kind": "building", "answered_kind": returned}
            gateway.generate.return_value = SimpleNamespace(text=json.dumps(verdict), simulated=False)
            self.assertEqual(await _supports_answer(gateway, "Which building won?", [claim], None), expected)

    async def test_wrapped_source_restores_verbatim_quote_only_for_matching_words(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        source = {"id": "S1", "excerpt": "Published figures show\nseventeen arrivals.", "retrieved_at": "2026-12-01"}
        for quote, accepted in (("figures show seventeen arrivals", True), ("figures show eleven arrivals", False)):
            row = {"text": "Seventeen arrivals.", "source": "S1", "quote": quote}
            gateway.generate.return_value = SimpleNamespace(text=json.dumps({"claims": [row]}), simulated=False)
            result = await _model_claims(gateway, "How many arrivals?", [source])
            self.assertEqual(bool(result), accepted)
            if result:
                self.assertEqual(result[0]["quote"], "figures show\nseventeen arrivals")

    async def test_changed_score_requires_evidence_for_the_reported_number(self):
        quote = "Barcelona conceded 2 goals in their last match on December 1."
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        source = {"id": "S1", "excerpt": quote, "retrieved_at": "2026-12-01T11:00:00+00:00"}
        for answer, expected in (("Barcelona conceded 2 goals.", True), ("Barcelona conceded 9 goals.", False)):
            row = {"text": answer, "source": "S1", "quote": quote}
            gateway.generate.return_value = SimpleNamespace(text=json.dumps({"claims": [row]}), simulated=False)
            result = await _model_claims(gateway, "How many goals did Barcelona concede?", [source])
            self.assertEqual(bool(result), expected)
            payload = json.loads(gateway.generate.call_args.kwargs["prompt"])
            self.assertIn("as_of_utc", payload)
            self.assertEqual(payload["evidence"][0]["retrieved_at"], source["retrieved_at"])
