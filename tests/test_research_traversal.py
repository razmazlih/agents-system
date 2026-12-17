"""Run direct searches and individually reviewed source reads through chat with an in-memory HTTPS fixture."""

import hashlib
from html import escape
import json
import secrets
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from backend.app import create_app
from integrations.net import HTTPResponse
from integrations.research_plan import refinement
from integrations.wiki_articles import WIKIMEDIA_HEADERS


QUESTION = "Search online for the harvest count in the Ambergrove census"
INDEX = "https://archive.example.com/collections"
GUIDE = "https://archive.example.com/census-guide"
PAPER = "https://journal.example.org/harvest-record"
ANNEX = "https://journal.example.org/annex"
SECONDARY = "https://mwmbl.org/api/v1/search/?s=Ambergrove+census"
TOPIC = "Ambergrove harvest census"
ANSWER = "The Ambergrove census recorded a harvest count of 137 crates."


def link(url, label):
    return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'


class Archive:
    def __init__(self):
        self.requests = []
        self.seed = INDEX
        self.pages = {
            INDEX: f'<p>See our index.</p>{link("/census-guide", TOPIC)}',
            GUIDE: '<p>Consult the original publication.</p>'
                   + link(INDEX + "#top", TOPIC)
                   + link(PAPER, TOPIC + " publication"),
            PAPER: f'<title>Census findings</title><p>{ANSWER}</p>{link(ANNEX, TOPIC + " annex")}',
        }

    @property
    def page_requests(self):
        return [url for url in self.requests if urlsplit(url).hostname != "html.duckduckgo.com" and url != SECONDARY]

    async def request(self, method, url, *, allowed_hosts, headers, body, **limits):
        self.requests.append(url)
        host = urlsplit(url).hostname
        if tuple(allowed_hosts) != (host,) or method != "GET" or body is not None or set(headers) != {"Accept"}:
            raise AssertionError("Expected an exact-host credential-free GET")
        if host == "html.duckduckgo.com":
            if parse_qs(urlsplit(url).query).get("q") not in ([QUESTION], [refinement(QUESTION, adaptive=True)]):
                raise AssertionError("Unexpected public search query")
            html = f'<a class="result__a" href="{self.seed}">Archive index</a>'
            status = 200
        elif url == SECONDARY:
            return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
        elif url in self.pages:
            html = self.pages[url]
            status = 200
        else:
            html, status = "", 404
        return HTTPResponse(status, {"content-type": "text/html"}, html.encode(), url)


