"""Resolve one named performer to a numeric calendar ID without following third-party links."""

from dataclasses import replace
import re
from urllib.parse import urlencode

from .adapter_support import http_request, json_response
from .net import public_resource_host
from .research_destinations import wiki_endpoint
from .wiki_articles import WIKIMEDIA_HEADERS


_DATA = "https://www.wikidata.org/w/api.php"
_CALENDAR = "https://www.songkick.com/artists/"


def article_url(subject):
    language = "he" if re.search("[א-ת]", subject) else "en"
    return wiki_endpoint(language) + "?" + urlencode({
        "action": "query", "format": "json", "formatversion": 2, "prop": "pageprops|langlinks",
        "ppprop": "wikibase_item", "lllang": "en", "titles": subject})


def scope(subject):
    if not subject:
        return ()
    return (f"GET {article_url(subject)}", f"GET {_DATA} (P3478 for the exact article)",
            f"GET {_CALENDAR}<numeric P3478>/calendar")


def identity(doc, subject):
    pages = doc["query"]["pages"]
    if not isinstance(pages, list) or len(pages) != 1:
        return None
    page = pages[0]
    if (page["ns"] != 0 or "missing" in page or "redirect" in page or
            not isinstance(page["title"], str) or page["title"].casefold() != subject.casefold()):
        return None
    entity = page["pageprops"]["wikibase_item"]
    if not isinstance(entity, str) or not re.fullmatch("Q[1-9][0-9]{0,11}", entity):
        return None
    name = page["title"]
    if re.search("[א-ת]", subject):
        links = page["langlinks"]
        if not isinstance(links, list) or len(links) != 1 or links[0]["lang"] != "en":
            return None
        name = links[0]["title"]
    if (isinstance(name, str) and 2 <= len(name) <= 72 and name[0].isalnum()
            and all(c.isalnum() or c in "’' .&-" for c in name)):
        return entity, name
    return None


def identifier(doc, entity):
    rows = doc["claims"]["P3478"]
    if not isinstance(rows, list) or len(rows) != 1:
        return None
    row = rows[0]
    snak = row["mainsnak"]
    if (row["rank"] not in ("normal", "preferred") or row["type"] != "statement"
            or not isinstance(row["id"], str) or not row["id"].startswith(entity + "$")
            or "qualifiers" in row or snak["property"] != "P3478" or snak["snaktype"] != "value"
            or snak["datatype"] != "external-id" or snak["datavalue"]["type"] != "string"):
        return None
    value = snak["datavalue"]["value"]
    if isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,11}", value):
        return value
    return None


async def resolve(subject, approved, capability, transport):
    """Both metadata responses supply identifiers only. The actual schedule must be read separately."""
    if not subject or not set(scope(subject)).issubset(approved):
        return None

    async def lookup(url):
        scoped = replace(capability, destinations=(public_resource_host(url),), max_bytes=min(32768, capability.max_bytes))
        response = await http_request(transport, scoped, "GET", url, headers=WIKIMEDIA_HEADERS)
        if (response.url != url or response.status != 200 or response.truncated
                or len(response.body) > scoped.max_bytes
                or response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
            return None
        doc = json_response(response)
        return doc if isinstance(doc, dict) and "error" not in doc and "continue" not in doc else None

    try:
        match = identity(await lookup(article_url(subject)), subject)
        if match:
            entity, name = match
            url = _DATA + "?" + urlencode({"action": "wbgetclaims", "format": "json",
                                            "entity": entity, "property": "P3478"})
            if number := identifier(await lookup(url), entity):
                return f"{_CALENDAR}{number}/calendar", name
    except (KeyError, IndexError, TypeError):
        # Incomplete, malformed and ambiguous records are not artist identities.
        return None
    return None


def matches_calendar(requested, actual):
    prefix = requested.removesuffix("/calendar")
    return bool(re.fullmatch(re.escape(prefix) + r"(?:-[a-zA-Z0-9%-]{1,160})?/calendar", actual))
