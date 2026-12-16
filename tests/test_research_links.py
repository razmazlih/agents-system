"""Research discovery extracts candidates from the single approved page read."""

import hashlib
import json
import unittest
from urllib.parse import parse_qs, quote, urlsplit

from integrations.net import public_resource_host
from integrations.research import extract_excerpt
from integrations.research_links import publisher_url
from integrations.research_plan import ResearchLimits, ResearchTrace
from integrations.public_sources import WebProvider
from integrations.research_relevance import discovery_match, explanatory_excerpt
from integrations.research_traversal import LinkFrontier, discovery_terms
from integrations.sdk import IntegrationError, validate_value
from integrations import public_discovery, secondary_discovery, wiki_articles
from tests.test_integration_providers import _ProviderTransport


class ResearchLinkTests(unittest.IsolatedAsyncioTestCase):
    url = "https://archive.example/guide/start"

    def provider(self, *, discover=False):
        return WebProvider({"search_provider": "duckduckgo", "allowed_hosts": ["archive.example"],
                            "discover_sources": discover})

    async def read(self, page, *, discover=False, media="text/html", rank_link=None):
        transport = _ProviderTransport((200, media, page.encode()))
        result = await self.provider(discover=discover).read_research_source(
            self.url, transport=transport, include_links=True, rank_link=rank_link,
        )
        self.assertEqual([(call[0], call[1]) for call in transport.calls], [("GET", self.url)])
        return result["links"]

    async def test_replacement_budget_requires_observed_failures_and_explicit_recovery_mode(self):
        self.assertEqual(ResearchLimits.from_env({}).recovery_reads, 4)
        self.assertEqual(ResearchLimits.from_env({"RELAY_RESEARCH_PAGES": "3"}).recovery_reads, 0)
        self.assertEqual(ResearchLimits.from_env({"RELAY_RESEARCH_PAGES": "3",
                                                "RELAY_RESEARCH_RECOVERY_READS": "2"}).recovery_reads, 2)
        with self.assertRaises(ValueError):
            ResearchLimits.from_env({"RELAY_RESEARCH_RECOVERY_READS": "5"})
        trace = ResearchTrace(ResearchLimits(pages=1), None, None)
        trace.activity("fetch")
        trace.recovery_limit = 2
        trace.recovering = True
        with self.assertRaises(IntegrationError):
            trace.activity("fetch")
        trace.failed_publisher_reads = 1
        trace.recovering = False
        with self.assertRaises(IntegrationError):
            trace.activity("fetch")
        trace.recovering = True
        trace.activity("fetch")
        with self.assertRaises(IntegrationError):
            trace.activity("fetch")
        self.assertEqual(trace.snapshot("page_budget")["recovery_reads"], 1)

    async def test_visible_relative_citations_keep_labels_deduplicate_and_respect_scope(self):
        page = """<head><base href="https://override.example/"></head>
        <a href="../papers/מקור#abstract">דוח <strong>שנתי</strong><span hidden>unrelated</span></a>
        <a href="/papers/מקור#details">Same publication</a>
        <nav><a href="/navigation">Navigation</a></nav>
        <footer><a href="/footer">Footer</a></footer>
        <div aria-hidden="true"><a href="/invisible">Invisible</a></div>
        <div style="color:red; DISPLAY : none !important"><a href="/ghost">Ghost</a></div>
        <a style="visibility: hidden" href="https://other.example/">Ghost</a>
        <a href="/image"><img src="/photo" alt="Image only"/></a>
        <a href="//journal.example/report">Journal report</a>"""
        expected = [{"url": "https://archive.example/papers/" + quote("מקור"), "title": "דוח שנתי"}]
        self.assertEqual(await self.read(page), expected)
        self.assertEqual(await self.read(page, discover=True),
                         expected + [{"url": "https://journal.example/report", "title": "Journal report"}])

    async def test_ranked_navigation_can_suggest_a_public_sibling_without_adding_page_evidence(self):
        page = """<nav>
            <a style="display: block" href="/archive/volume"><span>Orchard census</span></a>
            <a href="https://unknown.example/census">Orchard census</a>
            <a href="/archive/volume?token=x">Orchard census</a>
            <a hidden href="/hidden">Orchard census</a>
            <div aria-hidden="true"><a href="/private">Orchard census</a></div>
            <a href="/other">Contact</a>
            <template><a href="/template">Orchard census</a></template>
        </nav><nav hidden><a href="/inert">Orchard census</a></nav>
        <nav style="display:none"><a href="/concealed">Orchard census</a></nav>
        <div style="visibility:hidden">Orchard census counted 73 trees.</div>
        <p>Browse the library.</p>"""
        self.assertEqual(await self.read(page, discover=True), [])
        transport = _ProviderTransport((200, "text/html", page.encode()))
        result = await self.provider(discover=True).read_research_source(
            self.url, transport=transport, include_links=True, rank_link=LinkFrontier("Orchard census").score)
        self.assertEqual(result["text"], "Browse the library.")
        self.assertEqual(result["links"], [{"url": "https://archive.example/archive/volume", "title": "Orchard census"}])
        self.assertEqual(len(transport.calls), 1)

    async def test_untrusted_targets_excluded_even_with_open_discovery(self):
        page = "Public article " + "".join(f'<a href="{target}">bad</a>' for target in (
            "#abstract", "./start", "/report?token=synthetic", "https://user@journal.example/r",
            "https://127.0.0.1/r", "https://server.internal/r", "http://journal.example/r",
            "https://journal.example:8443/r", "javascript:void(0)", "https://[", "/with\nnewline",
            "/article" + "a" * 2048,
        )) + '<a href="/first" href="/second">ambiguous</a>'
        self.assertEqual(await self.read(page, discover=True), [])

    async def test_capped_candidates_plain_text_and_public_fetch_contract(self):
        page = "".join(f'<a href="/{index}">{"x" * 260}</a>' for index in range(100))
        links = await self.read(page)
        self.assertEqual(len(links), 32)
        self.assertEqual(links[-1], {"url": "https://archive.example/31", "title": "x" * 200})
        self.assertEqual(await self.read(page, media="text/plain"), [])
        provider = self.provider()
        transport = _ProviderTransport((200, "text/html", page.encode()))
        source = await provider.invoke("fetch", {"url": self.url}, transport=transport)
        validate_value(provider.capabilities["fetch"].output_schema, source)
        self.assertNotIn("links", source)

    async def test_descriptive_duplicate_after_candidate_cap_replaces_breadcrumb(self):
        page = '<a href="general.html">next</a>' + "".join(
            f'<a href="/{index}">other</a>' for index in range(50)
        ) + """<a href="general.html#start">General Python FAQ</a>
               <a href="general.html">Go back to the previous page</a>"""
        links = await self.read(page)
        self.assertEqual(len(links), 32)
        self.assertEqual(links[0], {"url": "https://archive.example/guide/general.html", "title": "General Python FAQ"})
        links = await self.read('<a href="large">' + "ש" * 200 + '</a>')
        self.assertEqual(len(links[0]["title"].encode()), 200)

    async def test_query_ranking_preserves_scope_and_deduplicates_visible_labels_at_the_cap(self):
        page = '<a href="/records">Welcome to the regional library archives</a>' + "".join(
            f'<a href="/{n}">Section {n}</a>' for n in range(60)
        ) + """<a href="/records#table">Orchard census</a>
               <a href="https://atlas.example/facts">Orchard census publication</a>"""
        score = LinkFrontier("Check online for the orchard census").score
        restricted = await self.read(page, rank_link=score)
        self.assertEqual(len(restricted), 32)
        self.assertEqual(restricted[0], {"url": "https://archive.example/records", "title": "Orchard census"})
        self.assertTrue(all(urlsplit(row["url"]).hostname == "archive.example" for row in restricted))
        expanded = await self.read(page, rank_link=score, discover=True)
        self.assertEqual(expanded[:-1], restricted[:-1])
        self.assertEqual(expanded[-1]["url"], "https://atlas.example/facts")

    async def test_international_publisher_paths_are_normalized_without_changing_host_scope(self):
        first = "https://archive.example/" + quote("מדריך")
        second = "https://museum.example/" + quote("展覧会")
        wrapped = "/l/?uddg=" + quote("https://museum.example/展覧会", safe="")
        bad = ["https://archive.example/עמוד?token=synthetic", "https://guest@museum.example/כתובת",
               "https://archive.example/דואר/alice@example.com", "https://host.internal/פרטי",
               "https://ארכיון.example/ספר", "https://archive.example/" + "א" * 400,
               wrapped + "&amp;uddg=", "/l/?uddg=https%3A%2F%2Farchive.example%2F%FF"]
        page = "".join(f'<a class="result__a" href="{url}">Rejected</a>' for url in bad)
        page += """<div style="display:none"><a class="result__a" href="https://other.example/b">Hidden</a></div>
                   <a class="result__a" hidden href="https://other.example/c">Hidden</a>"""
        page += f"""<a class="result__a" href="/other" href="https://archive.example/מוסתר">Ambiguous</a>
                    <a class="result__a" href="https://archive.example/מדריך#intro">Guide</a>
                    <a class="result__a" href="{first}">Duplicate</a>
                    <a class="result__a" href="{wrapped}">Exhibition</a>"""
        for discover, expected in ((False, [first]), (True, [first, second])):
            with self.subTest(discover=discover):
                transport = _ProviderTransport((200, "text/html", page.encode()))
                result = await self.provider(discover=discover).invoke(
                    "search", {"query": "museum guide"}, transport=transport)
                self.assertEqual([row["url"] for row in result["items"]], expected)
                self.assertEqual([row["title"] for row in result["items"]], ["Guide", "Exhibition"][:len(expected)])
                self.assertEqual(len(transport.calls), 1)

    async def test_long_page_selector_can_return_deep_literal_evidence_without_affecting_fetch(self):
        fact = "The observatory opens on June 14."
        page = ('<aside>Private navigation</aside><p>' + "Introductory material. " * 1400
                + '</p><h2>Opening date</h2><p>' + fact + '</p>').encode()
        transport = _ProviderTransport(*[(200, "text/html", page)] * 3)
        provider = self.provider()

        def choose(text):
            self.assertGreater(text.index(fact), 14_000)
            self.assertNotIn("Private navigation", text)
            return text[text.index("Opening date"):]

        selected = await provider.read_research_source(self.url, transport=transport, select_text=choose)
        self.assertIn(fact, selected["text"])
        self.assertTrue(selected["truncated"])
        self.assertEqual(selected["sha256"], hashlib.sha256(page).hexdigest())
        validate_value(provider.capabilities["fetch"].output_schema, selected)
        default = await provider.invoke("fetch", {"url": self.url}, transport=transport)
        self.assertNotIn(fact, default["text"])
        invalid = await provider.read_research_source(self.url, transport=transport, select_text=lambda _: "made up")
        self.assertEqual(invalid["text"], default["text"])

    async def wiki_read(self, fields, *, include_links=False, citation_question=None):
        page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": "Storks migrate.", **fields}
        packet = json.dumps({"query": {"pages": [page]}}).encode()
        transport = _ProviderTransport((200, "application/json", packet))
        url = "https://en.wikipedia.org/wiki/Storks"
        source = await wiki_articles.read("en", {"title": "Storks", "url": url},
                                          self.provider().capabilities["fetch"], transport, None,
                                          include_links=include_links, citation_question=citation_question)
        self.assertEqual(len(transport.calls), 1)
        method, target, options = transport.calls[0]
        self.assertEqual((method, target.partition("?")[0], options["allowed_hosts"]),
                         ("GET", "https://en.wikipedia.org/w/api.php", ("en.wikipedia.org",)))
        self.assertEqual(options["headers"], wiki_articles.WIKIMEDIA_HEADERS)
        self.assertEqual((source["url"], source["text"], source["sha256"]),
                         (url, page["extract"], hashlib.sha256(packet).hexdigest()))
        return source, parse_qs(urlsplit(target).query)

    def test_publisher_ranking_ignores_query_scaffolding_and_matches_action_inflections(self):
        plain = "Which country won the summer event and whom did it beat?"
        self.assertEqual(discovery_terms("Search the web: " + plain), discovery_terms(plain))
        article = discovery_terms("Final report: Hilltown wins event and defeats Coastville")
        self.assertTrue({"win", "defeat"} <= article & discovery_terms(plain))
        self.assertIn("launch", discovery_terms("mission launched") & discovery_terms("mission launch"))

    def test_general_subject_precedes_unrequested_special_editions(self):
        candidates = [{"title": "2014 Spring Youth Games"}, {"title": "1996 Spring Games"}]
        ranked = wiki_articles.rank_articles(candidates, "When did Mira host the Spring Games?", "Mira Spring Games")
        self.assertEqual(ranked[0], candidates[1])
        ranked = wiki_articles.rank_articles(candidates, "When did Mira host the Spring Youth Games?", "Spring Youth Games")
        self.assertEqual(ranked[0], candidates[0])

    def test_hebrew_discovery_only_rewrites_bounded_definition_subjects(self):
        for question, expected in (
            ("אֵיךְ פּוֹעֵל DNS?", "how does DNS work"),
            ("איך עובד קוד QR?", "how does QR code work"),
            ("מהו פרוטוקול HTTP/2?", "HTTP/2 protocol"),
            ("מהי שפת התכנות C++?", "C++ programming language"),
            ("מהו פורמט JPEG?", "JPEG format"),
            ("מה זה SQLite?", "SQLite"),
            ("מה זה .NET?", ".NET"),
            ("מהו אחסון?", "storage"),
            ("מה זה פרויקט גוטנברג?", "פרויקט גוטנברג"),
        ):
            with self.subTest(question=question):
                self.assertEqual(secondary_discovery.search_query(question), expected)
        for question in ("איך עובד קוד QR ללא רשת?", "מה זה HTTP without TLS?",
                         "מהן התוצאות העדכניות של מפקד הציפורים?",
                         "מהו פרוטוקול HTTP בהשוואה לפרוטוקול HTTPS?", "What is HTTP?"):
            with self.subTest(question=question):
                self.assertEqual(secondary_discovery.search_query(question), question)

    def test_punctuation_distinguishes_programming_names_in_articles_and_sources(self):
        question = "מהי שפת התכנות C++?"
        csharp = {"title": "C# programming language", "excerpt": "C# is a programming language."}
        cplusplus = {"title": "C++", "excerpt": "C++ is a language with support for multiple paradigms."}
        self.assertFalse(discovery_match(question, csharp, allow_translation=True))
        self.assertTrue(discovery_match(question, cplusplus, allow_translation=True))
        self.assertEqual(wiki_articles.rank_articles([csharp, cplusplus], question, "C++")[0], cplusplus)

    def test_explanation_excerpt_keeps_original_text_and_its_qualifications(self):
        subject = "כיצד פועל Velorum?"
        explanation = ("Velorum works by measuring reflected pulses over a long distance.\n"
                       "However, readings are unreliable when the surface is wet.")
        command = "Open the Velorum application and select the Velorum button to start a reading."
        cross_reference = "For an overview of Velorum, see: How does Velorum work?"
        text = "\n".join((command, explanation, cross_reference))
        excerpt = explanatory_excerpt(text, subject)
        self.assertEqual(excerpt, explanation)
        self.assertIn(excerpt, text)
        actual, relevance = extract_excerpt({"text": text}, subject)
        self.assertEqual(actual, explanation)
        self.assertGreater(relevance, 0)
        self.assertIsNone(explanatory_excerpt(command, subject))
        self.assertIsNone(explanatory_excerpt(cross_reference, subject))
        self.assertIsNone(explanatory_excerpt(text, "מתי הושק Velorum?"))
        self.assertIsNone(explanatory_excerpt(text, "כיצד פועל Velorum ללא חשמל?"))
        self.assertIsNone(explanatory_excerpt(text, subject, limit=75))

    def test_explanation_excerpt_keeps_a_hard_wrapped_continuation(self):
        body = ("Velorum emits short pulses and measures the time\n"
                "between an outgoing pulse and its echo.")
        reference = "Discover Velorum by Alice Smith. Science Monthly, 12 May 2012. Discusses Velorum."
        text = "\n".join(("Overview", "How does Velorum work?", body, "Further reading", reference))
        self.assertEqual(explanatory_excerpt(text, "כיצד פועל Velorum?"), body)
        self.assertIsNone(explanatory_excerpt(reference, "כיצד פועל Velorum?"))

    def test_http_citation_upgrade_is_opt_in_and_validates_the_entire_destination(self):
        base = "http://journal.example/report"
        self.assertIsNone(publisher_url(base, public_resource_host))
        self.assertEqual(publisher_url(base, public_resource_host, upgrade_http=True), "https://journal.example/report")
        self.assertIsNone(publisher_url(base, lambda _: False, upgrade_http=True))
        for url in (base + "?signed=x", "http://reader@journal.example/report", "http://journal.example:80/r",
                    "http://127.0.0.1/secret", "http://node.internal/x", "http://[", "ftp://journal.example/x"):
            self.assertIsNone(publisher_url(url, public_resource_host, upgrade_http=True))

    async def test_ranked_article_citations_are_navigation_only_and_respect_source_policy(self):
        fields = {"revisions": [{"slots": {"main": {"content": """
The migration count was measured independently.<ref name="study"/>
<ref name="study">{{cite journal|url=https://field.example/birds|title=Migration census}}</ref>
{{cite news|url=https://shore.example/report?signed=denied|title=Migration}}
{{cite web|url=http://news.example/report|title=Migration}}
"""}}}]}
        article, params = await self.wiki_read(fields, include_links=True, citation_question="Migration census")
        self.assertEqual(params["rvprop"], ["content"])
        self.assertEqual(article["text"], "Storks migrate.")
        self.assertEqual(article["links"], [{"url": "https://field.example/birds", "title": "Migration census"}])
        plain, params = await self.wiki_read(fields, include_links=True)
        self.assertNotIn("rvprop", params)
        self.assertEqual(plain["links"], [])

    async def test_website_hint_needs_the_matching_article_field_and_a_returned_public_link(self):
        website = "https://institute.example/visits"
        citation = "https://press.example/history"
        question = "Where does Storks publish visitor information on its website?"
        entries = [{"url": f"https://history.example/{n}"} for n in range(18)]
        entries.append({"url": website})

        async def read(marker, *, query=question, links=entries):
            markup = f"{marker}\n{{{{cite web|title=Earlier history|url={citation}}}}}"
            data = {"extlinks": links, "revisions": [{"slots": {"main": {"content": markup}}}]}
            return await self.wiki_read(data, include_links=True, citation_question=query)

        for label in ("| website = {{URL|" + website + "}}", "* [" + website + " האתר הרשמי]",
                      "* {{Official website|url=" + website + "}}", "| אתר אינטרנט = " + website,
                      "| website = [" + website + " Official website]"):
            with self.subTest(label=label):
                article, params = await read(label)
                self.assertEqual(params["ellimit"], ["32"])
                self.assertEqual([row["url"] for row in article["links"] if row.get("website_hint")], [website])
                self.assertEqual([row["url"] for row in article["citation_links"]], [citation])
                self.assertNotIn(website, article["text"])
                self.assertEqual(len(article["links"]), 1 + 8)
                self.assertNotIn(entries[7]["url"], [row["url"] for row in article["links"]])
        marker = "| website = " + website
        # The API can truncate the list before the infobox's own external link.
        # Only an explicit public site AND corroborating host in the capped set
        # permit navigation. It may never become a citation in its own right.
        capped = [{"url": f"https://institute.example/archive/{n}"} for n in range(32)]
        article, _ = await read(marker, links=capped)
        self.assertEqual([row["url"] for row in article["links"] if row.get("website_hint")], [website])
        self.assertNotIn(website, [row["url"] for row in article["citation_links"]])
        for label, query, links in (
            (marker, question, capped[:-1]),
            (marker, question, [{"url": "https://institute.example.other.org/visits"}] * 32),
            (marker, question, entries[:-1]), (marker, question, entries[:-1] * 2 + entries[-1:]),
            (marker, "What does the Kites website say?", entries), (marker, None, entries),
            (marker, "According to the North Storks Academy website, when do tours begin?", entries),
            (marker, "Where do Storks migrate?", entries),
            ("<!--\n" + marker + "\n-->", question, entries),
            ("<ref>\n" + marker + "\n</ref>", question, entries),
            ("{{cite news|title=Press report\n" + marker + "\n}}", question, entries),
            (marker + " " + citation, question, entries),
            ("| website = {{URL|" + website, question, entries),
            (marker + "\n| website = " + citation, question, [*entries, {"url": citation}]),
            ("| website = https://host.internal/facts", question, [{"url": "https://host.internal/facts"}]),
            ("| website = " + website + "?token=s", question, [{"url": website + "?token=s"}]),
        ):
            with self.subTest(label=label, query=query, count=len(links)):
                article, _ = await read(label, query=query, links=links)
                self.assertFalse(any(row.get("website_hint") for row in article["links"]))
        # A real citation and a site hint can refer to the same page.
        article, _ = await read("| website = " + citation, links=[{"url": citation}])
        self.assertEqual(article["links"], article["citation_links"])
        self.assertEqual(len(article["links"]), 1)
        self.assertEqual(article["links"][0]["title"], "Earlier history")
        self.assertTrue(article["links"][0]["website_hint"])

    def test_article_lookup_follows_the_named_publisher_instead_of_a_late_calendar_qualifier(self):
        examples = (
            ("According to the North Basin Observatory website, when are visits possible in March 2028?",
             "North Basin Observatory", "March 2028"),
            ("On the official website of Harbour Glass Academy, when does registration close for September 2029?",
             "Harbour Glass Academy", "September 2029"),
            ("לפי האתר הרשמי של מגדל עמק הירח, מה שעות הביקור ביום חמישי הקרוב?",
             "מגדל עמק הירח", "יום חמישי"),
            ("לפי העמוד של מרכז אמנות הגליל, מה המחיר של כרטיס רגיל בחודש פברואר?",
             "מרכז אמנות הגליל", "פברואר"),
            ("באתר של התזמורת האזורית של הכרמל מה מחיר ההרשמה לעונת 2028?",
             "התזמורת האזורית של הכרמל", "2028"),
            ("Where does the official website of Bright Vale Garden publish policies for July 2030?",
             "Bright Vale Garden", "July 2030"),
            ("באתר של שמורת מפלי הכסף ליד עמק ירח, מה שעות הפתיחה באפריל 2027 בתנאי גשם?",
             "שמורת מפלי הכסף ליד עמק ירח", "באפריל 2027 בתנאי גשם"),
            ("לפי האתר הרשמי של East Bay Observatory, מהם מועדי הביקור בספטמבר 2029?",
             "East Bay Observatory", "בספטמבר 2029"),
        )
        for question, entity, date in examples:
            with self.subTest(question=question):
                self.assertEqual(public_discovery.article_terms(question, wider=True), entity)
                index = secondary_discovery.search_query(question)
                self.assertTrue(index.startswith(entity))
                self.assertIn(date, index)
                self.assertIn(entity, public_discovery.keywords(question))
                self.assertIn(date, public_discovery.keywords(question))
        for question in (
            "Compare the official website of North Bay Academy with River Academy.",
            "On the website of North Bay Academy and River Academy, when do courses start?",
            "According to the North Bay Academy website, how do I recover my account?",
            "לפי האתר של מרכז הטבע, מתי מאשרים את החשבון שלי?",
            "According to the North Bay Academy website, is https://school.example public?",
            "Using the North Bay Academy website, when is the deadline? Do not browse.",
        ):
            with self.subTest(question=question):
                self.assertIsNone(secondary_discovery.publisher_query(question))

    def test_compact_queries_preserve_work_titles_events_and_multiple_locations(self):
        self.assertEqual(secondary_discovery.entity_query("Who wrote The River of Night?"), "The River of Night")
        for question, entity, qualifier in (
            ("Which requirements apply at the Coral Library for an adult on Tuesday?", "Coral Library", "Tuesday"),
            ("Look up the current conditions for the West Canyon Gardens on Saturday and Sunday.",
             "West Canyon Gardens", "Sunday"),
            ("מהן שעות הפתיחה במרכז הגלישה של עמק הירדן ביום שישי למי שאין לו הזמנה מראש?",
             "מרכז הגלישה של עמק הירדן", "ביום שישי למי שאין לו הזמנה מראש"),
            ("מה מחיר כרטיס רגיל למוזיאון פרחי הבר בחודש מרץ 2027?", "מוזיאון פרחי הבר", "בחודש מרץ 2027"),
        ):
            with self.subTest(question=question):
                self.assertEqual(public_discovery.article_terms(question, wider=True), entity)
                for build in (secondary_discovery.search_query, public_discovery.keywords):
                    self.assertIn(entity, build(question))
                    self.assertIn(qualifier, build(question))
        for question, required in (
            ("In what year was the first harvest ceremony held in Meadow Point?", ("harvest", "ceremony", "Meadow Point")),
            ("Compare ferry times between Northport and Harbor Point.", ("ferry", "Northport", "Harbor Point")),
            ("What is needed at the Tea Museum in North Hill on Sunday?", ("Tea Museum", "North Hill")),
            ("Who won the Spring Cup in 2027?", ("Spring Cup", "2027")),
            ("מהם תנאי הקבלה למסלולי אמנות בשנת 2027?", ("תנאי הקבלה", "2027")),
        ):
            for build in (secondary_discovery.search_query, secondary_discovery.entity_query):
                result = build(question)
                for term in required:
                    self.assertIn(term, result)
                self.assertFalse(result.endswith("."))

    async def test_secondary_discovery_validates_publisher_urls_and_exact_search_scope(self):
        def item(url):
            return {"url": url, "title": [{"value": "Ocean tides"}], "extract": [{"value": "Water levels"}]}
        data = [item(url) for url in (
            "https://intranet.internal/private", "https://paper.example/report?key=secret",
            "https://mwmbl.org/?s=report", "https://paper.example/tides", "http://journal.example/old",
            "http://127.0.0.1/secret", "http://journal.example:80/old", "http://journal.example/old?key=secret")]
        transport = _ProviderTransport((200, "application/json", data), (200, "application/json", data))
        provider = self.provider(discover=True)
        for upgrade, expected in ((False, ["https://paper.example/tides"]),
                                  (True, ["https://paper.example/tides", "https://journal.example/old"])):
            results = await secondary_discovery.search(transport, provider.capabilities["search"], "ocean tides", 4,
                                                        lambda url: provider._source_host(url, research=True),
                                                        upgrade_http=upgrade)
            self.assertEqual([row["url"] for row in results["items"]], expected)
        method, url, args = transport.calls[0]
        self.assertEqual((method, args["allowed_hosts"], parse_qs(urlsplit(url).query)),
                         ("GET", ("mwmbl.org",), {"s": ["ocean tides"]}))

    async def test_wiki_links_require_opt_in_and_are_bounded_separately_from_evidence(self):
        fields = {"extlinks": [
            {"url": "https://archive.example/storks#fig1"}, {"url": "https://archive.example/storks#fig2"},
            {"url": "https://archive.example/download?sig=synthetic"}, {"url": "https://server.internal/"},
            {"url": "/relative"}, {"url": "https://en.wikipedia.org/wiki/Storks"}, 26, {"url": []},
            {"url": "https://archive.example/beyond-bound"},
        ]}
        source, params = await self.wiki_read(fields)
        self.assertNotIn("links", source)
        self.assertEqual(params["prop"], ["extracts"])
        self.assertEqual(params["exchars"], ["1200"])
        self.assertNotIn("ellimit", params)
        self.assertNotIn("elprotocol", params)
        source, params = await self.wiki_read(fields, include_links=True)
        self.assertEqual(params["exintro"], ["1"])
        self.assertNotIn("exchars", params)
        self.assertEqual((params["prop"], params["ellimit"], params["elprotocol"]),
                         (["extracts|extlinks"], ["8"], ["https"]))
        self.assertEqual(source["links"], [{"url": "https://archive.example/storks", "title": "External reference"}])

    async def test_wiki_extract_remains_usable_without_well_formed_optional_links(self):
        for fields in ({}, {"extlinks": None}, {"extlinks": {"url": "https://archive.example/"}}):
            with self.subTest(fields=fields):
                source, _ = await self.wiki_read(fields, include_links=True)
                self.assertEqual(source["links"], [])

    async def test_wiki_longer_read_uses_same_article_and_caps_body_and_text(self):
        intro, _ = await self.wiki_read({}, include_links=True)
        self.assertEqual(intro["pageid"], 42)
        extract = "x" * 7000 + " Storks were counted in 1992."
        for size in (len(extract), 96_000, 96_001, 192_000):
            with self.subTest(size=size):
                page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": extract.ljust(size, "z")}
                packet = json.dumps({"query": {"pages": [page]}}).encode()
                transport = _ProviderTransport((200, "application/json", packet))
                operation = wiki_articles.read("en", intro, self.provider().capabilities["fetch"],
                                               transport, None, full_text=True)
                if len(packet) > 192_000:
                    with self.assertRaises(IntegrationError):
                        await operation
                else:
                    source = await operation
                    self.assertEqual(source["text"], page["extract"][:96_000])
                    self.assertEqual(source["truncated"], size > 96_000)
                    self.assertEqual((source["url"], source["sha256"]),
                                     (intro["url"], hashlib.sha256(packet).hexdigest()))
                [(method, target, options)] = transport.calls
                self.assertEqual((method, target.partition("?")[0], options["allowed_hosts"],
                                  options["max_bytes"], options["headers"]),
                                 ("GET", "https://en.wikipedia.org/w/api.php", ("en.wikipedia.org",),
                                  192_000, wiki_articles.WIKIMEDIA_HEADERS))
                self.assertEqual(parse_qs(urlsplit(target).query), {
                    "action": ["query"], "format": ["json"], "formatversion": ["2"], "prop": ["extracts"],
                    "explaintext": ["1"], "titles": ["Storks"],
                })

    async def test_wiki_longer_read_requires_matching_title_and_page_id(self):
        intro, _ = await self.wiki_read({}, include_links=True)
        for changed in ({"pageid": 21}, {"pageid": True}, {"title": "Cranes"}):
            with self.subTest(changed=changed):
                page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": "Evidence.", **changed}
                transport = _ProviderTransport((200, "application/json", {"query": {"pages": [page]}}))
                with self.assertRaises(IntegrationError):
                    await wiki_articles.read("en", intro, self.provider().capabilities["fetch"], transport, None,
                                            full_text=True)
        transport = _ProviderTransport()
        with self.assertRaises(IntegrationError):
            await wiki_articles.read("en", {"title": intro["title"], "url": intro["url"]},
                                    self.provider().capabilities["fetch"], transport, None, full_text=True)
        self.assertEqual(transport.calls, [])
