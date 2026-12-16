"""One anonymous HTML index lookup. Results are navigation leads only."""

import base64
from dataclasses import replace
from html.parser import HTMLParser
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from orchestration.web_intent import SEARCH_QUERY_LIMIT, public_question_private

from .adapter_support import clean_text, http_request
from .net import NetworkDenied, public_resource_host
from .research_links import publisher_url
from .sdk import IntegrationError


SEARCH_HOST = "www.bing.com"
SEARCH_ENDPOINT = f"https://{SEARCH_HOST}/search"
_ENGINES = ("bing.com", "bing.net", "duckduckgo.com", "mwmbl.org", "search.brave.com", "search.yahoo.com")
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_IGNORE = frozenset("script style template noscript iframe nav aside footer svg".split())
_CHALLENGE = re.compile(r"captcha|challenge[-_]?form|b_challenge|^challenge$|cf-turnstile|^bpc_cont$", re.I)


def query_scope(text):
    return f"Bing search query: {text}"


def _target(href, validate_url):
    """Unwrap at most one exact engine link locally. Never request the tracking URL."""
    if (not href or len(href) > 6144 or "\\" in href or re.search(r"%(?![0-9a-fA-F]{2})", href)
            or any(not c.isprintable() or c.isspace() for c in href)):
        return None
    try:
        parts = urlsplit(href)
        if parts.path == "/ck/a":
            if not href.startswith((f"https://{SEARCH_HOST}/ck/a?", "/ck/a?")) or "#" in href:
                return None
            fields = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=24, errors="strict")
            targets = [(k, v) for k, v in fields if k.casefold() == "u"]
            if len(targets) != 1 or targets[0][0] != "u":
                return None
            value = targets[0][1]
            if not re.fullmatch(r"a1[A-Za-z0-9_-]+={0,2}", value):
                return None
            token = value[2:]
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
            canonical = base64.urlsafe_b64encode(raw).decode("ascii")
            if token not in (canonical, canonical.rstrip("=")):
                return None
            href = raw.decode("utf-8")
        # Apply the same URL and project checks to raw and unwrapped publishers.
        if not href.startswith("https://") or re.search(r"%(?![0-9a-fA-F]{2})", href):
            return None
        url = publisher_url(href, public_resource_host)
        if not url:
            return None
        parts = urlsplit(url)
        host = parts.hostname
        if (any(host == name or host.endswith("." + name) for name in _ENGINES)
                or re.fullmatch(r"(?:www\.)?google\.(?:com|[a-z]{2}|co\.[a-z]{2}|com\.[a-z]{2})", host)
                or parts.path.rstrip("/").casefold() in ("/search", "/results", "/ck/a", "/aclick")):
            return None
        return None if validate_url(url) is False else url
    except (ValueError, NetworkDenied, IntegrationError):
        return None


class _Results(HTMLParser):
    """Use only completed organic list items with a single heading link."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.hidden_depth = None
        self.rows = []
        self.item = None
        self.blocked = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        classes = (fields.get("class") or "").split()
        if (any(_CHALLENGE.search(fields.get(k) or "") for k in ("id", "class", "name"))
                or tag == "form" and _CHALLENGE.search(fields.get("action") or "")):
            self.blocked = True
        if tag in _VOID:
            return
        if len(self.stack) >= 96:
            raise ValueError("Excessive index nesting")
        hidden = (tag in _IGNORE or "hidden" in fields or fields.get("aria-hidden") == "true"
                  or any(c.startswith("b_ad") for c in classes))
        if self.hidden_depth is None:
            if hidden:
                self.hidden_depth = len(self.stack)
            elif tag == "li":
                if self.item is not None:
                    self.item = None
                elif ("b_algo" in classes and "li" not in self.stack and len(self.rows) < 64
                      and sum(key == "class" for key, _ in attrs) == 1):
                    self.item = {"href": None, "title": "", "snippet": ""}
            elif self.item is not None and tag == "a" and "h2" in self.stack:
                hrefs = [v for k, v in attrs if k == "href"]
                if (self.stack.index("h2") < self.stack.index("li") or self.item["href"] is not None
                        or len(hrefs) != 1 or not hrefs[0]):
                    self.item = None
                else:
                    self.item["href"] = hrefs[0]
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in _VOID or not self.stack:
            return
        if tag != self.stack[-1]:
            self.item = None
            return
        self.stack.pop()
        if self.hidden_depth is not None:
            if len(self.stack) == self.hidden_depth:
                self.hidden_depth = None
        elif tag == "li" and self.item is not None:
            if self.item["href"] and self.item["title"].strip():
                self.rows.append(self.item)
            self.item = None

    def handle_data(self, data):
        if self.hidden_depth is not None:
            return
        if self.stack and self.stack[-1] in {"title", "h1", "h2", "p"} and re.search(
                r"verify (?:that )?you are (?:a )?human|one last step|^captcha$|checking your browser|"
                r"^just a moment[. …]*$|^security check(?:point)?$", data.strip(), re.I):
            self.blocked = True
        if self.item is None or not self.item["href"]:
            return
        if "h2" in self.stack and "a" in self.stack:
            self.item["title"] += data[:240 - len(self.item["title"])]
        elif "p" in self.stack and "a" not in self.stack:
            self.item["snippet"] += data[:500 - len(self.item["snippet"])]


async def search(transport, capability, query, limit, validate_url):
    if (not isinstance(query, str) or not 1 <= len(query) <= SEARCH_QUERY_LIMIT or not query.strip()
            or public_question_private(query) or "://" in query or type(limit) is not int or not 1 <= limit <= 16):
        raise IntegrationError("invalid_arguments", "Invalid public index search")
    params = {"q": query}
    if re.search("[א-ת]", query):
        params.update(setlang="he", cc="il")
    url = SEARCH_ENDPOINT + "?" + urlencode(params)
    scoped = replace(capability, destinations=(SEARCH_HOST,))
    response = await http_request(transport, scoped, "GET", url, headers={"Accept": "text/html"})
    media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if (response.status != 200 or response.url != url or response.truncated
            or media != "text/html" or len(response.body) > scoped.max_bytes):
        raise IntegrationError("search_unavailable", "The index did not return a complete HTML response")
    parser = _Results()
    try:
        parser.feed(response.body.decode("utf-8-sig"))
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        raise IntegrationError("invalid_response", "The index response was not valid HTML") from None
    if parser.blocked:
        raise IntegrationError("search_unavailable", "The index requires interactive verification")
    items = []
    seen = set()
    for row in parser.rows:
        target = _target(row["href"], validate_url)
        title = clean_text(" ".join(row["title"].split()), 240)
        if target and title and target not in seen:
            seen.add(target)
            items.append({"url": target, "title": title, "snippet": clean_text(" ".join(row["snippet"].split()), 500)})
            if len(items) >= limit:
                break
    return {"items": items}
