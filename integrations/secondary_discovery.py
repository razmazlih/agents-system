"""Bounded public web discovery through the Mwmbl index."""

import calendar
from dataclasses import replace
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from orchestration.web_intent import individual_query_review, public_question_private

from .adapter_support import clean_text, http_request, json_response
from .research_links import publisher_url
from .research_relevance import hebrew_definition
from .sdk import IntegrationError
from .research_traversal import terms
from .source_routes import fallback_query


SEARCH_HOST = "mwmbl.org"
SEARCH_ENDPOINT = "https://mwmbl.org/api/v1/search/"
_MAX_BYTES = 131_072

_QUESTION_WORDS = frozenset("""a an about and as at be beat by can check country did do does for from how
    in is it me of on online please search tell that the their to was web what when where which who whom why year""".split())
_REQUEST_PREFIX = re.compile(r"^\s*(?:search (?:the web|online)|look (?:it )?up|check online)\s*[:,-]?\s*", re.I)
_PART = r"(?:[A-Z][\w-]*(?:\.[A-Z][\w-]*)*|\d{4})"
_NAME = re.compile(rf"(?<![\w-]){_PART}(?: (?:of (?:the )?|de |van )?{_PART})*")
_CALENDAR = frozenset((*calendar.day_name, *calendar.month_name))
_MULTIPLE = re.compile(r"\b(?:between|compare|compared|versus|vs\.?|difference|across|both)\b", re.I)
_ORIGIN = r"(?:according to|based on|using|on|consult|check|from)"
_SITE = r"(?:official )?(?:website|site|page)"
_HE_NAME = r"""[א-ת][א-ת׳'"״ ־-]{2,86}?"""
_PUBLISHER = re.compile(
    rf"(?i:\b{_ORIGIN} (?:the )?)({_NAME.pattern})(?i:(?:['’]s)? {_SITE}\b)"
    rf"|(?i:\b(?:{_ORIGIN} )?(?:the )?{_SITE} (?:of|for) (?:the )?)({_NAME.pattern})"
    rf"|\b(?:(?:לפי|על פי|ת?בדוק) )?[בה]?(?:אתר|עמוד)(?: הרשמי)? של ({_HE_NAME}|{_NAME.pattern})"
    r"(?=[:,]| (?:באיז[הו]|מה[והםן]?|מתי|האם|כמה|את|ביום|בימי|בחודש|בשנת)\b|$)"
)


def _question(primary):
    return _REQUEST_PREFIX.sub("", primary).strip(" ?!.")


def subject_terms(name, details):
    """Keep the complete name, including connective words, and all qualifying facts."""
    words = re.sub(r"\b(?:which|what|when|where|does|are|is|the|על פי|מה[והםן]?|האם|את)\b", " ", details, flags=re.I)
    compact = " ".join([name, *words.split()])
    if compact != name and len(compact) <= 360 and not public_question_private(compact):
        return compact
    return None


def publisher_query(primary):
    """Separate a named site's owner from the question to ask about that owner."""
    if len(primary) > 360 or len(primary.split()) < 7 or "://" in primary:
        return None
    question = _question(primary)
    matches = list(_PUBLISHER.finditer(question))
    if (len(matches) != 1 or _MULTIPLE.search(question) or re.search(r"\b(?:בין|לעומת|השוו[הי]?|בהשוואה)\b", question)
            or public_question_private(primary) or individual_query_review(primary)):
        return None
    match = matches[0]
    name = next(group for group in match.groups() if group).strip()
    if (not 2 <= len(name.split()) <= 7 or name[0].isdigit()
            or re.match(r"\s+(?:and|or)\s+[A-Z]", question[match.end():])):
        return None
    # Keep dates, requested facts and qualifiers in index searches. A calendar
    # qualifier at the end is not itself the title of the publisher's article.
    rest = question[:match.start()].strip(" ,:") + " " + question[match.end():].strip(" ,:")
    compact = subject_terms(name, rest)
    return (name, compact) if compact else None


