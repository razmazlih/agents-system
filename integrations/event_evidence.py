"""Recognize narrowly scoped artist queries and inspect one bounded, inert listing."""

from datetime import date, datetime, timedelta, timezone
import json
import re

from .net import MAX_RESPONSE_BYTES
from .public_sources import _PageText, _lines


_ARTIST = r"[A-Za-zא-ת]+(?:['’׳־ -][A-Za-zא-ת]+){0,4}?"
_PATTERNS = tuple(re.compile(pattern.replace("ARTIST", f"({_ARTIST})"), re.I) for pattern in (
    r"(?:מתי|באיזה תאריך|מה התאריך של|מה מועד) (?:יש |תהיה |תתקיים |מתקיימת |צפויה )?"
    r"(?:ה?הופעה(?: ה?באה| ה?קרובה)?|ה?מופע(?: ה?בא| ה?קרוב)?|ה?קונצרט(?: ה?בא| ה?קרוב)?) (?:של |ל)ARTIST",
    r"מתי (?:יש |יהיו )?הופעות(?: קרובות)? של ARTIST",
    r"מתי (?:יש |תהיה )?לARTIST הופעה(?: קרובה| נוספת)?",
    r"מתי ARTIST (?:מופיע(?:ה|ים|ות)?|יופיע(?:ו)?|תופיע)(?: שוב| בפעם הבאה| בקרוב)?",
    r"מתי (?:מופיע(?:ה|ים|ות)?|יופיע(?:ו)?|תופיע) ARTIST(?: שוב| בפעם הבאה)?",
    r"(?:מתי |מהן |מתי יש )?(?:לוח ה?הופעות|ה?הופעות ה?קרובות|ההופעה ה(?:קרובה|באה)) של ARTIST",
    r"when(?: is|'s|’s) ARTIST['’]s next (?:concert|show|gig|performance)",
    r"when (?:does|will) ARTIST (?:perform|play) next",
    r"when is ARTIST (?:performing|playing) next",
    r"when is the next ARTIST (?:concert|show|gig)",
    r"(?:when is the )?(?:next|upcoming) (?:concerts?|shows?|gigs?) (?:by|for|of) ARTIST",
))
# Qualifiers must never be silently dropped from a lookup.
_OTHER = re.compile(
    r"\b(?:on|at|in|near|outside|around|for|and|or|with|next|today|tonight|tomorrow|after|before|this|week|month|year|"
    r"my|our|first|last|previous|court|tv|episode|movie|film|appearance|match|game|eclipse|moon|team|comet|planet|festival|bandmate|"
    r"היום|מחר|מחרתיים|הערב|השבוע|החודש|השנה|בסוף|כל|לי|שלך|כאן|אחרי|לפני|הבאה|הקרובה|ליד|באזור|שלי|שלנו|"
    r"של|או|עם|נגד|וגם|הירח|החמה|השמש|שביט|הסדרה|העונה|המשחק|קבוצה|הקבוצה|נבחרת|הנבחרת|ליגה|הליגה|שחקן|השחקן|משפט|המשפט|"
    r"ההודעה|הודעה|התראה|ההתראה|הכפתור|השגיאה|המסך|חיוב|החיוב|המספר|התוכנית|בטלוויזיה|הדמות|הפרק|"
    r"הראשונה|האחרונה|שוב|בקרוב|למחר|לשבוע|בארץ|בצפון|בדרום)\b| ב[א-ת]{2,}\b", re.I,
)


def artist(question: str) -> str | None:
    """Return just the public subject of a standalone next-performance question."""
    from orchestration.web_intent import individual_query_review, public_question_private

    if (not isinstance(question, str) or len(question) > 180 or public_question_private(question)
            or individual_query_review(question)):
        return None
    text = " ".join(question.split()).rstrip(".?").strip()
    for pattern in _PATTERNS:
        if match := pattern.fullmatch(text):
            value = match[1]
            if 2 <= len(value) <= 72 and not _OTHER.search(value):
                return value
    return None


def _label(value):
    if not isinstance(value, str) or len(value) > 120 or not value.isprintable():
        return None
    value = " ".join(value.split())
    if not re.fullmatch(r"[\w '’׳״־&,()–—.·-]{1,96}", value) or not any(c.isalpha() for c in value):
        return None
    return value


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous structured data")
    return result


def _schema(value):
    context = value.get("@context", "https://schema.org")
    return isinstance(context, str) and context.rstrip("/") in ("https://schema.org", "http://schema.org")


