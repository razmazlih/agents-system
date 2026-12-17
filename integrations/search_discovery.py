"""Bounded, credential-free discovery through DuckDuckGo's HTML results."""

from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit

from .adapter_support import clean_text, http_request
from .net import NetworkDenied, host_of, public_resource_host
from .research_links import VOID_ELEMENTS, hidden_markup, publisher_url
from .sdk import IntegrationError


SEARCH_HOST = "html.duckduckgo.com"
SEARCH_ENDPOINT = f"https://{SEARCH_HOST}/html/"
_PROVIDER_HOSTS = {"duckduckgo.com", "www.duckduckgo.com", SEARCH_HOST}


def _result_path(value):
    """Apply the ordinary public link checks to literal international paths."""
    value = value.partition("#")[0]
    if value.isascii():
        return value
    # Invalid UTF-8, queries and non-canonical authorities must not be repaired.
    return None if "\ufffd" in value else publisher_url(value, public_resource_host)


def _result_url(href):
    if not href or len(href) > 6144 or any(ord(char) < 32 for char in href):
        return None
    if href.startswith("/l/?"):
        href = "https://duckduckgo.com" + href
    elif href.startswith("//"):
        href = "https:" + href
    try:
        href = _result_path(href)
        host = host_of(href)
        if host in _PROVIDER_HOSTS:
            parts = urlsplit(href)
            if parts.path != "/l/":
                return None
            fields = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=16, errors="strict")
            targets = [(key, value) for key, value in fields if key.casefold() == "uddg"]
            if len(targets) != 1 or targets[0][0] != "uddg":
                return None
            href = _result_path(targets[0][1])
            if host_of(href) in _PROVIDER_HOSTS:
                return None
        return href if len(href) <= 2048 else None
    except (NetworkDenied, ValueError):
        return None


class _Results(HTMLParser):
    def __init__(self, limit, validate_url):
        super().__init__(convert_charrefs=True)
        self.limit, self.validate_url = limit, validate_url
        self.items = []
        self.seen = set()
        self.url = None
        self.title = ""
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in VOID_ELEMENTS:
            return
        if self.hidden or tag in {"head", "script", "style", "template", "noscript", "svg", "iframe"} or hidden_markup(attrs):
            if len(self.hidden) >= 96:
                raise ValueError("Excessive hidden nesting")
            self.hidden.append(tag)
            return
        if tag != "a" or len(self.items) >= self.limit:
            return
        self.url, self.title = None, ""
        if sum(key == "href" for key, _ in attrs) != 1:
            return
        attrs = dict(attrs)
        if "result__a" in (attrs.get("class") or "").split():
            url = _result_url(attrs.get("href"))
            if url and url not in self.seen:
                try:
                    if self.validate_url(url) is False:
                        return
                except (IntegrationError, NetworkDenied):
                    return
                self.url = url

    def handle_data(self, data):
        if not self.hidden and self.url and len(self.title) < 240:
            self.title += data[:240 - len(self.title)]

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == "a" and self.url:
            title = clean_text(" ".join(self.title.split()), 240)
            if title:
                self.items.append({"url": self.url, "title": title, "snippet": ""})
                self.seen.add(self.url)
            self.url = None


async def search(transport, capability, query, limit, validate_url):
    url = SEARCH_ENDPOINT + "?" + urlencode({"q": query})
    response = await http_request(transport, capability, "GET", url, headers={"Accept": "text/html"})
    media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if response.status == 202:
        raise IntegrationError("search_unavailable", "DuckDuckGo did not return search results. Supply a public source URL or configure another search provider.")
    if response.status != 200 or media != "text/html":
        raise IntegrationError("provider_unavailable", "The search provider did not return an HTML results page")
    parser = _Results(limit, validate_url)
    try:
        parser.feed(response.body.decode("utf-8", errors="replace"))
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        raise IntegrationError("invalid_response", "The search results page could not be parsed") from None
    return {"items": parser.items}
