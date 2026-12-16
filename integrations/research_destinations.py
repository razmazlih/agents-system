"""Deterministic destinations shared by built-in research review and execution."""

import re

from . import sports
from .source_routes import official_sources
from .research_relevance import live_topic

DEDICATED_FIRST = "Check the listed specialist provider before general search"
CITATION_READ_SCOPE = "Read further first-level publisher citations from the retrieved Wikipedia article within the shared page budget; HTTP citation and index result links may be requested only as HTTPS on the identical hostname and path"
REDIRECT_SCOPE = "Read up to 512 KiB of publisher HTML and follow at most two credential-free HTTPS redirects on the same publisher host or its www alias per result, within the page budget"
MAX_LINK_READS = 4
MAX_LINK_DEPTH = 2
LINKED_SITE_SCOPE = (f"GET up to {MAX_LINK_READS} relevant public HTTPS links from the supplied pages across "
                     f"publishers, at most {MAX_LINK_DEPTH} levels within the page budget, without forwarding the question")
LINKED_SOURCE_SCOPE = (f"GET up to {MAX_LINK_READS} additional public HTTPS reads in total for linked pages "
                       f"({MAX_LINK_DEPTH} link levels within the integration's source host policy) "
                       "and optionally a longer extract of one Wikipedia search result")


def recovery_scope(reads):
    return (f"Replace failed publisher reads with up to {reads} additional HTTPS requests to unvisited "
            "first-level citations from the retrieved Wikipedia article, within the same time and usable-source limits")


def adaptive_scope(pages):
    return f"Continue gathering evidence up to {pages} search-result page reads in total"


def fallback_routes(provider, query):
    if provider.search_provider != "duckduckgo" or not provider.discover_sources:
        return (), None
    if live_topic(query) or sports.selection(query):
        return (), None
    official = official_sources(query)
    if official:
        return official, None
    return (), "he" if re.search(r"[א-ת]", query) else "en"


def wiki_endpoint(language):
    return {"en": "https://en.wikipedia.org/w/api.php", "he": "https://he.wikipedia.org/w/api.php"}[language]


def review_scope(arguments, destinations):
    """Presentation only. Preserve unknown/legacy grants visibly, never infer permission from this view."""
    if arguments.get("sources"):
        return {"urls": destinations}
    scope = {"hosts": [], "queries": [], "other": []}
    primary = arguments["query"]
    for target in destinations:
        if target.startswith("GET https://"):
            host = target.removeprefix("GET https://").split("/", 1)[0]
            if host == "api.open-meteo.com":
                scope["weather"] = True
            if host not in scope["hosts"]:
                scope["hosts"].append(host)
        elif target.startswith("Primary search: "):
            primary = target.removeprefix("Primary search: ")
        elif target.startswith(("Additional search query: ", "Mwmbl search query: ", "Bing search query: ", "Wikipedia search query: ")):
            value = target.partition(": ")[2]
            if target.startswith("Wikipedia search query: "):
                value = value.removesuffix(" (read up to 512 KiB of article and citation metadata)")
            scope["queries"].append(value)
        elif match := re.fullmatch(r"GET up to (\d+) public HTTPS URLs from search results", target):
            scope["pages"] = int(match[1])
        elif match := re.fullmatch(r"GET up to (\d+) Wikipedia articles from that search", target):
            scope["articles"] = int(match[1])
        elif target == LINKED_SOURCE_SCOPE:
            scope.update(links=MAX_LINK_READS, depth=MAX_LINK_DEPTH)
        elif target == REDIRECT_SCOPE:
            scope["redirects"] = True
        elif target == CITATION_READ_SCOPE:
            scope["citations"] = True
        elif target in (DEDICATED_FIRST, adaptive_scope(scope.get("pages"))):
            continue  # Provider order and page budget are already reflected above.
        elif (match := re.search(r"up to (\d+) additional HTTPS requests", target)) and target == recovery_scope(match[1]):
            scope["recovery"] = int(match[1])
        else:
            scope["other"].append(target)
    scope["queries"] = list(dict.fromkeys([primary, *scope["queries"]]))
    return scope
