"""Collect bounded, visible link labels without issuing requests."""

import re
from urllib.parse import quote, urljoin, urlsplit

from .adapter_support import clean_text
from .net import NetworkDenied
from .sdk import IntegrationError


MAX_LINKS = 32
VOID_ELEMENTS = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN_STYLE = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|content-visibility\s*:\s*hidden)\b", re.I)
_LABEL_LIMIT = 200
_GENERIC_WORDS = frozenset("""the a of to for next previous prev back up down home index read click here
    more view details page link go to continue main menu navigation table contents
    הבא הקודם הבאה הקודמת חזרה עוד קרא קראו כאן לחץ לחצו עמוד דף הבית תוכן עניינים""".split())


def hidden_markup(attrs):
    """Exclude explicit HTML and inline declarations without loading external CSS."""
    return any(name == "hidden" or name == "aria-hidden" and (value or "").strip().casefold() == "true"
               or name == "style" and _HIDDEN_STYLE.search(value or "") for name, value in attrs)


def _label_score(title):
    words = set(re.findall(r"[^\W\d_]+", title.casefold())) - _GENERIC_WORDS
    return min(len(words), 8)


def linked_url(page_url, href, validate_url):
    if not isinstance(href, str) or not 1 <= len(href) <= 2048:
        return None
    path = href.partition("#")[0]
    # Query strings can carry tracking or signed access parameters. Fragments
    # alone point back into the document already retrieved.
    if not path or "?" in path or "\\" in path or any(not c.isprintable() or c.isspace() for c in path):
        return None
    try:
        url = urljoin(page_url, path)
        if not url.isascii():
            url = quote(url, safe=":/%[]@!$&'()*+,;=-._~")
        if len(url) > 2048:
            return None
        return None if validate_url(url) is False else url
    except (IntegrationError, NetworkDenied, ValueError):
        return None


def publisher_url(value, validate_url, *, upgrade_http=False):
    if upgrade_http and isinstance(value, str) and value.startswith("http://"):
        try:
            target = urlsplit(value)
            if target.port is not None or target.username is not None or target.password is not None or target.query:
                return None
        except ValueError:
            return None
        value = "https://" + value[len("http://"):]
    return linked_url("", value, validate_url)


class ResearchLinks:
    def __init__(self, page_url, validate_url, *, rank_link=None):
        self.page_url = page_url
        self.validate_url = validate_url
        self.rank_link = rank_link
        self._by_url = {}
        self._url = None
        self._label = ""
        self._navigation = False

    @property
    def items(self):
        return [row for _, row in self._by_url.values()]

    def start(self, attrs, *, navigation=False):
        self._url, self._label = None, ""
        self._navigation = navigation
        hrefs = [value for key, value in attrs if key == "href"]
        if len(hrefs) == 1:
            url = linked_url(self.page_url, hrefs[0], self.validate_url)
            if navigation and (not url or urlsplit(url).hostname != urlsplit(self.page_url).hostname):
                return
            if url != self.page_url and (self.rank_link or url in self._by_url or len(self._by_url) < MAX_LINKS):
                self._url = url

    def text(self, value):
        if self._url and len(self._label) < _LABEL_LIMIT:
            self._label += value[:_LABEL_LIMIT - len(self._label)]

    def end(self):
        title = clean_text(" ".join(self._label.split()), _LABEL_LIMIT)
        title = title.encode("utf-8")[:_LABEL_LIMIT].decode("utf-8", errors="ignore").rstrip()
        if self._url and title:
            self._offer(self._url, title)
        self._url, self._label = None, ""

    def _offer(self, url, title):
        score = self.rank_link(self.page_url, url, title) if self.rank_link else 0
        if self._navigation and not score:
            return
        existing = self._by_url.get(url)
        if existing:
            prior, row = existing
            if score < prior or score == prior and _label_score(title) <= _label_score(row["title"]):
                return
        elif len(self._by_url) >= MAX_LINKS:
            # Retain only the bounded set. Earlier links win ties, including
            # when no question was supplied to rank this page.
            if not score:
                return
            weakest = min(reversed(self._by_url), key=lambda key: self._by_url[key][0])
            if score <= self._by_url[weakest][0]:
                return
            del self._by_url[weakest]
        self._by_url[url] = (score, {"url": url, "title": title})