def entity_query(primary):
    """Choose the named subject for article lookup, retaining event qualifiers."""
    question = _question(primary)
    names = []
    for match in _NAME.finditer(question):
        words = match.group().split()
        while (words and words[0].casefold() in _QUESTION_WORDS
               and not (words[0] == "The" and len(words) > 1)):
            words.pop(0)
        if words:
            names.append((" ".join(words), match.end()))
    if not names or all(name.isdigit() or name in _CALENDAR for name, _ in names):
        return fallback_query(question)
    prefix = question[:question.rfind(names[-1][0])].rstrip()
    # A place or period can qualify an earlier event or work. Searching the last
    # name alone would turn a question about that event into a location lookup.
    if len(names) == 1 and re.search(r"\b(?:in|at|near|during|from)\s*$", prefix, re.I):
        return " ".join(w for w in question.split() if w.casefold() not in _QUESTION_WORDS)
    if len(names) > 1 and _MULTIPLE.search(question):
        return " ".join(w for w in question.split() if w.casefold() not in _QUESTION_WORDS)
    # A weekday or month can look like a title. Keep the whole named place
    # (including any location qualifier), and leave the date in the index query.
    if names[-1][0] in _CALENDAR:
        start = names[0][1] - len(names[0][0])
        end = next(pos for name, pos in reversed(names) if name not in _CALENDAR)
        if (re.search(r"\b(?:at|for) (?:the )?$", question[:start], re.I)
                and re.search(r"\b(?:on|in|during) ", question[end:], re.I)):
            return question[start:end]
    if len(names) > 1 and re.search(r"\b(?:in|at|near|during)\s+$",
                                     question[:question.rfind(names[-1][0])], re.I):
        return " ".join(name for name, _ in names)
    subject, end = names[-1]
    # Preserve a stage of an event when that stage is the subject.
    if re.search(r"\bfinal\b", question[end:], re.I):
        subject += " final"
    return subject


def search_query(primary):
    question = _question(primary)
    if publisher := publisher_query(primary):
        return publisher[1]
    subject, english, mechanism = hebrew_definition(question)
    if english:
        return f"how does {english} work" if mechanism else english
    if subject:
        return subject
    if not question.isascii():
        return primary
    words = re.findall(r"[\w.+/-]+", question)
    if len(words) <= 5:
        return primary
    # A public index matches concise subjects more reliably than conversational clauses.
    # Keep the named subject plus adjacent qualifiers for discovery only. The original
    # question and all its constraints still govern evidence selection and verification.
    subject = entity_query(primary)
    pieces = question.rpartition(subject)
    tail = pieces[2] if pieces[1] else ""
    if not pieces[1] and subject.endswith(" final"):
        return subject
    words = [w for w in re.findall(r"[\w.+/-]+", tail) if w.casefold() not in _QUESTION_WORDS]
    if pieces[1]:
        # When a person or organization acts on another named subject, keep the
        # connecting action for the general index as well as the target's name.
        before = re.findall(r"\b[a-z]+\b", pieces[0].rstrip())
        has_actor = _NAME.search(pieces[0])
        verb = before[-1:] if has_actor and before and before[-1] not in _QUESTION_WORDS else []
        return " ".join([*verb, subject, *words[:4]])[:360]
    return subject


_ARTICLE_PREFIX = "Wikipedia search query: "
_ARTICLE_SUFFIX = " (read up to 512 KiB of article and citation metadata)"


def wiki_query_scope(text):
    return _ARTICLE_PREFIX + text + _ARTICLE_SUFFIX


def article_span(primary, proposed):
    """Recover a literal name from the current public input. A model cannot author a query."""
    if (not isinstance(proposed, str) or not 3 <= len(proposed) <= 80 or len(proposed.split()) > 8
            or not re.fullmatch(r"""[^\W\d_][\w '’״׳-]*\w""", proposed)
            or "://" in primary or public_question_private(primary) or individual_query_review(primary)
            or _MULTIPLE.search(primary) or public_question_private(proposed)):
        return None
    # Hebrew prepositions can attach directly to a proper name.
    match = re.search(r"(?:(?<!\w)|(?<=\b[בלמה]))" + re.escape(proposed) + r"(?!\w)", primary)
    return primary[match.start():match.end()] if match else None


