"""Scoped alternate search terms, topical lead selection and evidence from event calendars."""

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import re
from urllib.parse import quote, unquote, urlsplit

from orchestration.web_intent import individual_query_review, public_question_private, public_site_inquiry
from security.integration_vault import redact

from . import artist_directory, event_evidence, secondary_discovery, web_index
from .adapter_support import http_request
from .net import MAX_RESPONSE_BYTES, host_of, public_resource_host
from .public_sources import _source_text
from .research_relevance import live_topic, subject_words
from .research_traversal import discovery_terms
from .sdk import IntegrationError
from .source_routes import fallback_query


def venue_subject(question):
    """Identify the named organization separately from the visitor's requested facts."""
    text = " ".join(question.strip(" .?!").split())
    if not text or len(text) > 360 or public_question_private(text) or individual_query_review(text):
        return None
    target = re.search(
        r"\b(?:באתר|בעמוד)(?: הרשמי)? של (.+?)"
        r"(?:,| (?:באיז[הו]|מה|מתי|האם|כמה|את|מועד|זמני|שעות|לוח|דמי|מחיר|כרטיסי)\b)", text)
    if not target:
        target = re.search(
            r"\b(?:כרטיס(?:י|ים)? כניסה|כניסה|ביקור|כרטיס|נפתח|כרטיסים|שעות (?:ה)?פתיחה|שעות (?:ה)?ביקור)"
            r"(?: (?:רגיל|רגילה|למבוגר|לילד|ליום|יומי|עבור|של)){0,3} (?!ב(?:ימי|יום|חודש|שנת)\b)[בל](.+?)"
            r"(?= (?:לפי|בימי|ביום|בחודש|בשנת|היום|מחר|באתר|עבור|למבוגר|עם|ללא)\b|$)", text)
    if not target:
        return None
    name = target[1].strip().replace("״", '"')
    if 2 <= len(name.split()) <= 7 and re.fullmatch(r"""[א-ת][א-ת׳'" ־-]{2,86}""", name):
        return name
    return None


def article_terms(primary, wider=False):
    if publisher := secondary_discovery.publisher_query(primary):
        return publisher[0]
    if wider and (subject := venue_subject(primary)):
        return subject
    return secondary_discovery.entity_query(primary)


def keywords(question):
    """Create terms only from one public question, before seeing any untrusted results."""
    if (not question or public_question_private(question) or individual_query_review(question)
            or "://" in question or live_topic(question) == "weather"):
        return None
    if subject := event_evidence.artist(question):
        return subject + (" הופעות" if re.search("[א-ת]", subject) else " upcoming concerts")
    if publisher := secondary_discovery.publisher_query(question):
        return publisher[1]
    if subject := venue_subject(question):
        before, found, after = question.rstrip(" .?!").rpartition(subject)
        if found and after:
            # A generic venue shortcut would lose dates and entry conditions.
            details = re.sub(r"\b[בל]$", "", before) + " " + after
            return secondary_discovery.subject_terms(subject, details)
        if re.search(r"\b(?:כמה עולה|תעריף|מחיר|דמי|עלות)\b", question):
            return subject + " מחיר כניסה " + ("למבוגר" if "למבוגר" in question else "כרטיסים")
        if re.search(r"\b(?:שעה|שעות|נפתח[א-ת]*|נסגר[א-ת]*|פתיחה|סגירה)\b", question):
            return subject + " שעות פתיחה"
    text = fallback_query(question).strip(" .,!?:")
    text = re.sub(r"^(?:according to|based on|using) (?:the )?(.{2,50}?)(?:['’]s)? (?:official )?website,? ",
                  r"\1 ", text, flags=re.I)
    text = re.sub(r"^(?:(?:check|search|look up)(?: online| the web)?(?: for)?|"
                  r"(?:ת?בדוק|ת?מצא|ת?חפש)(?: לי)?(?: באינטרנט| ברשת)?|"
                  r"when (?:is|does)|where (?:is|can)|what (?:are|is)|מהן|מהם|מה|מתי)\s+", "", text, flags=re.I)
    if public_site_inquiry(question):
        text = re.sub(r"^(?:באתר|בעמוד)(?: הרשמי)? (?:של )?", "", text)
        text = re.sub(r"\b(?:באיזו שעה|באיזה יום|מתי) (?:הוא |היא |הם )?(?:נפתח|נסגר)[א-ת]*\b",
                      "שעות פתיחה", text)
    if len(text.split()) > 7:
        # Use these terms for finding leads only. Verification receives the original question.
        text = re.sub(r"\b(?:please|could|would|how many|which|does|what|make up|is|are|the|of|"
                      r"on|for|and|cite|using|איך|האם|באיזה|יש|לפי|מהם|הוא|היא|את|של|בבקשה)\b", " ", text, flags=re.I)
        text = " ".join(text.split())
    return text if 3 <= len(text) <= 360 and not public_question_private(text) else None