class _Listing(_PageText):
    """Keep visible lines separate from literal, top-level schema.org records."""

    def __init__(self):
        super().__init__()
        self.events = []
        self.structured = False

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if tag == "script":
            self.structured = (self._excluded in ([], ["head"]) and "src" not in props and
                               len(props) == len(attrs) and (props.get("aria-hidden") or "").lower() != "true" and
                               (props.get("type") or "").strip().lower() == "application/ld+json")
        ignored = tag in {"title", "textarea", "s", "del", "pre", "code", "option", "blockquote"}
        if ignored or "hidden" in props or re.search(
                r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", props.get("style") or "", re.I):
            attrs = [*attrs, ("hidden", "")]
            self.structured = False
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "script":
            self.structured = False
        super().handle_endtag(tag)

    def handle_data(self, data):
        if not self.structured:
            super().handle_data(data)
            return
        if len(data) > 128_000:
            return
        try:
            doc = json.loads(data, object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            return
        if isinstance(doc, dict) and not _schema(doc):
            return
        items = doc.get("@graph", [doc]) if isinstance(doc, dict) else doc
        if not isinstance(items, list) or len(items) > 192:
            return
        for item in items:
            if isinstance(item, dict) and _schema(item) and item.get("@type") in ("MusicEvent", "Event"):
                if len(self.events) >= 192:
                    raise ValueError("Too many event records")
                self.events.append(item)


def _matches(item, subject):
    if "performer" not in item:
        names = [item.get("name")]
    else:
        performers = item["performer"]
        if not isinstance(performers, list):
            performers = [performers]
        names = [row.get("name") if isinstance(row, dict) else row for row in performers[:32]]
    return any((_label(name) or "").casefold() == subject.casefold() for name in names)


def _date(value):
    if not isinstance(value, str) or value.endswith("-00:00") or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00))", value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _venue(item):
    location = item.get("location")
    if not isinstance(location, dict):
        return _label(location)
    name = _label(location.get("name"))
    address = location.get("address")
    city = _label(address.get("addressLocality")) if isinstance(address, dict) else None
    if name and city and city.casefold() not in name.casefold() and len(name) + len(city) <= 94:
        return f"{name}, {city}"
    return name


_MONTHS = "ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר".split()


def _absence(body, subject, now):
    # A missing event array, headline, offer status or reference to another artist is not a denial.
    who = re.escape(subject)
    pattern = re.compile(
        rf"(?:נכון ל[-־]?{now.day} ב{_MONTHS[now.month - 1]} {now.year}:? )?"
        rf"(?:אין תאריכים קרובים כרגע [-–־] הופעות קרובות של {who}|"
        rf"אין (?:כרגע )?(?:הופעה מוכרזת|הופעות קרובות|מועד מוכרז|תאריכים קרובים) של {who}"
        rf"(?: בחנויות הכרטיסים שאנחנו סורקים)?|no upcoming (?:concerts|shows|dates) for {who})(?=$|\. |, ואין )", re.I)
    for line in _lines("".join(body)).splitlines():
        match = pattern.match(line.rstrip("."))
        if match and len(match[0]) <= 220:
            return match[0]
    return None


def inspect_listing(markup: str, subject: str, *, now: datetime, calendar=False) -> dict | None:
    """Choose the earliest dated performance on this page only, never a publication date."""
    if (not isinstance(markup, str) or len(markup) > MAX_RESPONSE_BYTES or not _label(subject)
            or not isinstance(now, datetime) or now.utcoffset() is None):
        return None
    page = _Listing()
    try:
        page.feed(markup)
        page.close()
    except (ValueError, AssertionError, RecursionError):
        return None
    if page.password_field:
        return None
    absence = _absence(page.body, subject, now)
    year_notice = None
    if calendar:
        notice = f"Unfortunately there are no concert dates for {subject} scheduled in {now.year}."
        if notice in _lines("".join(page.body)).splitlines():
            year_notice = notice
    dates, rejected = {}, set()
    # A date without a clock is meaningful on a resolved calendar, but a show
    # on today's local date might already have ended anywhere in the world.
    latest_today = now.astimezone(timezone(timedelta(hours=14))).date()
    days, rejected_days = {}, set()
    for item in page.events:
        if not _matches(item, subject):
            continue
        start = _date(item.get("startDate"))
        raw = item.get("startDate")
        day_only = calendar and isinstance(raw, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw)
        if day_only:
            try:
                start = date.fromisoformat(raw)
            except ValueError:
                continue
            if start <= latest_today:
                continue
        elif start is None or start <= now:
            continue
        records, invalid = (days, rejected_days) if day_only else (dates, rejected)
        name, venue = _label(item.get("name")), _venue(item)
        status = item.get("eventStatus", "EventScheduled")
        if (not name or not venue or not isinstance(status, str)
                or (day_only and item.get("endDate", raw) != raw)
                or (not day_only and "endDate" in item and (_date(item["endDate"]) or start) <= start)
                or not re.fullmatch(r"(?:https?://schema\.org/)?EventScheduled", status)
                or re.search(r"\b(?:cancell?ed|postponed|בוטל[הו]?|נדח[הו])\b", name, re.I)):
            invalid.add(start)
            continue
        if start in records and records[start] != (name, venue):
            invalid.add(start)
        records[start] = (name, venue)
    if (dates or days) and (absence or year_notice):
        return None
    if year_notice:
        return {"status": "unlisted", "quote": year_notice, "year": now.year}
    valid = dates.keys() - rejected
    valid_days = days.keys() - rejected_days
    if valid_days and (not valid or min(valid_days) < min(valid).date()):
        day = min(valid_days)
        name, venue = days[day]
        return {"status": "scheduled", "date": day.isoformat(), "venue": venue, "name": name}
    if valid:
        start = min(valid)
        name, venue = dates[start]
        return {"status": "scheduled", "start": start.isoformat(), "venue": venue, "name": name}
    if absence:
        return {"status": "unlisted", "quote": absence}
    return None