def bound_article(primary, destinations, default):
    """Check the exact pre-dispatch scope again, including legacy deterministic searches."""
    entries = [d for d in destinations if d.startswith(_ARTICLE_PREFIX)]
    if len(entries) != 1 or not entries[0].endswith(_ARTICLE_SUFFIX):
        return None
    if entries[0] == wiki_query_scope(default):
        return default
    return article_span(primary, entries[0][len(_ARTICLE_PREFIX):-len(_ARTICLE_SUFFIX)])


def query_scope(text):
    return f"Mwmbl search query: {text}"


def is_search_page(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host == SEARCH_HOST or host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
        return True
    keys = {key.casefold() for key, _ in parse_qsl(parts.query)}
    return bool({"q", "query", "search", "search_query"} & keys and parts.path.rstrip("/") in ("", "/search", "/results"))


_COLLECTION = re.compile(r"/(?:topics?|tags?|category|section|search)(?:/|$)", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_PROSPECTIVE = re.compile(r"\b(?:anticipat\w*|ahead|delay\w*|preview|scheduled|upcoming|will|postpone\w*)\b", re.I)


def lead_score(item, query):
    """Rank article-level leads ahead of listings and previews for historical questions."""
    parts = urlsplit(item["url"])
    title = item["title"]
    path = unquote(parts.path).replace("-", " ").replace("_", " ")
    words = terms(query)
    wanted_years = set(_YEAR.findall(query))
    years = set(_YEAR.findall(title + " " + path))
    has_date = bool(wanted_years & years)
    other_event = bool(wanted_years and years and not has_date)
    generic = parts.path in ("", "/") or bool(_COLLECTION.search(parts.path))
    return (4 * len(words & terms(title)) + 2 * len(words & terms(path))
            + len(words & terms(item.get("snippet", ""))) + 4 * has_date - 15 * other_event
            - 18 * generic - 10 * bool(_PROSPECTIVE.search(title + " " + path)))


def _highlighted_text(parts, maximum):
    if not isinstance(parts, list):
        return ""
    pieces = [part["value"][:maximum] for part in parts[:128]
              if isinstance(part, dict) and isinstance(part.get("value"), str)]
    return clean_text(" ".join("".join(pieces).split()), maximum)


async def search(transport, capability, query, limit, validate_url, *, upgrade_http=False):
    if (not isinstance(query, str) or not query.strip() or clean_text(query, 360) != query
            or type(limit) is not int or not 1 <= limit <= 16):
        raise IntegrationError("invalid_arguments", "Invalid secondary web search")
    scoped = replace(capability, destinations=(SEARCH_HOST,), max_bytes=min(_MAX_BYTES, capability.max_bytes))
    response = await http_request(transport, scoped, "GET", SEARCH_ENDPOINT + "?" + urlencode({"s": query}),
                                  headers={"Accept": "application/json"})
    media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if response.status != 200 or media != "application/json" or len(response.body) > scoped.max_bytes:
        raise IntegrationError("invalid_response", "The secondary search index did not return a bounded JSON feed")
    rows = json_response(response)
    if not isinstance(rows, list):
        raise IntegrationError("invalid_response", "The secondary search index returned an invalid result list")
    seen = set()
    items = []
    for row in rows[:100]:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        url = publisher_url(row["url"], validate_url, upgrade_http=upgrade_http)
        title = _highlighted_text(row.get("title"), 240)
        if not url or not title or url in seen or is_search_page(url):
            continue
        seen.add(url)
        items.append({"url": url, "title": title, "snippet": _highlighted_text(row.get("extract"), 500)})
    items.sort(key=lambda item: lead_score(item, query), reverse=True)
    return {"items": items[:limit]}