class ResearchTraversalTests(TestCase):
    def setUp(self):
        self.transport = Archive()
        token = secrets.token_urlsafe(32)
        settings = {"DATA_DIR": self.enterContext(TemporaryDirectory()), "MODEL_PROVIDER": "mock",
                    "ADMIN_TOKEN": token, "OPERATOR_TOKEN": secrets.token_urlsafe(32),
                    "VIEWER_TOKEN": secrets.token_urlsafe(32)}
        self.app = create_app(settings, integration_transport=self.transport)
        self.api = self.enterContext(TestClient(self.app, headers={"Authorization": "Bearer " + token}))
        conversation = self.call("POST", "/conversations", {"title": "Archive research"}, status=201)
        self.chat = "/conversations/" + conversation["id"]

    def call(self, method, route, body=None, *, status=200):
        response = self.api.request(method, "/api/projects/default" + route, json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def send(self, query):
        run = self.call("POST", self.chat + "/messages", {"prompt": query}, status=202)
        return self.chat + "/runs/" + run["id"]

    def direct(self, query):
        route = self.send(query)
        deadline = time.monotonic() + 5
        while True:
            run = self.call("GET", route)
            self.assertNotIn("approval", run.get("plan") or {})
            if run["status"] not in {"queued", "running"} or time.monotonic() >= deadline:
                break
            time.sleep(.02)
        self.assertEqual(run["status"], "completed", run.get("error"))
        search = run["plan"]["web_search"]
        self.assertEqual((search["integration"], search["status"]), ("chat-web", "completed"))
        self.assertEqual(search["arguments"]["query"], query)
        research = run["result"]["research"]
        self.assertEqual(research["mode"], "direct")
        self.assertNotIn("approval", research)
        events = [e["kind"] for e in self.call("GET", route + "/events")]
        self.assertIn("research.activity", events)
        self.assertNotIn("research.review", events)
        self.assertNotIn(run["id"], {item["id"] for item in self.call("GET", "/integrations")["approvals"]})
        return run

    def approve(self, query):
        route = self.send(query)
        review = self.call("GET", route)["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertEqual(self.transport.requests, [])
        receipt = self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        self.assertEqual(receipt["status"], "completed", receipt.get("error"))
        return receipt["result"], self.call("GET", route)["result"]

    def test_two_hops_cite_original_with_parent_and_body_hash(self):
        self.transport.pages[INDEX] += (
            link("https://127.0.0.1/private", TOPIC) + link("http://public.example.com/insecure", TOPIC)
            + link("https://person@public.example.com/private", TOPIC)
            + '<div hidden>' + link("https://metrics.example.com/hidden", TOPIC) + "</div>"
        )
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(self.transport.page_requests, [INDEX, GUIDE, PAPER])
        sources = {row["url"]: row for row in chat["sources"]}
        self.assertEqual((sources[PAPER]["discovered_from"], sources[PAPER]["depth"]), (GUIDE, 2))
        self.assertEqual((sources[GUIDE]["discovered_from"], sources[GUIDE]["depth"]), (INDEX, 1))
        self.assertEqual(sources[PAPER]["sha256"], hashlib.sha256(self.transport.pages[PAPER].encode()).hexdigest())
        self.assertIn(ANSWER, sources[PAPER]["excerpt"])
        self.assertIn(ANSWER, chat["answer"])
        self.assertIn(f"[{sources[PAPER]['id']}]", chat["answer"])
        self.assertIn(PAPER, chat["answer"])
        self.assertNotIn(ANNEX, chat["answer"])
        latest = self.call("GET", self.chat)["runs"][-1]
        self.assertIn(PAPER, [source["url"] for source in latest["web_sources"]])

    def test_failed_followups_count_toward_global_page_budget(self):
        targets = [f"https://archive.example.com/harvest-{n}" for n in range(20)]
        self.transport.pages[INDEX] = "<p>Catalog references only.</p>" + "".join(
            link(target, TOPIC + " bulletin") for target in targets
        )
        chat = self.direct(QUESTION)["result"]
        attempts = self.transport.page_requests[1:]
        self.assertEqual(len(attempts), 4)
        self.assertEqual(len(set(attempts)), 4)
        self.assertTrue(set(attempts).issubset(targets))
        self.assertEqual(chat["research"]["unavailable"], 4)
        self.assertEqual([row["url"] for row in chat["sources"]], [INDEX])
        self.assertIn("could not verify", chat["answer"])
        self.assertNotIn(ANSWER, chat["answer"])

    def test_high_relevance_link_after_directory_entries_is_included(self):
        # More than the 32 retained links on a crowded directory. Visibility
        # and the destination policy still apply to later high-scoring links.
        directory = "".join(link(f"/archive-{n}", f"Archive {n}") for n in range(60))
        directory += (link("https://internal.local/private", TOPIC + " publication")
                      + link("https://inbox.example/token?session=synthetic", TOPIC + " count")
                      + '<span hidden>' + link("https://ads.example/promo", TOPIC + " count") + '</span>')
        self.transport.pages[INDEX] = "<p>Publication directory.</p>" + directory + link(PAPER, TOPIC + " count")
        chat = self.direct(QUESTION)["result"]
        self.assertIn(PAPER, self.transport.page_requests[1:])
        self.assertTrue(set(self.transport.page_requests).issubset({INDEX, PAPER, ANNEX}))
        self.assertLessEqual(len(self.transport.page_requests[1:]), 4)
        self.assertIn(PAPER, {row["url"] for row in chat["sources"]})
        self.assertIn(ANSWER, chat["answer"])

    def test_find_the_requested_detail_before_spending_the_allowance_on_other_publishers(self):
        self.call("POST", "/integrations/chat-search/policy", {
            "enabled": True, "follow_links": True, "pasted_sources": True, "linked_sites": True})
        self.transport.pages[INDEX] = (link(GUIDE, "Ambergrove harvest census")
                                       + "".join(link(f"https://news-{i}.example.com/bulletin",
                                                      "Archive collections report") for i in range(6)))
        self.direct("What was the Ambergrove harvest count starting from " + INDEX + " ?")
        self.assertEqual(self.transport.page_requests[:3], [INDEX, GUIDE, PAPER])

    def test_pasted_page_links_and_redirects_cannot_transmit_private_path_fields(self):
        self.call("POST", "/integrations/chat-search/policy", {
            "enabled": True, "follow_links": True, "pasted_sources": True, "linked_sites": True})
        self.transport.pages[INDEX] = (link(PAPER + "%253Faccess_key%253Ddemo", TOPIC + " count")
                                       + link(GUIDE, TOPIC + " report"))
        request = self.transport.request

        async def read(method, url, **options):
            if url == GUIDE:
                self.transport.requests.append(url)
                return HTTPResponse(302, {"location": "/archive;signature=demo"}, b"", url)
            return await request(method, url, **options)

        self.transport.request = read
        self.direct("What was the Ambergrove harvest count starting from " + INDEX + " ?")
        self.assertEqual(self.transport.requests, [INDEX, GUIDE])

    def test_existing_expanded_standing_consent_keeps_links_unvisited(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True, "expanded_discovery": True})
        run = self.direct(QUESTION)
        self.assertEqual(self.transport.page_requests, [INDEX])
        self.assertEqual([row["url"] for row in run["result"]["sources"]], [INDEX])

    def test_local_navigation_ranks_only_validated_choices_under_the_existing_allowance(self):
        self.call("POST", "/integrations/chat-search/policy", {
            "enabled": True, "follow_links": True, "pasted_sources": True, "linked_sites": True})
        self.transport.pages[INDEX] = "<p>Welcome to the archive.</p><nav>" + "".join(
            link(f"/record/{i}", "Ambergrove harvest census preview") for i in range(5)
        ) + link(GUIDE, "Census final results") + link("/secret?key=t", "Private census") + "</nav>"
        self.model_for("No source has reported a confirmed total.")
        gateway = self.app.state.integrations.gateway
        original = gateway.generate
        seen = []

        async def choose(**args):
            data = json.loads(args["prompt"])
            if "navigation" not in data:
                return await original(**args)
            self.assertFalse(args["allow_external"])
            self.assertNotIn("secret", args["prompt"])
            seen.append(data["navigation"])
            wanted = next(x["id"] for x in seen[-1] if x["title"] == "Census final results")
            return SimpleNamespace(text=json.dumps({"id": wanted}), simulated=False, truncated=False)

        gateway.generate = choose
        self.direct("What is the final harvest count for Ambergrove starting from " + INDEX + " ?")
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.transport.page_requests[:2], [INDEX, GUIDE])
        self.assertLessEqual(len(self.transport.page_requests), 5)

        # The strongest lead is unavailable. Take the next validated lead
        # without a second model decision or an extra network allowance.
        async def fallback(**args):
            data = json.loads(args["prompt"])
            if "navigation" not in data:
                return await original(**args)
            seen.append(data["navigation"])
            alternate = next(x["id"] for x in seen[-1] if x["title"] == "Census final results")
            missing = next(x["id"] for x in seen[-1] if x["path"] == "/record/4")
            return SimpleNamespace(text=json.dumps({"id": missing, "alternate": alternate}),
                                   simulated=False, truncated=False)

        self.transport.requests.clear()
        gateway.generate = fallback
        self.direct("Find the harvest count for Ambergrove starting from " + INDEX + " ?")
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.transport.page_requests[:3], [INDEX, "https://archive.example.com/record/4", GUIDE])
        self.assertLessEqual(len(self.transport.page_requests), 5)

        async def invalid(**args):
            if "navigation" in json.loads(args["prompt"]):
                return SimpleNamespace(text='{"id":true,"url":"https://other.example"}', simulated=False)
            return await original(**args)

        self.transport.requests.clear()
        gateway.generate = invalid
        self.direct("Find the harvest count for Ambergrove starting from " + INDEX + " ?")
        self.assertEqual(self.transport.page_requests[:2], [INDEX, "https://archive.example.com/record/0"])
        self.assertNotIn("https://other.example", self.transport.requests)

    def test_supplied_source_approval_reads_exact_url(self):
        report, _ = self.approve("Check " + INDEX)
        self.assertEqual(self.transport.requests, [INDEX])
        self.assertEqual([row["url"] for row in report["sources"]], [INDEX])

    def model_for(self, passage, *, misleading=None, malformed=None):
        verdicts = []

        async def generate(**args):
            if args["prompt"] == QUESTION:
                self.assertFalse(args["allow_external"])
                self.assertIn("sources", args["system"])
                return SimpleNamespace(text='{"sources":3}', simulated=False)
            prompt = json.loads(args["prompt"])
            if "claims" in prompt:
                self.assertEqual(prompt["question"], QUESTION)
                self.assertFalse(args["allow_external"])
                claims = prompt["claims"]
                verdicts.append([row["text"] for row in claims])
                supported = bool(claims) and all(row["text"] == passage and row["quote"] == passage for row in claims)
                reply = malformed if malformed is not None else {"supported": supported}
                if supported and malformed is None and "peer_0" in args["system"]:
                    peer_text = "Ambergrove harvest census returns list 137 crates of fruit."
                    for i, claim in enumerate(claims):
                        reply[f"peer_{i}"] = next((item["candidate"] for item in claim["other_publisher_passages"]
                                                    if item["quote"] == peer_text), -1)
            else:
                result = []
                candidates = [(passage, passage)]
                if misleading:
                    candidates.append(misleading)
                for claim, quote in candidates:
                    source = next((row for row in prompt["evidence"] if quote in row["excerpt"]), None)
                    if source:
                        result = [{"text": claim, "source": source["id"], "quote": quote}]
                        break
                reply = {"claims": result}
            return SimpleNamespace(text=json.dumps(reply), simulated=False)

        self.app.state.integrations.gateway = SimpleNamespace(
            settings=SimpleNamespace(routes={}, provider="local"), generate=generate,
        )
        return verdicts

    def test_unrelated_verbatim_number_cannot_stop_the_search(self):
        claim = "The harvest count was 52 crates."
        unrelated = "Volunteers surveyed 52 orchards in the Ambergrove census."
        self.transport.pages[INDEX] = f"<p>{unrelated}</p>" + link(PAPER, TOPIC + " publication")
        self.transport.pages[PAPER] = f"<p>{ANSWER}</p>"
        verdicts = self.model_for(ANSWER, misleading=(claim, unrelated))
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(self.transport.page_requests, [INDEX, PAPER])
        self.assertEqual(verdicts, [[claim], [ANSWER]])
        self.assertEqual(chat["research"]["method"], "local_model")
        self.assertIn(ANSWER, chat["answer"])
        self.assertNotIn(claim, chat["answer"])

    def test_malformed_support_verdict_keeps_excerpts_and_marks_answer_unverified(self):
        self.transport.pages[INDEX] = f"<p>{ANSWER}</p>"
        for verdict in ({"supported": "true"}, {"supported": 1}, {"supported": True, "extra": "ignore"}):
            with self.subTest(verdict=verdict):
                self.transport.requests.clear()
                calls = self.model_for(ANSWER, malformed=verdict)
                chat = self.direct(QUESTION)["result"]
                self.assertEqual(calls, [[ANSWER]])
                self.assertEqual(chat["research"]["method"], "extractive")
                self.assertIn("could not verify", chat["answer"])
                self.assertIn(ANSWER, chat["answer"])
                self.assertIn(INDEX, chat["answer"])

    def test_anchored_model_answer_stops_before_a_deeper_link(self):
        self.transport.pages[INDEX] = "<p>Ambergrove harvest census returns list 137 crates of fruit.</p>" + link(
            "https://records.independent.org/census-guide", TOPIC)
        guide = "https://records.independent.org/census-guide"
        self.transport.pages[guide] = f"<p>{ANSWER}</p>" + link(PAPER, TOPIC + " annex")
        self.model_for(ANSWER)
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(self.transport.page_requests, [INDEX, guide])
        self.assertEqual(chat["research"]["method"], "local_model")
        self.assertIn(ANSWER, chat["answer"])
        self.assertNotIn(PAPER, chat["answer"])

    def test_followup_rechecks_the_same_anchor_after_reprints_without_resynthesizing(self):
        # The same publisher text at a new URL cannot justify another interpretation
        # or an independent citation. A different account still needs a fresh verdict.
        peer = "https://survey.example/results"
        reprint = "https://copy.example/digest"
        shared = (f"<title>Survey</title><p>{ANSWER}</p>" + link(reprint, TOPIC + " publication")
                  + link(peer, TOPIC))
        self.transport.pages[INDEX] = self.transport.pages[reprint] = shared
        self.transport.pages[peer] = "<p>Ambergrove harvest census returns list 137 crates of fruit.</p>"
        verdicts = self.model_for(ANSWER)
        gateway = self.app.state.integrations.gateway
        original = gateway.generate
        syntheses = []

        async def generate(**args):
            if args["prompt"] != QUESTION and "evidence" in json.loads(args["prompt"]):
                syntheses.append(args["prompt"])
            return await original(**args)

        gateway.generate = generate
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(self.transport.page_requests, [INDEX, reprint, peer])
        ledger = chat["research"]["assessment"]
        self.assertEqual(ledger["status"], "supported")
        finding, = ledger["findings"]
        origins = {s["id"]: s["url"] for s in chat["sources"]}
        self.assertEqual(origins[finding["source"]], INDEX)
        self.assertEqual(origins[finding["corroboration"]["source"]], peer)
        self.assertEqual(len(syntheses), 1)
        self.assertEqual(verdicts, [[ANSWER], [ANSWER]])

    def test_new_evidence_can_veto_a_previously_accepted_claim_with_one_call_left(self):
        from decimal import Decimal
        from integrations.research_plan import ResearchLimits
        from models.budget import Usage

        self.app.state.integrations.research_limits = ResearchLimits(model_calls=3)
        self.transport.pages[INDEX] = f"<p>{ANSWER}</p>" + link(PAPER, TOPIC + " erratum")
        self.transport.pages[PAPER] = "<p>The Ambergrove census withdrew its original harvest count.</p>"
        self.model_for(ANSWER)
        gateway = self.app.state.integrations.gateway
        original = gateway.generate
        actions = []

        async def generate(**args):
            if args["prompt"] == QUESTION:
                return await original(**args)
            use = Usage(12, 5, Decimal(0))
            args["budget"].reserve(use)
            args["budget"].settle(use, use)
            content = json.loads(args["prompt"])
            actions.append("review" if "claims" in content else "synthesis")
            if "claims" in content and "withdrew" in args["prompt"]:
                return SimpleNamespace(text='{"supported":false}', simulated=False)
            return await original(**args)

        gateway.generate = generate
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(actions, ["synthesis", "review", "review"])
        self.assertEqual(chat["research"]["assessment"]["status"], "partial")
        self.assertEqual(chat["research"]["method"], "extractive")
        self.assertIn("could not verify", chat["answer"])

    def test_single_citation_can_select_a_linked_publication_using_different_words(self):
        # The index matches the question word for word. Only the original publication answers it.
        passage = "Surveyors recorded 137 crates."
        self.transport.pages[INDEX] = f"<p>{QUESTION}</p>" + link(PAPER, TOPIC + " publication")
        self.transport.pages[PAPER] = f"<p>{passage}</p>"
        self.model_for(passage)
        profile = {"search_provider": "duckduckgo", "discover_sources": True, "allowed_hosts": []}
        self.call("POST", "/integrations", {"id": "archive", "kind": "web", "config": profile}, status=201)
        self.call("POST", "/integrations/archive/state", {"enabled": True})
        review = self.call("POST", "/integrations/research",
                           {"integration": "archive", "query": QUESTION, "limit": 1}, status=202)
        receipt = self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        self.assertEqual(receipt["status"], "completed", receipt.get("error"))
        self.assertEqual(self.transport.page_requests, [INDEX, PAPER])
        report = receipt["result"]
        self.assertEqual(report["method"], "local_model")
        self.assertEqual([(row["id"], row["url"]) for row in report["sources"]], [("S1", PAPER)])
        self.assertIn(passage + " [S1]", report["report"])

    def test_large_valid_sources_keep_complete_provenance_in_chat_and_report(self):
        seed = "https://archive.example.com/" + "a" * 1900
        papers = ["https://journal.example.org/harvest-" + str(n) + "b" * 1850 for n in range(3)]
        self.transport.seed = seed
        self.transport.pages[seed] = "<p>Directory</p>" + "".join(link(url, TOPIC + " count") for url in papers)
        for url in papers:
            self.transport.pages[url] = ("<title>" + "א" * 215 + "</title><p>" + "נתון חשוב " * 115
                                         + "Ambergrove harvest census count search online</p>")
        chat = self.direct(QUESTION)["result"]
        self.assertEqual({row["url"] for row in chat["sources"]}, {seed, *papers})
        self.assertTrue(all(row["discovered_from"] == seed for row in chat["sources"] if row["url"] in papers))
        note, = self.call("GET", "/knowledge")
        self.assertEqual((note["id"], note["scope"], note["kind"]), (chat["research"]["note_id"], "private", "document"))
        for source in chat["sources"]:
            self.assertIn(source["url"], note["content"])
            self.assertIn(source["sha256"], note["content"])

    def test_unresolved_publisher_menu_uses_one_matching_sibling_inside_depth_limit(self):
        subject = "Willow Gardens"
        question = f"What is the current adult admission price for {subject}?"
        home = "https://venue.example.org/gallery"
        portal, details, deeper = (home + path for path in ("/portal", "/details", "/deeper"))
        sentence = f"{subject} adult admission price €18."
        papers = [f"https://press.example.org/record-{i}" for i in range(9)]
        website = "{{Infobox\n| website = " + home + "\n}}\n"
        citations = [(paper, question) for paper in papers]
        pages = {
            home: (f"<title>{subject}</title>" + link(portal, "Quick adult admission")
                   + link(details, "Detailed adult admission") + link(home + "/history", "History")
                   + '<div hidden>' + link(home + "/private", question) + '</div>'),
            portal: "<title>Portal</title><p>Sign in to continue.</p>",
            details: f"<title>{subject}</title><p>{sentence}</p>" + link(deeper, question),
        }

        async def read(method, url, *, allowed_hosts, headers, body, **options):
            self.transport.requests.append(url)
            parts = urlsplit(url)
            self.assertEqual((method, tuple(allowed_hosts), body), ("GET", (parts.hostname,), None))
            if parts.hostname == "en.wikipedia.org":
                self.assertEqual(headers, WIKIMEDIA_HEADERS)
                if "list" in parse_qs(parts.query):
                    payload = {"search": [{"title": subject, "snippet": "Public garden"}]}
                else:
                    markup = website + " ".join(
                        "<ref>{{cite web|url=" + url + "|title=" + title + "}}</ref>" for url, title in citations)
                    payload = {"pages": [{"title": subject, "pageid": 432, "ns": 0,
                                         "extract": "A public garden.",
                                         "extlinks": [{"url": u} for u in [home, *papers]],
                                         "revisions": [{"slots": {"main": {"content": markup}}}]}]}
                return HTTPResponse(200, {"content-type": "application/json"},
                                    json.dumps({"query": payload}).encode(), url)
            self.assertEqual(set(headers), {"Accept"})
            if parts.hostname in {"html.duckduckgo.com", "www.bing.com"}:
                return HTTPResponse(503, {}, b"", url)
            self.assertTrue(url in pages or url in papers, url)
            return HTTPResponse(200, {"content-type": "text/html"},
                                pages.get(url, "<p>Opening ceremony.</p>").encode(), url)

        self.transport.request = read
        chat = self.direct(question)["result"]
        self.assertEqual([u for u in self.transport.requests if u.startswith(home)], [home, portal, details])
        page = next(row for row in chat["sources"] if row["url"] == details)
        self.assertEqual((page["discovered_from"], page["depth"]), (home, 2))
        assessment = chat["research"]["assessment"]
        self.assertEqual(assessment["status"], "partial")
        finding, = assessment["findings"]
        self.assertEqual((finding["source"], finding["quote"]), (page["id"], sentence))

        # When no literal site URL is supplied, the local model may choose a
        # cited deep link. A separately useful publisher must remain available.
        website = "{{Infobox\n| website = {{Official website}}\n}}\n"
        citations = [(paper, subject + " history") for paper in papers[:-1]]
        citations += [(home, "Gallery collection"), (papers[-1], "New admission prices")]
        self.model_for("No confirmed offer.")
        decisions = []
        decline = False

        async def select(**args):
            self.assertFalse(args["allow_external"])
            if args["prompt"] == question:
                return SimpleNamespace(text='{"sources":3}', simulated=False)
            data = json.loads(args["prompt"])
            if "candidates" in data:
                entry = next(item["id"] for item in data["candidates"] if item["publisher"] == "venue.example.org")
                result = {"ids": [entry], "entry": entry}
                decisions.append("entry")
            elif "navigation" in data:
                self.assertNotIn("private", args["prompt"])
                result = {"id": next(row["id"] for row in data["navigation"] if row["path"].endswith("/details"))}
                if decline:
                    result = {"id": -1, "alternate": -1}
                decisions.append("menu")
            else:
                result = {"claims": []}
            return SimpleNamespace(text=json.dumps(result), simulated=False)

        self.app.state.integrations.gateway.generate = select
        self.transport.requests.clear()
        result = self.direct(question)["result"]
        self.assertEqual(decisions, ["entry", "menu"])
        observed = [url for url in self.transport.requests if url in pages or url in papers]
        self.assertEqual(observed[:2], [home, details])
        self.assertIn(papers[-1], observed)
        self.assertFalse(set(papers[:-1]) & set(observed))
        self.assertNotIn(deeper, observed)
        self.assertEqual(result["research"]["assessment"]["status"], "partial")

        decline = True
        decisions.clear()
        self.transport.requests.clear()
        rejected = self.direct(question)["result"]
        self.assertEqual(decisions, ["entry", "menu"])
        self.assertEqual([url for url in self.transport.requests if url in pages or url in papers],
                         [home, papers[-1]])
        self.assertFalse(rejected["research"]["assessment"]["findings"])

    def wikipedia_fixture(self, *, full_text_available):
        titles = {"Citrus trees": 14, "Ambergrove census": 27}
        related = "Ambergrove census"
        page = "https://en.wikipedia.org/wiki/Ambergrove_census"
        stages = []
        references = [f"https://journal.example.org/harvest-{n}" for n in range(2)] + [PAPER, ANNEX]

        async def read(method, url, *, allowed_hosts, headers, body, max_bytes, **options):
            self.transport.requests.append(url)
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            self.assertEqual((method, tuple(allowed_hosts), body), ("GET", (parts.hostname,), None))
            if parts.hostname == "en.wikipedia.org":
                self.assertEqual(headers, WIKIMEDIA_HEADERS)
            else:
                self.assertEqual(set(headers), {"Accept"})
            if parts.hostname == "html.duckduckgo.com":
                self.assertEqual(query["q"], [QUESTION])
                stages.append("duckduckgo")
                return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
            if url == SECONDARY:
                stages.append("secondary search")
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            if url in references:
                stages.append(url)
                if full_text_available and url == references[0]:
                    corroboration = b"<p>Ambergrove harvest census returns list 137 crates of fruit.</p>"
                    return HTTPResponse(200, {"content-type": "text/html"}, corroboration, url)
                if url == PAPER:
                    return HTTPResponse(200, {"content-type": "text/html"}, f"<p>{ANSWER}</p>".encode(), url)
                return HTTPResponse(404, {}, b"", url)
            self.assertEqual((parts.hostname, parts.path), ("en.wikipedia.org", "/w/api.php"))
            if query.get("list") == ["search"]:
                stages.append("wiki search")
                payload = {"search": [{"title": title, "snippet": "Unverified preview"} for title in titles]}
            else:
                title, = query["titles"]
                record = {"title": title, "pageid": titles[title], "ns": 0}
                if query.get("exintro") == ["1"]:
                    stages.append("intro " + title)
                    self.assertIn("extlinks", query["prop"][0].split("|"))
                    record["extract"] = "Published surveys are listed below."
                    record["extlinks"] = [{"url": item} for item in references] if title == related else []
                else:
                    stages.append("full " + title)
                    self.assertEqual(title, related)
                    self.assertEqual(query["prop"], ["extracts"])
                    self.assertNotIn("exchars", query)
                    self.assertLessEqual(max_bytes, 192_000)
                    if not full_text_available:
                        return HTTPResponse(503, {}, b"", url)
                    record["extract"] = "Historical records. " * 700 + ANSWER
                payload = {"pages": [record]}
            return HTTPResponse(200, {"content-type": "application/json"}, json.dumps({"query": payload}).encode(), url)

        self.transport.request = read
        return page, stages, references

    def test_verified_wikipedia_full_text_precedes_external_references(self):
        page, stages, references = self.wikipedia_fixture(full_text_available=True)
        verdicts = self.model_for(ANSWER)
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(stages, ["duckduckgo", "secondary search", "wiki search", "intro Ambergrove census",
                                  "intro Citrus trees", "full Ambergrove census", references[0]])
        self.assertEqual(verdicts, [[ANSWER], [ANSWER]])
        self.assertEqual(chat["research"]["method"], "local_model")
        cited = next(row for row in chat["sources"] if row["url"] == page)
        self.assertIn(ANSWER, cited["excerpt"])
        self.assertIn(f"{ANSWER} [{cited['id']}]", chat["answer"])
        self.assertNotIn(PAPER, chat["answer"])

    def test_failed_wikipedia_full_text_leaves_three_attempts_for_references(self):
        page, stages, references = self.wikipedia_fixture(full_text_available=False)
        self.model_for(ANSWER)
        chat = self.direct(QUESTION)["result"]
        self.assertEqual(stages, ["duckduckgo", "secondary search", "wiki search", "intro Ambergrove census",
                                  "intro Citrus trees", "full Ambergrove census", *references[:3]])
        self.assertEqual(chat["research"]["unavailable"], 3)
        cited = next(row for row in chat["sources"] if row["url"] == PAPER)
        self.assertEqual((cited["discovered_from"], cited["depth"]), (page, 1))
        self.assertEqual(chat["research"]["method"], "local_model")
        self.assertIn(f"{ANSWER} [{cited['id']}]", chat["answer"])