def calendar_urls(subject):
    """Only the performer slug can vary. The calling policy binds both complete URLs."""
    if not subject or not re.fullmatch(r"[א-ת][א-ת׳'’ ־-]{1,71}", subject):
        return ()
    slug = quote(subject.replace(" ", "-"), safe="")
    return (f"https://www.mevalim.co.il/shows/{slug}/", f"https://keeponapp.com/{quote('הופעות')}/{slug}")


def scope(question):
    text = keywords(question)
    if not text:
        return ()
    subject = event_evidence.artist(question)
    urls = calendar_urls(subject)
    return (f"GET {web_index.SEARCH_ENDPOINT}", web_index.query_scope(text), *(f"GET {url}" for url in urls),
            *artist_directory.scope(subject))


def topical_leads(terms, items, private):
    """Require topic overlap before spending a page read. No snippet becomes a source."""
    wanted = discovery_terms(terms) & subject_words(terms)
    if not wanted:
        wanted = discovery_terms(terms)
    for item in items:
        if redact(item, private) != item:
            continue
        text = " ".join((item["title"], unquote(urlsplit(item["url"]).path), item.get("snippet", "")))
        seen = discovery_terms(text)
        forms = seen | {word[1:] for word in seen if len(word) > 3 and word[0] in "הובמל"}
        hits = {word for word in wanted if word in forms or
                (len(word) > 3 and word[0] in "הובמל" and word[1:] in forms)}
        if hits and len(hits) >= min(2, len(wanted)):
            yield item


async def listing(url, subject, capability, transport, *, hebrew, alias=None):
    """Read only a bound calendar URL or a validated public result through the counted transport."""
    host = public_resource_host(url)
    scoped = replace(capability, destinations=(host,))
    response = await http_request(transport, scoped, "GET", url, headers={"Accept": "text/html"})
    content_type = response.headers.get("content-type", "").lower()
    if (response.status != 200 or response.truncated or len(response.body) > MAX_RESPONSE_BYTES
            or content_type.partition(";")[0].strip() not in {"text/html", "application/xhtml+xml"}
            or host_of(response.url).removeprefix("www.") != host.removeprefix("www.")):
        raise IntegrationError("invalid_response", "No complete public event calendar was available")
    if alias and not artist_directory.matches_calendar(url, response.url):
        return None
    markup = _source_text(response.body, content_type, True)
    now = datetime.now(timezone.utc)
    event = event_evidence.inspect_listing(markup, alias or subject, now=now, calendar=bool(alias))
    if not event:
        return None
    if event.get("year"):
        year = event["year"]
        text = (f"לפי Songkick, אין כרגע הופעות מתוכננות של {subject} בשנת {year}. "
                "לא מצאתי תאריך מאומת להופעה הבאה." if hebrew else
                f"Songkick lists no concerts for {subject} in {year}. I could not verify a later date.")
        detail = event["quote"]
    elif event.get("date"):
        day = datetime.fromisoformat(event["date"])
        venue = event["venue"]
        text = (f"התאריך הקרוב ביותר שמצאתי בלוח עבור {subject} הוא {day:%d.%m.%Y} ב־{venue}."
                if hebrew else f"The earliest date I found on this calendar for {subject} is {day:%Y-%m-%d} at {venue}.")
        detail = f"{alias} · {event['date']} · {venue}"
    elif event["status"] == "scheduled":
        local = datetime.fromisoformat(event["start"])
        venue = event["venue"]
        text = (f"המועד הקרוב ביותר שמצאתי בלוח עבור {subject} הוא {local:%d.%m.%Y} בשעה "
                f"{local:%H:%M} לפי הזמן המקומי. מקום ההופעה הוא {venue}." if hebrew else
                f"The earliest performance I found on this calendar for {subject} is "
                f"{local:%Y-%m-%d} at {local:%H:%M} local time, at {venue}.")
        detail = f"{subject} · {event['start']} · {venue}"
    else:
        text = (f"בלוח של {host} לא מופיע כרגע מועד עתידי עבור {subject}."
                if hebrew else f"{host} lists no upcoming dates for {subject}.")
        detail = event["quote"]
    return {"url": response.url, "title": f"{subject} · {host}", "text": detail, "retrieved_at": now.isoformat(),
            "sha256": hashlib.sha256(response.body).hexdigest(), "media_type": "text/html",
            "schedule": event, "summary": text}


def calendar_assessment(evidence, listings, today):
    """A calendar supports its own listing, never universal absence or availability."""
    sources = {row["url"]: row for row in listings}
    findings = []
    for row in evidence:
        quote = row["excerpt"]
        original = sources[row["url"]]
        findings.append({"kind": "explicit", "source": row["id"], "start": 0, "end": len(quote),
                         "quote": quote, "text": original["summary"], "mentions": []})
    if listings[0]["schedule"]["status"] == "unlisted":
        gaps = [{"reason": "no_announced_date"}]
    else:
        gaps = [{"reason": "independent_source_missing"}]
    return {"as_of_utc": today.isoformat(), "status": "partial", "constraints": [], "findings": findings,
            "gaps": gaps, "conflicts": [], "duplicates": [], "observation_dates": {}}
