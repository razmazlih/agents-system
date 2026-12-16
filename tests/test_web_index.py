"""The public index only supplies candidate links. All transport here is synthetic."""

from base64 import urlsafe_b64encode
from dataclasses import replace
from html import escape
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

from integrations import web_index
from integrations.net import HTTPResponse, public_resource_host
from integrations.public_sources import WebProvider
from integrations.sdk import IntegrationError


ARTICLE = "https://journal.example/harbour"
REPORT = "https://reports.example/data"


def wrapper(url):
    payload = urlsafe_b64encode(url.encode()).decode("ascii").rstrip("=")
    return "https://www.bing.com/ck/a?!&&p=fixture&u=a1" + payload + "&ntb=1"


def row(url, title="An article", text="A lead", kind="b_algo"):
    return (f'<li class="{kind}"><a href="{REPORT}">Publisher</a>'
            f'<h2><a href="{escape(url)}">{title}</a></h2>'
            f'<div class="b_caption"><p>{text}<a href="{REPORT}">Read more</a></p></div></li>')


class WebIndexTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.capability = WebProvider({"search_provider": "duckduckgo", "allowed_hosts": [],
                                       "discover_sources": True}).capabilities["search"]
        self.transport = AsyncMock()
        self.validate = Mock(side_effect=public_resource_host)

    async def lookup(self, html, *, query="harbour tides", limit=10, **changes):
        async def reply(method, url, **options):
            response = HTTPResponse(200, {"content-type": "text/html; charset=UTF-8"}, html.encode(), url)
            return replace(response, **changes)
        self.transport.request.side_effect = reply
        result = await web_index.search(self.transport, self.capability, query, limit, self.validate)
        return result["items"]

    async def test_hebrew_lookup_uses_one_anonymous_get_and_validates_only_publisher_urls(self):
        query = "זמני הפלגות בחוף הצפוני"
        heading = "<strong>לוח</strong> הפלגות"
        html = row(wrapper(ARTICLE), heading, "הפלגות &amp; מעבורות") + row(ARTICLE) + row(REPORT)
        items = await self.lookup(html, query=query)
        self.assertEqual(items, [
            {"url": ARTICLE, "title": "לוח הפלגות", "snippet": "הפלגות & מעבורות"},
            {"url": REPORT, "title": "An article", "snippet": "A lead"},
        ])
        self.assertEqual(web_index.query_scope(query), "Bing search query: " + query)
        self.transport.request.assert_awaited_once_with(
            "GET", "https://www.bing.com/search?" + urlencode({"q": query, "setlang": "he", "cc": "il"}),
            allowed_hosts=("www.bing.com",), headers={"Accept": "text/html"}, body=None,
            max_bytes=self.capability.max_bytes, timeout=self.capability.timeout)
        self.assertEqual({call.args[0] for call in self.validate.call_args_list}, {ARTICLE, REPORT})

    async def test_other_queries_are_encoded_and_cannot_set_parameters(self):
        query = "harbour & tides #1"
        scoped = wrapper(ARTICLE).removeprefix("https://www.bing.com")
        items = await self.lookup(row(scoped, "T" * 260, "S" * 900) + row(REPORT), query=query, limit=1)
        self.assertEqual(items, [{"url": ARTICLE, "title": "T" * 240, "snippet": "S" * 500}])
        self.assertEqual(self.transport.request.await_args.args, ("GET", "https://www.bing.com/search?q=harbour+%26+tides+%231"))
        self.validate.assert_called_once_with(ARTICLE)

    async def test_skip_ads_inert_content_and_non_heading_links(self):
        html = (row(ARTICLE, kind="b_ad") + row(ARTICLE, kind="b_algo b_adTop")
                + '<li class="b_algo"><a href="https://site.example">metadata</a></li>'
                + '<h2><a href="https://site.example">unrelated</a></h2>'
                + "<template>" + row(ARTICLE) + "</template><aside>" + row(ARTICLE) + "</aside>"
                + '<li class="b_algo"><h2><a href="' + ARTICLE + '" href="' + REPORT + '">dup</a></h2></li>'
                + '<li class="b_algo"><h2><a href="' + ARTICLE + '">one</a><a href="' + REPORT + '">two</a></h2></li>'
                + row(REPORT) + row(ARTICLE).removesuffix("</li>"))
        self.assertEqual([item["url"] for item in await self.lookup(html)], [REPORT])
        self.validate.assert_called_once_with(REPORT)

    async def test_empty_results_hidden_and_malformed_headings_are_not_used(self):
        for html in ["<main>No results</main>", '<div hidden>' + row(REPORT) + '</div>',
                     '<div style="display:none">' + row(REPORT) + '</div>',
                     '<template></div>' + row(REPORT) + '</template>',
                     '<h2><li class="b_algo"><a href="' + REPORT + '">outside</a></li></h2>',
                     row(ARTICLE).replace("</a></h2>", "</h2></a>")]:
            with self.subTest(html=html[:40]):
                self.assertEqual(await self.lookup(html), [])
        self.validate.assert_not_called()

    async def test_reject_ambiguous_wrappers_private_destinations_and_engine_links(self):
        wrapper_url = wrapper(ARTICLE)
        bad = [wrapper_url.replace("&u=", "&U="), wrapper_url + "&u=", wrapper_url + "&%75=a1x", wrapper_url + "#fragment",
               wrapper_url.replace("www.bing.com", "www.bing.com.untrusted.example"),
               wrapper_url.replace("https:", "http:"), wrapper_url.replace("/ck/a?", "/redirect?"),
               wrapper_url + "&noise=" + "X" * 6200, "/ck/a?u=a1a", "/ck/a?u=a1%%%%", "/ck/a?u=a1_w",
               "/ck/a?u=a2YWJj", "https://www.bing.com/images", "https://www.google.com/search",
               "https://duckduckgo.com/", "https://mwmbl.org/", "https://127.0.0.1/", "https://local.internal/",
               "https://private@example.org/", "https://journal.example/link?token=hidden", "javascript:void(0)",
               "http://journal.example/", "https://journal.example/%zz", "https://google.com/", "https://journal.example/" + "a" * 2048]
        html = "".join(row(url) for url in [*bad, *map(wrapper, bad), wrapper(wrapper_url)])
        self.assertEqual(await self.lookup(html), [])
        self.validate.assert_not_called()
        self.transport.request.assert_awaited_once()

    async def test_project_validator_can_reject_an_otherwise_valid_publisher(self):
        self.validate.side_effect = IntegrationError("destination_denied", "Project restriction")
        self.assertEqual(await self.lookup(row(wrapper(ARTICLE))), [])
        self.validate.assert_called_once_with(ARTICLE)
        self.transport.request.assert_awaited_once()

    async def test_invalid_query_or_limit_never_reaches_transport(self):
        for query, limit in [("", 1), ("   ", 1), ("x" * 361, 1), ("a\nb", 1), ("name@example.org", 1),
                             (None, 1), ("https://public.example/", 1), ("sorry", 0), ("tides", 17), ("tides", True)]:
            with self.subTest(query=query, limit=limit), self.assertRaises(IntegrationError) as problem:
                await self.lookup("", query=query, limit=limit)
            self.assertEqual(problem.exception.code, "invalid_arguments")
        self.transport.request.assert_not_awaited()

    async def test_challenge_or_wrong_response_never_retried_or_used_as_leads(self):
        for suffix, changes in [
            ('<form id="b_captcha"></form>', {}), ("<title>One last step</title>", {}),
            ('<form action="/captcha"></form>', {}), ("<title>Just a moment...</title>", {}),
            ("", {"status": 202}), ("", {"status": 429}), ("", {"truncated": True}),
            ("", {"status": 302}), ("", {"url": "https://other.example/"}),
            ("", {"headers": {"content-type": "application/json"}}), ("", {"body": b"\xff"}),
            ("", {"body": b"X" * (self.capability.max_bytes + 1)}), ("<div>" * 100, {}),
        ]:
            self.transport.reset_mock()
            with self.subTest(marker=suffix[:40], changed=list(changes)), self.assertRaises(IntegrationError):
                await self.lookup(row(ARTICLE) + suffix, **changes)
            self.transport.request.assert_awaited_once()
            self.validate.assert_not_called()
