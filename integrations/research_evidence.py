"""Evidence attached to a single approved read. No network, tools, model or state."""

from calendar import day_name
from datetime import date, datetime, timezone
import re
from urllib.parse import urlsplit

from . import sports
from .research_cost import rate_component
from .research_fields import field_findings
from .research_relevance import _matches, live_passage, live_topic, requested_day, subject_words, technical_identifiers
from .research_traversal import discovery_terms, terms


# The first expression identifies a requested check. The second finds a possible
# supporting passage. A mention is useful for planning, but never proves entitlement.
_MONEY = (r"(?:[$€£₪]\s*\d|\b(?:USD|GBP|EUR|ILS|NIS)\s*\d|"
          r"(?<![\d.,])\d[\d.,]*\s*(?:[$€£₪]|USD|GBP|EUR|ILS|NIS|שקל))")
_FACETS = {
    "price": (r"\b(?:pric\w*|costs?|fees?|charges?)\b|מחיר|עלות|תעריף", _MONEY, "price and currency", "מחיר ומטבע"),
    "stock": (r"\bstock\b|inventory|מלאי", r"in stock|out of stock|stock (?:level|status)|sold out|במלאי|המלאי אזל", "stock", "מלאי"),
    "ordering": (r"\border(?:able)?\b|\bbook(?:able)?\b|להזמין|הזמנה", r"(?:can|cannot|can't|available to|unable to) (?:order|book)|book now|available for (?:order|booking)|pre.?order|הזמנה מוקדמת|ניתן להזמין|אפשר להזמין|לא זמין להזמנה", "ability to order", "אפשרות להזמין"),
    "eligibility": (r"\beligib\w*|qualif(?:y|ies)|זכא|להירשם", r"eligib|qualif|may (?:apply|join)|open to|זכא|רשאי|פתוח ל", "eligibility", "זכאות"),
    "deadline": (r"deadline|closing date|מועד אחרון|עד מתי", r"deadline|close[sd]? (?:on|at)|submit by|מועד אחרון|הגשה עד", "deadline", "מועד אחרון"),
    "refund": (r"refund|cancell?ation|החזר|ביטול", r"refund|cancell?ation|החזר|ביטול", "refund or cancellation terms", "החזר או ביטול"),
    "release": (r"stable (?:release|version)|latest (?:release|version)|גרסה יציבה|הגרסה היציבה", r"\bv?\d+\.\d+\b", "release version", "מספר גרסה"),
    "effective": (r"effective date|enter(?:s|ed)? into (?:force|effect)|כניסה לתוקף|נכנס.{0,3} לתוקף", r"effective (?:from|on|date)|in(?:to)? force|תחול(?:ה|תו)|לתוקף", "effective date", "מועד תחולה"),
}
_FACETS = {key: (re.compile(ask, re.I), re.compile(support, re.I), en, he)
           for key, (ask, support, en, he) in _FACETS.items()}
_HOURS = re.compile(r"\b(?:(?P<period>(?:opening|operating|business|visiting|office) hours|"
                    r"ו?שעות (?:ה?פתיחה|ה?פעילות|ה?ביקור))|"
                    r"(?:when|what time) (?:does|do|will) [^?.!]{1,72} (?:open|close)|"
                    r"מתי [^?.!]{1,64} (?:נפתח\w*|נסגר\w*))\b", re.I)
_TRANSIENT = re.compile(r"\b(?:available|availability|inventory|stock|today|right now|prices?|pricing|costs?|fees?|charges?|bookable)\b|היום|כרגע|מלאי|מחיר|עלות|תעריף|זמינות|להזמין", re.I)
_LATEST = re.compile(r"\b(?:latest|currently|current|now)\b|עדכני|כיום|הנוכח", re.I)
_DOCUMENT = re.compile(r"\b(?:manual|documentation|architecture|specification|historical|annual report)\b|תיעוד|מפרט|היסטורי|דוח שנתי", re.I)
# Only language assigning a date to a *status* supplies an observation date.
# Page update, publication, effective and retrieval times have different meanings.
_OBSERVATION = re.compile(r"(?:as (?:of|at)|status (?:on|at)|observed(?: on| at)?|checked(?: on| at)?|נכון ל(?:מועד|יום|תאריך)?[־-]?|נבדק ב[־-]?)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2})(?!\d)", re.I)
_TIMESTAMP = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?!\d)", re.I)
_NOW = re.compile(r"\b(?:today|currently|current|now|latest)\b|היום|כעת|כיום|כרגע", re.I)
_HISTORICAL = re.compile(r"\b(?:historical|historically|was|were|in 20\d\d)\b|היסטור|היה ב", re.I)
_COMPARE = re.compile(r"\b(?:compare|versus|vs|contrast)\b|השוו|השווה|לעומת", re.I)
_SCOPE = re.compile(r'"([^"\n]{2,60})"|“([^”\n]{2,60})”|(?<!\w)([\w.-]*[a-zA-Z][\w.-]*\d[\w.-]*|\d+(?:\.\d+){1,4}|\d+\s*(?:GiB|GB|MiB|TB|GB/s|GPU)s?)(?!\w)', re.I)
_SENTENCE = re.compile(r"[^\n]+?(?:[.!?](?=\s|$)|(?=\n|$))")
_CLAUSE = re.compile(r"[;；]|\s+(?:whereas|but|while|ואילו|אך)\s+|(?<!\d),\s+(?=\w+ (?:costs?|charges?|עולה)\b)", re.I)
_STATUS_VALUE = re.compile(
    r"\b(?:not (?:currently )?out of stock|לא אזל מהמלאי|"
    r"(?P<negative>(?:not (?:currently |yet )?|no longer |never )in stock|out of stock|sold out|"
    r"אזל מהמלאי|(?:לא|אינו|אינה) (?:קיים |קיימת |זמין |זמינה )?במלאי)|"
    r"(?:(?:currently )?in stock|(?:קיים |קיימת |זמין |זמינה )?במלאי))\b", re.I)
_ELIGIBILITY_VALUE = re.compile(
    r"\b(?:not ineligible|(?P<negative>(?:not (?:currently |yet )?|no longer |never )eligible|ineligible|"
    r"(?:לא|אינו|אינה|אינם) זכאי(?:ת|ם|ות)?)|eligible|זכאי(?:ת|ם|ות)?)\b", re.I)
_CONDITIONAL = re.compile(r"\b(?:only if|unless|subject to|provided that|רק אם|בתנאי|בכפוף)\b", re.I)
_UNCONFIRMED = re.compile(
    r"\b(?:(?:unclear|unknown|unconfirmed|cannot confirm|could not confirm) (?:if|whether)|"
    r"לא (?:ברור|ידוע) אם|לא (?:אושר|אומת) ש[א-ת]*)\b", re.I)
_AMOUNT = re.compile(_MONEY + r"(?:[\d.,]*)", re.I)
# Keep observation timestamps in the comparison frame. Only compare the reported times.
_TIME = (r"(?:\d{1,2}:\d{2}(?::\d{2})?(?:[ \t]*[ap]\.?m\b)?|"
         r"(?<![\d.:])(?:0?[1-9]|1[0-2])[ \t]*[ap]\.?m\b)")
_CLOCK = re.compile(r"(?<!\d)(?<!\d:)" + _TIME + r"(?!\d)", re.I)
_PERCENT = r"(?:%|percent\b|אחוז(?:ים)?\b)"
_RATE = re.compile(r"(?<![\d.,])(?:[−-])?\d+(?:[.,]\d+)*\s*" + _PERCENT, re.I)
_FIGURE = re.compile(
    r"((?:(?<!\w)[−-])?(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{1,2}/\d{1,2}/\d{4}|"
    + _TIME + r"|\d+(?:[.,]\d+)*))"
    r"(?:\s*(" + _PERCENT + r"))?", re.I,
)
_POS_ORDER = re.compile(r"\b(?:can (?:order|book)|orderable|bookable|available (?:to|for) (?:order|book))\b|(?<!לא )(?<!אי )(?:ניתן|אפשר) להזמין", re.I)
_NEG_ORDER = re.compile(r"pre[- ]?order|not (?:yet )?available|cannot (?:order|book)|out of stock|הזמנה מוקדמת|לא ניתן להזמין|אזל מהמלאי", re.I)


def cache_age(question):
    if _TRANSIENT.search(question) or _LATEST.search(question) or _HOURS.search(question) and not _HISTORICAL.search(question):
        return 0
    return 900 if _DOCUMENT.search(question) else 0


def figures(text):
    """Keep a signed value, date, time or percentage together across both citation checks."""
    result = set()
    for value, percent in _FIGURE.findall(text):
        ampm = re.fullmatch(r"(\d{1,2})(:\d{2}(?::\d{2})?)?[ \t]*([ap])\.?m", value, re.I)
        if ampm and 1 <= int(ampm[1]) <= 12:
            hour = int(ampm[1]) % 12 + (12 if ampm[3].casefold() == "p" else 0)
            value = f"{hour:02}{ampm[2] or ':00'}"
        elif re.match(r"\d:", value):
            value = "0" + value
        # A dated event still supports a year-only answer. Do not release day/month
        # components that could be recombined into a different date or number.
        if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", value):
            result.add(value[:4])
        elif re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", value):
            result.add(value[-4:])
        result.add(value.replace("−", "-") + ("%" if percent else ""))
    return result


_PREFERENCE = re.compile(r"(?:\b(?:preferably|ideally|prefer)\b|רצוי|עדיף).*?(?=\b(?:must|required)\b|חובה|[;?!]|$)", re.I)
_ATTRIBUTION = re.compile(
    r"(?:(?:\baccording to|\bbased on|\bas reported by|\busing|\bלפי|\bעל פי|\bבהתבסס על)\s+)?"
    r"https?://\S+", re.I)


def _prose(question):
    # A publisher path, year or attribution is not a subject or a condition.
    return _ATTRIBUTION.sub(" ", question).strip()


def _question_checks(question):
    clean = _TIMESTAMP.sub(" ", _prose(question))
    required = _PREFERENCE.sub(" ", clean)
    checks = [(k, bool(ask.search(required))) for k, (ask, _, _, _) in _FACETS.items() if ask.search(clean)]
    literals = [next(part for part in match.groups() if part).strip(".,-") for match in _SCOPE.finditer(clean)]
    return checks, [(value, _includes(required, value)) for value in dict.fromkeys(literals)][:12]


def _mentioned(key, passage):
    return bool(_FACETS[key][1].search(passage))


def _includes(passage, literal):
    return bool(re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)", passage, re.I))


def matches_check(check, passage):
    """Possible coverage for a label or literal. A match is never proof of a fact."""
    if "literal" in check:
        return _includes(passage, check["literal"])
    field = check["field"]
    return bool(_FACETS[field][0].search(passage) or _mentioned(field, passage))


def _status_date(passage):
    days = set()
    for value in _OBSERVATION.findall(passage):
        try:
            days.add(date.fromisoformat(value))
        except ValueError:
            continue
    # Multiple different 'as of' statements in one passage need interpretation.
    return next(iter(days)) if len(days) == 1 else None


def _reference_day(question, today):
    # In "today compared with the price as of <old date>", the latter constrains
    # the historical half. An explicit introductory reference date sets the run day.
    question = _prose(question)
    if _NOW.search(question) and not _OBSERVATION.match(question.lstrip()):
        return today
    return _status_date(question) or today


def _comparable(value):
    """Ignore decimal padding for comparison only. Preserve exact source anchors."""
    return re.sub(r"(?<![\d.,])\d+\.\d{1,2}(?![\d,])", lambda m: m[0].rstrip("0").rstrip("."), value)


_DYNAMIC_VALUES = {"deadline": _TIMESTAMP, "effective": _TIMESTAMP,
                   "release": re.compile(r"(?<![\w.])v?\d+(?:\.\d+){1,4}(?!\.\d|\w)")}


def source_conflicts(sources, question=""):
    # Compare only matching sentence frames, context and units. Different tiers,
    # quantities or locations must not be collapsed just because a number differs.
    comparisons = {}
    conflicts = []
    prose = _prose(question)
    requested = [(k, pattern) for k, pattern in _DYNAMIC_VALUES.items() if _FACETS[k][0].search(prose)]
    compared = terms(question) if _COMPARE.search(question) else set()
    for row in sources:
        for match in _SENTENCE.finditer(row["excerpt"]):
            original = " ".join(match[0].split())
            for field, pattern in (("stock", _STATUS_VALUE), ("eligibility", _ELIGIBILITY_VALUE),
                                   ("price", _AMOUNT), ("time", _CLOCK), ("percentage", _RATE),
                                   ("measurement", _FIGURE), *requested):
                # Preserve case-sensitive unit prefixes (e.g. mW versus MW).
                sentence = original if field == "measurement" else original.casefold()
                scope = sentence
                if field in _DYNAMIC_VALUES:
                    if not _FACETS[field][0].search(sentence):
                        continue
                    # Observation dates belong to the comparison frame. Keep
                    # offsets stable while looking only for the reported value.
                    scope = _OBSERVATION.sub(lambda m: " " * len(m[0]), sentence)
                values = [v for v in pattern.finditer(scope) if field != "measurement" or _quantity_suffix(v)]
                if field == "time" and values:
                    stamps = [m.span() for m in _TIMESTAMP.finditer(sentence)]
                    values = [v for v in values if not any(start <= v.start() < end for start, end in stamps)]
                multiple = field in {"time", "percentage", "measurement"}
                if not values or len(values) != 1 and not multiple:
                    continue
                if multiple:
                    normalized = tuple(figures(_comparable(item[0])) for item in values)
                    frame = sentence
                    for item in reversed(values):
                        frame = frame[:item.start()] + "#" + field + frame[item.end():]
                else:
                    value = values[0]
                    if field == "price":
                        normalized = _comparable(value[0])
                        replacement = re.sub(r"[\d.,]+", "#", normalized)
                    else:
                        if field in _DYNAMIC_VALUES:
                            normalized = value[0].removeprefix("v")  # Version components are not decimals.
                        else:
                            normalized = "negative" if value["negative"] else "positive"
                        replacement = "#" + field
                    frame = sentence[:value.start()] + replacement + sentence[value.end():]
                # 'Price: $...' alone lacks a subject. Include title for short rows.
                if len(terms(frame)) < 3:
                    frame = row.get("title", "").casefold() + " " + frame
                # Identical generic sentences may describe different subjects
                # in a comparison. Use only titles anchored in the question.
                subject = (terms(row.get("title", "")) & compared) - terms(frame) if compared else set()
                prior = comparisons.setdefault((field, frame), {})
                for sid, (reported, scope) in prior.items():
                    if subject - scope and scope - subject:
                        continue
                    if reported != normalized and sid != row["id"]:
                        pair = {"field": field, "sources": [sid, row["id"]]}
                        if pair not in conflicts and len(conflicts) < 8:
                            conflicts.append(pair)
                prior.setdefault(row["id"], (normalized, subject))
    return conflicts


def _gap(code, **detail):
    return {"reason": code, **detail}


def _review(question, sources, today):
    fields, literals = _question_checks(question)
    checks = []
    for field, required in fields:
        checks.append({"field": field, "required": required, "mentions": [r["id"] for r in sources if _mentioned(field, r["excerpt"])]})
    for literal, required in literals:
        checks.append({"literal": literal, "required": required, "mentions": [r["id"] for r in sources if _includes(r["excerpt"], literal)]})
    gaps = [_gap("unlocated", **{k: v for k, v in check.items() if k not in {"mentions", "required"}})
            for check in checks if check["required"] and not check["mentions"]]
    observation_days = {row["id"]: _status_date(row["excerpt"]) for row in sources}
    prose = _prose(question)
    volatile = bool((_TRANSIENT.search(prose) or _LATEST.search(prose) or _HOURS.search(prose))
                    and (_NOW.search(prose) or not _HISTORICAL.search(prose)))
    target_day = _reference_day(question, today)
    if live_topic(question):
        target_day = requested_day(question, today) or target_day
        observation_days = {r["id"]: target_day if live_passage(question, r, today) else None for r in sources}
        volatile = True
    if volatile:
        dated = [k for k, value in observation_days.items() if value == target_day]
        if not dated:
            gaps.append(_gap("current_observation_missing", date=target_day.isoformat()))
    return checks, gaps, volatile, observation_days


def needs_search(question, sources):
    if not sources:
        return True
    ranked = [dict(row, id=row.get("id", f"S{i}")) for i, row in enumerate(sources, 1)]
    _, gaps, _, _ = _review(question, ranked, datetime.now(timezone.utc).date())
    return bool(gaps or source_conflicts(ranked, question) or not any(row.get("relevance", 0) for row in ranked))


def nearby_context(passage, quote):
    start = passage.index(quote)
    # Pass the surrounding source text to the verifier, including omitted qualifiers.
    return passage[max(0, start - 180):start + len(quote) + 180]


_STATISTIC = re.compile(
    r"\b(?:(?P<average>average|mean(?!\s*[?!.])|[בה]?ממוצע(?:ת|ים|ות)?)|(?P<median>median|ה?חציון|ה?חציוני(?:ת)?)|"
    r"(?P<maximum>peak|maximum|highest|ה?שיא|ה?מי?רבי(?:ת)?)|(?P<minimum>minimum|lowest|ה?מזערי(?:ת)?))\b", re.I)
# A short label may be on the line above its numeric table cell.
_MEASUREMENT_LINE = re.compile(r"(?:[^\n\d.!?;]{0,40}" + _STATISTIC.pattern
                               + r"[^\n\d.!?;]{0,40}\n(?=[ \t]*[−-]?\d))?" + _SENTENCE.pattern, re.I)
_PERIOD = re.compile(
    r"\b(?:(?P<year>annual(?:ly)?|yearly|per year|ה?שנתי(?:ת)?|לשנה)|"
    r"(?P<month>monthly|per month|ה?חודשי(?:ת)?|לחודש)|(?P<day>daily|per day|ה?יומי(?:ת)?|ליום))\b", re.I)
_PROJECTED = re.compile(r"\b(?:project(?:ed|ion)|forecast\w*|predicted|expected|will be|would be|חזויה?|צפויה?|תחזית)\b", re.I)
_APPROXIMATE = re.compile(
    r"(?:\b(?:about|around|roughly|approx(?:imately)?|nearly|estimated(?: at)?|בקירוב|בערך)\s*|[~≈]|כ[־-]?)(?=\d)", re.I)
_EXACT = re.compile(r"\b(?:exactly|precisely|בדיוק)\s*([−-]?\d+(?:[.,]\d+)*)", re.I)
_RANGE = re.compile(r"\d\s*(?:[–—-]|\bto\b|עד)\s*\d|\bbetween \d[^.;]{0,24} and \d", re.I)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_UNIT = (r"(?P<unit>[KMGT]?[Bb](?:/s|ps)?|[GMkcmnµμ]?(?:m|s|g|Hz|Pa|J|W|V|Wh)(?:/[sh]|[²³])?|mi|min|h|"
         r"(?i:kilomet(?:er|re)s?|met(?:er|re)s?|miles?|milliseconds?|seconds?|minutes?|hours?|days?|lit(?:er|re)s?)|"
         r"קילומטר(?:ים)?|מטר(?:ים)?|שניות|דקות|שעות|ימים)")
_UNITS = re.compile(r"\s*(?:(?P<scale>(?i:thousand|million|billion)|אלף|מיליון|מיליארד)\b\s*)?" + _UNIT + r"?\b")
_REQUESTED_UNIT = re.compile(r"\b(?:in |ב[־-]?)" + _UNIT + r"\b")
_SCALES = {"אלף": "thousand", "מיליון": "million", "מיליארד": "billion"}
_SCALAR_ALIASES = {"kilometer": "km", "kilometre": "km", "קילומטר": "km", "קילומטרים": "km", "mile": "mi",
                   "meter": "m", "metre": "m", "מטר": "m", "מטרים": "m", "millisecond": "ms", "second": "s",
                   "day": "day", "litre": "liter", "liter": "liter",
                   "שניות": "s", "minute": "min", "דקות": "min", "hour": "h", "שעות": "h", "ימים": "day"}


def _unit_name(name):
    return _SCALAR_ALIASES.get(name.casefold().removesuffix("s"), name)


def _quantity_suffix(number):
    suffix = _UNITS.match(number.string, number.end())
    if suffix and (suffix["scale"] or suffix["unit"]):
        return suffix


def _units(statement):
    """Do not let matching digits license a new scale, unit or conversion."""
    units = set()
    for number in _FIGURE.finditer(statement):
        if suffix := _quantity_suffix(number):
            scale = (suffix["scale"] or "").casefold()
            units.add((number[0], _SCALES.get(scale, scale), _unit_name(suffix["unit"] or "")))
    return units


def _other_named_subject(part, wanted):
    names = re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b", part)
    return bool(discovery_terms(" ".join(names)) - wanted)


def _measurement_matcher(question):
    """Require the statistic and subject together. A title alone cannot supply a measurement."""
    prose = _prose(question)
    stats = {m.lastgroup for m in _STATISTIC.finditer(_SCOPE.sub(" ", prose))}
    if not stats:
        return None
    periods = {m.lastgroup for m in _PERIOD.finditer(prose)}
    years = set(_YEAR.findall(prose))
    topic = _REQUESTED_UNIT.sub(" ", _PERIOD.sub(" ", _STATISTIC.sub(" ", prose)))
    wanted = discovery_terms(" ".join(subject_words(topic))) - {"to"}
    names = wanted & discovery_terms(" ".join(re.findall(r"\b[A-Z][\w-]*", topic)))

    def match(part, title=""):
        if (not _FIGURE.search(part) or stats != {m.lastgroup for m in _STATISTIC.finditer(part)}
                or periods - {m.lastgroup for m in _PERIOD.finditer(part)}
                or years - set(_YEAR.findall(part)) or not figures(_TIMESTAMP.sub("", part)) - years):
            return 0
        hits = (discovery_terms(part) & wanted) | _matches(wanted, part)
        if names - hits - discovery_terms(title) or wanted - names and not hits - names:
            return 0
        if names - hits and _other_named_subject(_STATISTIC.sub(" ", part), wanted):
            return 0
        return 1 + len(hits)
    return match


def _parts(statement):
    for sentence in _MEASUREMENT_LINE.finditer(statement):
        for clause in _CLAUSE.split(sentence[0]):
            if len(_STATISTIC.findall(clause)) > 1:
                yield from re.split(r",\s+|\s+and\s+", clause, flags=re.I)
            else:
                yield clause


def current_restatement(text, query, excerpt, limit):
    """A keyword-rich heading can leave a newer reading of the same fact outside the window."""
    if len(text) <= limit or not (stale := _status_date(excerpt)):
        return None
    prose = _prose(query)
    today = datetime.now(timezone.utc).date()
    if (stale >= today or today.isoformat() not in text or not (_NOW.search(prose) or _LATEST.search(prose))
            or _COMPARE.search(prose) or _HISTORICAL.search(prose) or _FIGURE.search(prose)):
        return None
    topic = _HOURS.sub(" ", _NOW.sub(" ", _LATEST.sub(" ", prose)))
    for field, _ in _question_checks(prose)[0]:
        topic = _FACETS[field][0].sub(" ", topic)
    wanted = subject_words(topic)
    if not wanted:
        return None

    def frame(line):
        # Keep subject, tier, qualifiers and units. Don't guess which of several
        # numbers is the observation, or let publication dates supply freshness.
        report = _OBSERVATION.sub("#", line.strip())
        shape, count = _FIGURE.subn(lambda m: "#" + (m[2] or ""), report)
        if count == 1 and not re.search(r"\w#|#\w", shape) and wanted <= _matches(wanted, report):
            return shape

    prior = {frame(m[0]) for m in _SENTENCE.finditer(excerpt) if _status_date(m[0]) == stale} - {None}
    if len(prior) != 1:
        return None
    line = None
    for m in _SENTENCE.finditer(text):
        if today.isoformat() in m[0] and _status_date(m[0]) == today and frame(m[0]) in prior:
            if line or len(m[0]) > limit:
                return None
            line = m
    if line:
        start = max(0, min(line.start() - (limit - len(line[0])) // 2, len(text) - limit))
        return text[start:start + limit].strip()


def qualified_passage(text, query, limit=900):
    """Select a literal window, not a verdict, if clipping can hide the requested statistic."""
    if len(text) <= limit or not (match := _measurement_matcher(query)):
        return None
    best = None
    for sentence in _MEASUREMENT_LINE.finditer(text):
        if len(sentence[0]) > limit or not _STATISTIC.search(sentence[0]):
            continue
        score = max((match(part) for part in _parts(sentence[0])), default=0)
        if score and (not best or score > best[0]):
            best = score, sentence
    if best:
        score, sentence = best
        start = max(0, min(sentence.start() - (limit - len(sentence[0])) // 2, len(text) - limit))
        return text[start:start + limit].strip(), score


def _measurement_supported(question, text, quote, context, title):
    if not _FIGURE.search(text) and not _FIGURE.search(quote):
        # A definition or an entity name need not state a number.
        return ({m.lastgroup for m in _STATISTIC.finditer(text)}
                <= {m.lastgroup for m in _STATISTIC.finditer(quote)})
    match = _measurement_matcher(question)
    if not match and _STATISTIC.search(text):
        # Check added statistics without interpreting a repeated quoted product
        # name or an identifier as a statistic in a non-measurement request.
        added = text
        for label, _ in _question_checks(question)[1]:
            if _STATISTIC.search(label):
                added = re.sub(r"(?<!\w)" + re.escape(label) + r"(?!\w)", " ", added, flags=re.I)
        match = _measurement_matcher(added)
    values = figures(text)
    units = _units(text)
    if not match:
        # Plain quantities also need their units. A cropped quote can turn
        # '11 million' into '11' or '11 m'. Recheck the full source sentence.
        observed = _units(context)
        bare = values - {v for v, _, _ in units}
        return units <= _units(quote) and units <= observed and not any(v in bare for v, _, _ in observed)
    stats = {m.lastgroup for m in _STATISTIC.finditer(text)}
    periods = {m.lastgroup for m in _PERIOD.finditer(text)}
    dimensions = {(scale, unit) for _, scale, unit in units}
    prose = _prose(question)
    requested = {_unit_name(m["unit"]) for m in _REQUESTED_UNIT.finditer(prose)}
    projected = bool(_PROJECTED.search(prose))
    exact = set(_EXACT.findall(text))
    stated_years = set(_YEAR.findall(prose)) | values
    if requested - {unit for _, _, unit in units} or projected != bool(_PROJECTED.search(text)):
        return False

    def supports(part, subject):
        if (not match(part, subject) or not values <= figures(part)
                or set(_YEAR.findall(_TIMESTAMP.sub(" ", part))) - stated_years):
            return False
        # Two values of the same dimension can describe different conditions.
        # Do not silently select one. Equivalent units in parentheses are common.
        observed = _units(part)
        return (not any(v not in values and (s, u) in dimensions for v, s, u in observed)
                and not stats - {m.lastgroup for m in _STATISTIC.finditer(part)}
                and not periods - {m.lastgroup for m in _PERIOD.finditer(part)}
                and units == {unit for unit in observed if unit[0] in values}
                and projected == bool(_PROJECTED.search(part))
                and bool(_NEGATION.search(part)) == bool(_NEGATION.search(text))
                and (not _CONDITIONAL.search(part) or _CONDITIONAL.search(text))
                and not exact - set(_EXACT.findall(part))
                and (not _APPROXIMATE.search(part) or _APPROXIMATE.search(text))
                and (not _RANGE.search(_TIMESTAMP.sub("", part)) or _RANGE.search(text)))

    # A cropped quote can rely on its own clause for the subject. Keep the
    # statistic, value and unit in the quote and all conditions in the check.
    for part in _parts(context):
        if values and supports(part, title):
            full = " ".join(part.split())
            if any(" ".join(span.split()) in full and supports(span, title + " " + part) for span in _parts(quote)):
                return True
    return False


def claim_context_supported(text, quote, passage, *, question="", title=""):
    context = nearby_context(passage, quote)
    if _HOURS.search(_prose(question)):
        cited = _weekdays(quote)
        if _weekdays(text) - cited or _clock_roles(text) - _clock_roles(quote) or (len(cited) > 1 and
                _schedule_slots(text, _weekdays(_prose(question))) - _schedule_slots(quote)):
            return False
    if _POS_ORDER.search(text) and (not _POS_ORDER.search(quote) or _NEG_ORDER.search(context)):
        return False
    start = passage.index(quote)
    sentences = " ".join(m[0] for m in _SENTENCE.finditer(passage)
                         if m.end() > start and m.start() < start + len(quote))
    if not _measurement_supported(question, text, quote, sentences, title):
        return False
    for pattern in (_STATUS_VALUE, _ELIGIBILITY_VALUE):
        claim_states = {bool(m["negative"]) for m in pattern.finditer(text)}
        if not claim_states:
            continue
        # Requiring agreement in the complete sentence catches quotes cropped
        # immediately after "not yet" or before a condition.
        quoted_states = {bool(m["negative"]) for m in pattern.finditer(quote)}
        context_states = {bool(m["negative"]) for m in pattern.finditer(sentences)}
        if (claim_states != quoted_states or claim_states != context_states
                or _CONDITIONAL.search(sentences) and not _CONDITIONAL.search(text)
                or _UNCONFIRMED.search(sentences) and not _UNCONFIRMED.search(text)):
            return False
    def amounts(statement):
        return {s.group().rstrip(".,").casefold() for s in _AMOUNT.finditer(statement)}
    return amounts(text).issubset(amounts(quote))


def _anchor(source, quote):
    start = source["excerpt"].index(quote)
    return {"source": source["id"], "start": start, "end": start + len(quote), "quote": quote}


# Narrow extractive answer: one quoted product, one simple question and one
# explicitly dated statement declaring its own value. Preserve all qualifiers.
_NAMED_PRICE = re.compile(r'(?:what is (?:the )?price of|מה המחיר של) ["“]([^"”\n]{2,60})["”](?: (?:today|היום))?\s*[?？]?', re.I)
_PRICE_RELATION = re.compile(r"(?: costs? | is priced at | price (?:is |of )?| עולה | במחיר )", re.I)


def _dated_price(question, sources, day):
    requested = _NAMED_PRICE.fullmatch(question.strip())
    if not requested:
        return []
    entity = requested[1]
    candidates = []
    values = set()
    for source in sources:
        for match in _SENTENCE.finditer(source["excerpt"]):
            statement = match[0].strip()
            stamp = _OBSERVATION.match(statement)
            if not stamp or not _includes(statement, entity) or _status_date(statement) != day:
                continue
            amounts = list(_AMOUNT.finditer(statement))
            if len(amounts) != 1:
                return []
            # Only select a direct price of this subject. Other phrasing remains an excerpt.
            subject = statement.casefold().index(entity.casefold())
            before = statement[stamp.end():subject].strip(" ,:–-")
            relation = statement[subject + len(entity):amounts[0].start()]
            after = statement[amounts[0].end():].strip(" .")
            if before or after or not _PRICE_RELATION.fullmatch(relation):
                continue
            values.add(amounts[0][0].rstrip(".,").casefold())
            candidates.append({**_anchor(source, statement), "kind": "explicit", "mentions": ["price", entity]})
    return candidates[:1] if len(values) == 1 else []


def _interpretation(question, row, source, checks, conflicts, volatile, today):
    quote, claim = row.get("quote"), row.get("text")
    passage = source["excerpt"]
    if (not quote or not claim or quote not in passage
            or not claim_context_supported(claim, quote, passage, question=question, title=source.get("title", ""))
            or figures(claim) - figures(quote) - edition_years(question, source.get("title", ""))):
        return None
    start = passage.index(quote)
    sentences = [m[0] for m in _SENTENCE.finditer(passage) if m.end() > start and m.start() < start + len(quote)]
    context = " ".join(sentences)
    mentions = []
    for check in checks:
        if "field" in check:
            field = check["field"]
            # A quote can contain several requested facts while the answer only states one.
            if not matches_check(check, claim) or field in {"price", "release"} and not _mentioned(field, claim):
                continue
            if not _mentioned(field, context):
                return None
            mentions.append(field)
        else:
            value = check["literal"]
            if _includes(context, value):
                if not _COMPARE.search(question) or _includes(claim, value):
                    mentions.append(value)
            elif check["required"] and (not _COMPARE.search(question) or _includes(claim, value)):
                return None
    if any(source["id"] in c["sources"] and (c["field"] in mentions
           or c["field"] == "time" and _CLOCK.search(claim)
           or c["field"] == "measurement" and _units(claim)
           or c["field"] in {"deadline", "effective"} and _TIMESTAMP.search(_OBSERVATION.sub("", claim))
           or c["field"] == "percentage" and _RATE.search(claim)) for c in conflicts):
        return None
    if live_topic(question):
        if not live_passage(question, dict(source, excerpt=context), today):
            return None
    elif volatile and (_NOW.search(question) or _LATEST.search(question) or _HOURS.search(question) or _TRANSIENT.search(claim)
                       or set(mentions) & {"price", "stock", "ordering"}):
        anchored_day = _status_date(context)
        target = _reference_day(question, today)
        historical_part = (anchored_day is not None and _status_date(claim) == anchored_day
                           and anchored_day.isoformat() in question and not _NOW.search(claim))
        if anchored_day != target and not historical_part:
            return None
        # An observation can date one offer and mention another in the next
        # clause. Keep the full context check and also bind the value locally.
        clauses = [part for sentence in sentences for part in _CLAUSE.split(sentence)]
        measures = set(mentions) & {"price"}
        if _HOURS.search(question) and _CLOCK.search(claim):
            measures.add("hours")
        relevant = _excerpt_matches(question, checks, proposed=claim) if measures else None
        if (len(clauses) > 1 or measures) and not any(
            _status_date(line) == anchored_day and figures(claim) <= figures(line)
            and claim_context_supported(claim, line, line, question=question, title=source.get("title", ""))
            and all(matches_check(check, line) for check in checks
                    if check.get("field", check.get("literal")) in mentions)
            and (not relevant or (details := relevant(line, source)) and measures <= details[0])
            for line in clauses
        ):
            return None
    return {**_anchor(source, quote), "kind": "interpretation", "text": claim, "mentions": mentions}


def _publisher(url):
    parts = urlsplit(url)
    if parts.hostname == "web.archive.org":
        # A dated snapshot republishes its origin; a calendar or archive search has no publisher identity.
        snapshot = re.fullmatch(r"/web/\d{14}(?:id_)?/(https?://[^/]+(?:/.*)?)", parts.path)
        if not snapshot:
            return None
        try:
            parts = urlsplit(snapshot[1])
        except ValueError:
            return None
        if not parts.hostname or parts.hostname == "web.archive.org" or parts.username or parts.password:
            return None
    labels = (parts.hostname or "").rstrip(".").lower().split(".")
    # Country-code domains often group publishers under a category like co.uk.
    category = len(labels) >= 3 and labels[-2] in {"ac", "co", "com", "edu", "gov", "net", "org"}
    count = 3 if len(labels[-1]) == 2 and category else 2
    return ".".join(labels[-count:])


def _independent(origin, peer, primary_quote):
    if not peer:
        return False
    publisher, other_publisher = _publisher(origin["url"]), _publisher(peer["url"])
    if not publisher or not other_publisher or publisher == other_publisher:
        return False
    original = " ".join(origin["excerpt"].casefold().split())
    other = " ".join(peer["excerpt"].casefold().split())
    quote = " ".join(primary_quote.casefold().split())
    return not (original in other or other in original or len(quote.split()) >= 6 and quote in other
                or origin.get("sha256") and origin["sha256"] == peer.get("sha256"))


_NEGATION = re.compile(r"\b(?:not|no|never|without|false|לא|אין|אינו|אינה|ללא)\b|n[’']t\b", re.I)


def edition_years(question, title):
    """Numbers requested as answers must occur in the quote; only allow an event's given edition."""
    if re.search(r"\b(?:when|what (?:date|year)|which (?:date|year)|מתי|באיזו שנה|באיזה תאריך)\b", question, re.I):
        return set()
    years = set(re.findall(r"\b(?:1\d{3}|20\d{2})\b", question)) & set(re.findall(r"\b(?:1\d{3}|20\d{2})\b", title))
    overlap = terms(question) & terms(title) - years - {"web", "year", "date", "was", "were", "this"}
    return years if len(overlap) >= 2 else set()


def peer_anchor(origin, peer, claim, primary_quote, peer_quote, *, question=""):
    """Bind a verifier-selected passage to a separate publication and stored excerpt."""
    if not _independent(origin, peer, primary_quote) or not isinstance(peer_quote, str) or not 8 <= len(peer_quote) <= 450:
        return None
    passage = peer["excerpt"]
    matches = list(re.finditer(r"\s+".join(map(re.escape, peer_quote.split())), passage)) if peer_quote.strip() else []
    if len(matches) != 1:
        return None
    match = matches[0]
    quote = match[0]
    sentence_context = " ".join(item[0] for item in _SENTENCE.finditer(passage)
                                if item.end() > match.start() and item.start() < match.end())
    normalized = " ".join(quote.casefold().split())
    # For an English answer naming previously unknown parties, a passage about only one of
    # them cannot establish their relationship. A surrounding headline can identify the subject
    # but a coincidental lead/score does not establish the other participant.
    new_names = set(re.findall(r"\b[A-Z][a-z]{2,}\b", claim)) - {
        "The", "This", "That", "They", "According", "During", "After", "Before", "January", "February", "March",
        "April", "May", "June", "July", "August", "September", "October", "November", "December",
    }
    if any(name.casefold() not in question.casefold() and _includes(primary_quote, name)
           and not _includes(quote, name) for name in new_names):
        return None
    outcome = re.match(r"(?:The )?([A-Z][a-z]+) (?:won|defeated|beat|secured)\b", claim)
    if outcome and re.search(r"\b(?:won|winner|beat|defeated)\b", question, re.I):
        # Being mentioned at a final, leading it or winning an earlier round doesn't
        # establish the winner. Check the identified party actually owns a victory predicate.
        winner = re.escape(outcome[1])
        active = rf"\b{winner}(?:['’]s)? (?:team |finally |ultimately |also |then |went on to |had |has )*(?:won|wins?|victory|beat|defeated|secured|triumphed)\b"
        passive = rf"\b(?:defeated|beaten|won) by (?:the )?{winner}\b|\blost to {winner}\b"
        if not re.search(active + "|" + passive, quote, re.I):
            return None
    scope_years = edition_years(question, peer.get("title", ""))
    if (len(quote) > 450 or len(normalized.split()) >= 6 and normalized in " ".join(origin["excerpt"].casefold().split())
            or bool(_NEGATION.search(claim)) != bool(_NEGATION.search(sentence_context))
            or figures(claim) - figures(quote) - scope_years
            or not claim_context_supported(claim, quote, passage, question=question, title=peer.get("title", ""))):
        return None
    return _anchor(peer, quote)


def peer_candidates(question, claim, sources):
    """Shortlist exact peer sentences, never primary excerpts, for an entailment decision."""
    origin = next(row for row in sources if row["id"] == claim["source"])
    query_terms = terms(question)
    claim_terms = terms(claim["text"])
    choices = []
    for peer in sources:
        if not _independent(origin, peer, claim["quote"]):
            continue
        ranked = []
        excerpt = peer["excerpt"]
        sentences = list(_SENTENCE.finditer(excerpt))
        for i, sentence in enumerate(sentences):
            best_score = -1
            for following in sentences[i:i + 6]:
                quote = excerpt[sentence.start():following.end()].strip()
                if len(quote) > 450:
                    break
                tokens = terms(quote)
                score = len(tokens & (claim_terms - query_terms)) * 4 + len(tokens & claim_terms) + len(tokens & query_terms)
                if score <= best_score:
                    continue
                anchor = peer_anchor(origin, peer, claim["text"], claim["quote"], quote, question=question)
                if anchor:
                    best_score = score
                    ranked.append((score, anchor))
        # Retain alternative readings from multiple publishers rather than spending the entire
        # prompt on near-identical windows from one long article.
        ranked.sort(key=lambda pair: (-pair[0], len(pair[1]["quote"])))
        retained = []
        for pair in ranked:
            anchor = pair[1]
            if any(min(anchor["end"], other["end"]) - max(anchor["start"], other["start"])
                   >= min(len(anchor["quote"]), len(other["quote"])) / 2 for _, other in retained):
                continue
            retained.append(pair)
            if len(retained) == 2:
                break
        choices.extend(retained)
    return [anchor for _, anchor in sorted(choices, key=lambda pair: -pair[0])[:8]]


def _price_peer(question, finding, origin, sources, day):
    # The extractive price path has no model. Match the named product, price,
    # currency and observation day in the same unqualified pricing statement.
    request = _NAMED_PRICE.fullmatch(question.strip())
    amounts = _AMOUNT.findall(finding["quote"])
    if not request or len(amounts) != 1:
        return None
    subject = re.escape(request[1])
    value = re.escape(amounts[0].rstrip(".,"))
    direct = re.compile(r"(?<!\w)" + subject + _PRICE_RELATION.pattern + value + r"(?![\d.,]\d|\w)", re.I)
    for peer in sources:
        for match in _SENTENCE.finditer(peer["excerpt"]):
            quote = match[0].strip()
            if (_status_date(quote) == day and len(_AMOUNT.findall(quote)) == 1 and direct.search(quote)
                    and not _CONDITIONAL.search(quote) and not _UNCONFIRMED.search(quote)):
                anchor = peer_anchor(origin, peer, finding["quote"], finding["quote"], quote)
                if anchor:
                    return anchor
    return None


_BUSINESS_TIME = re.compile(r"\b(?:opens?|opening|closes?|closing|hours|נפתח\w*|נסגר\w*|פתוח\w*|ו?שעות)\b", re.I)
_EXTRA_CURRENCY = re.compile(r"""\b(?:CAD|AUD|CHF|JPY)\s*\d|\d\s*(?:CAD|AUD|CHF|JPY|ש[״"]ח)\b""", re.I)
_EXCERPT = re.compile(r"(?:\[(?:Columns|First record): [^\n]{1,200}\]\n)?" + _SENTENCE.pattern)
_WEEKDAYS = dict(zip("שני שלישי רביעי חמישי שישי שבת ראשון".split(), (d.casefold() for d in day_name)))
_ENTRY = {"ticket", "admission", "entry", "entrance", "כניסה", "כרטיס"}


def _price_section(source, start, line):
    """One adjacent, literal heading and a labelled amount. Never borrow from another row."""
    passage = source["excerpt"]
    if not start or passage[start - 1] != "\n" or "\n" in line:
        return None
    begin = passage.rfind("\n", 0, start - 1) + 1
    heading = passage[begin:start - 1].strip()
    if (not re.fullmatch(r"[^\W\d_][ \t\w-]{0,70}:?", heading)
            or not _FACETS["price"][0].search(heading) or _FIGURE.search(heading)):
        return None
    label = re.match(r"([\w \t-]{2,48}?)\s*[:：–—]\s*", line)
    if not label or not (_AMOUNT.match(line, label.end()) or _EXTRA_CURRENCY.match(line, label.end())):
        return None
    # Include inline exceptions and future tiers, not just the first amount.
    end = passage.find("\n", start)
    if end < 0 and (source.get("truncated") or source.get("complete_excerpt") is False):
        return None
    span = passage[begin:end if end >= 0 else None].strip()
    if len(span) <= 420 and span.count("(") == span.count(")"):
        return span


def _weekdays(text):
    result = discovery_terms(text) & set(_WEEKDAYS.values())
    for name in re.finditer(r"\bו?ב?(?:יום|ימי) ([א-ת]+)\b", text):
        if name[1] in _WEEKDAYS:
            result.add(_WEEKDAYS[name[1]])
            joined = re.match(r"\s+ו([א-ת]+)\b", text[name.end():])
            if joined and joined[1] in _WEEKDAYS:
                result.add(_WEEKDAYS[joined[1]])
    if re.search(r"\bו?ב?שבת\b", text):
        result.add(_WEEKDAYS["שבת"])
    return result


def _schedule_slots(text, implied=()):
    """Bind clocks in a multi-day quote, including ranges and trailing day labels."""
    text = _TIMESTAMP.sub(" ", text)
    clocks = _CLOCK.findall(text)
    labels = [_weekdays(part) for part in _CLOCK.split(text)]
    if not labels[0] and labels[-1]:
        labels.reverse()
        clocks.reverse()
    active = implied if len(implied) == 1 else ()
    slots = set()
    for days, clock in zip(labels, clocks):
        active = days or active
        slots.update((day, time) for day in active for time in figures(clock))
    return slots


def _excerpt_matches(question, checks, *, proposed=None, explicit=()):
    """Screen clause scope. A keyword or a title cannot verify an answer."""
    prose = _prose(question)
    measurement = _measurement_matcher(prose)
    fields = {c["field"] for c in checks if c["required"] and "field" in c}
    required = [c["literal"] for c in checks if c["required"] and "literal" in c]
    hours = _HOURS.search(prose)
    days = _weekdays(prose) if hours else set()
    identifiers = technical_identifiers(prose)
    compare = bool(_COMPARE.search(prose))
    price = _FACETS["price"][0].search(prose) if fields == {"price"} else None
    qualifiers = re.findall(r"\w+", prose[:price.start()])[-2:] if price else []
    for key in fields:
        prose = _FACETS[key][0].sub(" ", prose)
    wanted = discovery_terms(" ".join(subject_words(prose)))
    names = (wanted & discovery_terms(" ".join(re.findall(r"\b[A-Z][\w-]*", prose)))) - days
    modifiers = wanted - names - discovery_terms(" ".join(required)) - {"publish"}
    if proposed:
        # A checked paraphrase can use different vocabulary. Screen topical
        # qualifiers which it repeats from the question.
        modifiers &= discovery_terms(proposed)
    targets = {word for word in modifiers if re.fullmatch(r"ל[א-ת]{3,}", word)}
    # When a price phrase names a tier and an item, the item alone cannot
    # establish the requested tier. The source may use a synonym for the item.
    if len(qualifiers) == 2 and discovery_terms(" ".join(qualifiers)) <= modifiers:
        targets.update(discovery_terms(qualifiers[0]))

    def match(clause, source, *, section=False):
        if identifiers - technical_identifiers(clause):
            return None
        if required and not (any if compare else all)(_includes(clause, value) for value in required):
            return None
        if measurement and not any(measurement(part, source.get("title", "")) for part in _parts(clause)):
            return None
        hits = (discovery_terms(clause) & wanted) | _matches(wanted, clause)
        if section:
            heading, _, row = clause.partition("\n")
            tier = re.split(r"[:：–—]", row, maxsplit=1)[0]
            labels = discovery_terms(tier)
            if not labels or labels - wanted - _matches(labels, " ".join(wanted)):
                return None
            if discovery_terms(heading) & _ENTRY:
                hits |= wanted & _ENTRY
        title = discovery_terms(source.get("title", "")) & wanted
        if names and not compare and names - hits - title:
            return None
        if names - hits and not compare and _other_named_subject(clause, wanted):
            return None
        covered = {key for key in fields if _mentioned(key, clause)}
        # Additional monetary units are useful for literal quotations only.
        if "price" in fields and _EXTRA_CURRENCY.search(clause):
            covered.add("price")
        if (hours and _CLOCK.search(_TIMESTAMP.sub("", clause)) and _BUSINESS_TIME.search(clause)
                and (not days or days & _weekdays(clause))):
            covered.add("hours")
            # On a supplied page the weekday can be the only shared concept
            # across languages. Keep the original clause, including exceptions.
            # A day match alone cannot authorize an interpretation or currency.
            if not proposed and source["url"] in explicit:
                hits |= days & _weekdays(clause)
        if fields or hours:
            if not covered or not (hits or required or names and names <= title):
                return None
            # A named site can report many unrelated sums. In a price lookup,
            # preserve the requested product or tier in the value's own clause.
            if (fields == {"price"} and "price" in covered
                    and (targets - hits or len(hits & modifiers) < min(1 if proposed else 2, len(modifiers)))):
                return None
        elif not required and not measurement:
            # A short, directly supplied page may use another language. It can
            # still be shown as a literal quote, never as a verified translation.
            translated = bool(re.search("[א-ת]", question)) != bool(re.search("[א-ת]", clause))
            supplied = (source["url"] in explicit and len(source["excerpt"]) <= 420
                        and (not wanted or translated and source.get("complete_excerpt")))
            if not supplied and (not hits or len(hits | title) < min(2, len(wanted))):
                return None
        return covered, len(hits)
    return match


_OPERATING_STATE = re.compile(
    r"\b(?:(?P<closed>closed|סגור\w*)|(?P<continuous>24(?:/7|\s*(?:hours?|שעות)))|"
    r"(?P<opens>opens?|פתוח\w*|נפתח\w*)|(?P<closes>closes?|ו?נסגר\w*))\b", re.I)
_CLOCK_RANGE = re.compile(r"\s*(?:[–—-]|to|until|עד)\s*", re.I)


def _clock_roles(text):
    """Keep an opening, closing or closed interval bound to its own clock."""
    parts = _TIMESTAMP.sub(" ", text)
    matches = list(_CLOCK.finditer(parts))
    roles = set()
    previous, state = 0, None
    for i, match in enumerate(matches):
        prefix = parts[previous:match.start()]
        previous = match.end()
        # A coordinated list of days may share one governing verb.
        if not _weekdays(prefix) or re.search(r"[.;!?]", prefix):
            state = None
        for marker in _OPERATING_STATE.finditer(prefix):
            state = marker.lastgroup
        if (i and _CLOCK_RANGE.fullmatch(prefix)) or re.search(r"\b(?:until|עד)\s*$", prefix, re.I):
            state = "closes"
        elif not state and i + 1 < len(matches) and _CLOCK_RANGE.fullmatch(parts[previous:matches[i + 1].start()]):
            state = "opens"
        if state:
            roles.update((state, bool(_NEGATION.search(prefix)), stamp) for stamp in figures(match[0]))
    return roles


def _states_hours(row, days):
    text, quote = row["text"], row["quote"]
    answer = _AMOUNT.sub(" ", _TIMESTAMP.sub(" ", text))
    if _CLOCK.search(answer):  # _interpretation checks the dated clause on current lookups.
        return True
    # Compact times and closure notices need an actual operating statement.
    # A bare price, timestamp or mention of hours is not a schedule.
    states = {match.lastgroup for match in _OPERATING_STATE.finditer(answer)}
    return (bool(states) and (not days or bool(days & _weekdays(quote)))
            and states <= {match.lastgroup for match in _OPERATING_STATE.finditer(quote)}
            and bool(_NEGATION.search(quote)) == bool(_NEGATION.search(text))
            and ("closed" in states or bool(_FIGURE.search(answer))))


def _unreported_hours(schedules, time, by_id):
    reported = {role for row in schedules for role in _clock_roles(row["text"])}
    if not time["period"]:
        requested = "closes" if re.search(r"(?:close|נסגר\w*)$", time[0], re.I) else "opens"
        return bool(reported) and not any(role == requested for role, _, _ in reported)
    for row in schedules:
        # Include the rest of the cited sentence. A cropped opening time
        # cannot stand for both endpoints of an observed operating period.
        passage = by_id[row["source"]]["excerpt"]
        start = row["start"]
        for sentence in _SENTENCE.finditer(passage):
            if sentence.start() >= row["end"] or sentence.end() <= start or len(_weekdays(sentence[0])) > 1:
                continue
            endpoints = {item for item in _clock_roles(sentence[0]) if item[0] in {"opens", "closes"}}
            if len({item[0] for item in endpoints}) == 2 and endpoints - reported:
                return True
    return False


def _detail_gaps(question, *, findings=(), hours=False, measurement=False, by_id=None):
    """Measure coverage of the answer, including details outside the field ledger."""
    required = _PREFERENCE.sub(" ", _SCOPE.sub(" ", _prose(question)))
    time = _HOURS.search(required)
    if time and not hours:
        days = _weekdays(required)
        schedules = [row for row in findings if _states_hours(row, days)]
        # A single day may be implicit in the question. Several need an
        # explicit mapping to their own evidence, not just one valid clock.
        covered = {day for row in schedules for day in _weekdays(row["text"]) & _weekdays(row["quote"])}
        if not schedules or len(days) > 1 and days - covered or _unreported_hours(schedules, time, by_id):
            yield _gap("opening_hours_missing", literal=time[0], weekdays=sorted(days - covered))
    stat = _STATISTIC.search(required)
    if not stat or measurement:
        return
    # A request for a name or a definition can be answered without a number.
    # Require a quantity only for an explicit unit, period or directly requested statistic.
    numeric = (_REQUESTED_UNIT.search(required) or _PERIOD.search(required)
               or (stat.lastgroup in {"average", "median"} and not subject_words(required[:stat.start()])
                   and subject_words(required[stat.end():])))
    if not findings or numeric and not any(_FIGURE.search(row["text"]) for row in findings):
        yield _gap("measurement_missing", literal=stat[0])


def _partial_quotes(question, sources, checks, duplicates, volatile, day, gaps):
    """Preserve whole qualifying sentences and exact offsets, with no arbitrary filler."""
    explicit = {url.rstrip(".,;:!?)]>") for url in re.findall(r"https?://\S+", question)}
    match = _excerpt_matches(question, checks, explicit=explicit)
    seen = {row["source"] for row in duplicates}
    scoped = {}
    selections = []
    current = False
    price = any(c.get("field") == "price" and c["required"] for c in checks)
    stat = _STATISTIC.search(_SCOPE.sub(" ", _prose(question)))
    pattern = _MEASUREMENT_LINE if stat else _EXCERPT
    for source in sources:
        if source["id"] in seen:
            continue
        candidates = []
        for sentence in pattern.finditer(source["excerpt"]):
            quote = sentence[0].strip()
            if not quote or len(quote) > 420 or quote.endswith("?"):
                continue
            section = price and source["url"] in explicit and _price_section(source, sentence.start(), quote)
            quote = section or quote
            for clause in _CLAUSE.split(quote):
                result = match(clause, source, section=bool(section))
                if result is None:
                    continue
                fields, overlap = result
                observed = _status_date(clause)
                if volatile and observed != _status_date(quote):
                    continue
                for field in fields:
                    scoped.setdefault(field, set()).add(source["id"])
                current |= observed == day
                rank = (observed == day, len(fields), overlap, -len(quote))
                row = {**_anchor(source, quote), "kind": "excerpt"}
                if volatile and observed != day:
                    if observed:
                        row["observation_scope"] = "historical" if observed < day else "future"
                    else:
                        year = re.search(r"\bin ((?:19|20)\d\d)\b", clause, re.I)
                        if year and int(year[1]) != day.year:
                            row["observation_scope"] = "historical" if int(year[1]) < day.year else "future"
                        else:
                            row["observation_scope"] = "historical" if not year and _HISTORICAL.search(clause) else "undated"
                candidates.append((rank, row, fields))
        # Keep complementary details within the same per-source character cap.
        covered = set()
        remaining = 420
        for rank, row, fields in sorted(candidates, key=lambda entry: entry[0], reverse=True):
            if remaining < len(row["quote"]) or remaining < 420 and not fields - covered:
                continue
            selections.append((rank, row))
            remaining -= len(row["quote"])
            covered.update(fields)
    # An unrelated number or a date belonging to another fact must neither
    # silence the gap nor make a planned refinement appear unnecessary.
    for check in checks:
        if check.get("field") and check["required"]:
            field = check["field"]
            check["mentions"] = sorted(scoped.get(field, ()))
            if not check["mentions"] and not any(g.get("field") == field for g in gaps):
                gaps.append(_gap("unconfirmed", field=field))
    gaps.extend(_detail_gaps(question, hours="hours" in scoped, measurement=bool(selections)))
    if volatile and not current and not any(g["reason"] == "current_observation_missing" for g in gaps):
        gaps.append(_gap("current_observation_missing", date=day.isoformat()))
    return [row for _, row in sorted(selections, key=lambda entry: entry[0], reverse=True)]


def assess(question, sources, claims, *, as_of=None, score_summary=None, require_corroboration=False):
    """Build a bounded ledger. Offsets index the stored scrubbed excerpt, not raw bytes."""
    today = as_of if as_of is not None else datetime.now(timezone.utc).date()
    checks, gaps, volatile, observed = _review(question, sources, today)
    conflicts = source_conflicts(sources, question)
    by_id = {row["id"]: row for row in sources}
    findings = []
    for row in claims:
        src = by_id.get(row.get("source"))
        if src:
            finding = _interpretation(question, row, src, checks, conflicts, volatile, today)
            if finding:
                if row.get("corroboration"):
                    peer = row["corroboration"]
                    anchor = peer_anchor(src, by_id.get(peer["source"]), finding["text"], finding["quote"], peer["quote"], question=question)
                    # The secondary observation must answer the same question under the same
                    # scope and date as the primary. A matching value alone can be stale.
                    if anchor and _interpretation(question, dict(row, quote=anchor["quote"]), by_id[peer["source"]],
                                                  checks, conflicts, volatile, today):
                        finding["corroboration"] = anchor
                findings.append(finding)
    if claims and (len(findings) < len(claims) or any(row.get("partial") for row in claims)):
        gaps.append(_gap("incomplete_support"))
    if findings:
        gaps.extend(_detail_gaps(question, findings=findings, by_id=by_id))
        mentioned = {label for finding in findings for label in finding["mentions"]}
        for check in checks:
            label = check.get("field", check.get("literal"))
            if check["required"] and check["mentions"] and label not in mentioned:
                gaps.append(_gap("unconfirmed", **{k: v for k, v in check.items() if k in {"field", "literal"}}))
    if not findings and live_topic(question) and not conflicts:
        for source in sources:
            quote = live_passage(question, source, today)
            if quote:
                findings.append({**_anchor(source, quote), "kind": "explicit", "mentions": []})
        if findings:
            # A dated dispatch verifies the reported event. An open-ended roundup
            # may have other developments and a forecast may cover other measures.
            gaps.append(_gap("coverage_incomplete"))
    if not findings and not (gaps or conflicts):
        findings = _dated_price(question, sources, today) or field_findings(question, sources)
    chosen_club = sports.selection(question) if score_summary else None
    if (chosen_club and len(sources) == 1 and sources[0]["url"] == chosen_club.url
            and score_summary == sources[0]["excerpt"]):
        findings = [{**_anchor(sources[0], score_summary), "kind": "explicit", "mentions": []}]
        gaps = []
    # Detect identical passages across publishers even if page chrome / body hashes differ.
    duplicates, seen_terms, seen_hash = [], {}, {}
    for src in sources:
        canonical = " ".join(src["excerpt"].casefold().split())
        body_hash = src.get("sha256")
        original = seen_terms.get(canonical) or (seen_hash.get(body_hash) if body_hash else None)
        if original:
            duplicates.append({"source": src["id"], "same_as": original})
        else:
            seen_terms[canonical] = src["id"]
            if body_hash:
                seen_hash[body_hash] = src["id"]
    if require_corroboration:
        for finding in findings:
            if finding["kind"] == "explicit":
                peer = _price_peer(question, finding, by_id[finding["source"]], sources, _reference_day(question, today))
                if peer:
                    finding["corroboration"] = peer
        if findings and not all("corroboration" in finding for finding in findings):
            gaps.append(_gap("independent_source_missing"))
    complete = bool(findings and not gaps and not conflicts)
    if not findings:
        if not live_topic(question):
            findings = _partial_quotes(question, sources, checks, duplicates, volatile, _reference_day(question, today), gaps)
            observed = {sid: _status_date(" ".join(r["quote"] for r in findings if r["source"] == sid))
                        for sid in by_id}
        if not gaps and not conflicts:
            gaps.append(_gap("no_supported_answer"))
    if not complete and not conflicts:
        component = rate_component(question, sources, _reference_day(question, today))
        if component:
            findings.append(component)
    return {"as_of_utc": today.isoformat(), "status": "supported" if complete else "partial",
            "constraints": checks, "findings": findings, "gaps": gaps, "conflicts": conflicts,
            "duplicates": duplicates, "observation_dates": {k: v.isoformat() for k, v in observed.items() if v}}


def render_answer(question, sources, ledger, *, score_summary=None):
    he = bool(re.search(r"[א-ת]", question))

    def literal(value):
        return re.sub(r"([\\`*_{}\[\]()<>#!|~:])", r"\\\1", " ".join(value.split()))

    if not sources:
        from .event_evidence import artist

        if subject := artist(question):
            return (f"לא מצאתי מועד עתידי מאומת להופעה של {literal(subject)}. "
                    "ייתכן שיש הופעות שלא הופיעו במקורות הזמינים לי." if he else
                    f"I could not verify a future date for {literal(subject)}. Other calendars may list shows.")
        fields = [_FACETS[c["field"]][3 if he else 2] for c in ledger.get("constraints", ())
                  if c["required"] and "field" in c]
        if _HOURS.search(question):
            fields.append("שעות הפתיחה" if he else "opening hours")
        if fields:
            return (f"לא הצלחתי לאמת את הפרטים הבאים — {', '.join(fields)}. חסר מקור שמתייחס לתנאים שבשאלה." if he else
                    f"I could not verify {', '.join(fields)}. A source matching the requested conditions is needed.")
        return ("לא הצלחתי לאמת תשובה לשאלה במקורות הזמינים." if he else
                "I could not verify an answer to the question from the available sources.")
    if ledger["status"] == "supported":
        lines = []
        for row in ledger["findings"]:
            refs = f"[{row['source']}]"
            if peer := row.get("corroboration"):
                refs += f" [{peer['source']}]"
            lines.append(f"{literal(row.get('text', row['quote']))} {refs}")
    elif all(source.get("product_overview") for source in sources):
        lines = ["הכלים שמצאתי בתיעוד הרשמי שלהם" if he else "Tools found in their official documentation"]
        lines.extend(f"{literal(s['title'])} [{s['id']}]" for s in sources)
    else:
        lines = []
        only_excerpts = not any(f["kind"] in {"interpretation", "explicit"} for f in ledger["findings"])
        if only_excerpts:
            lines.append("לא הצלחתי לאמת תשובה מלאה מתוך המקורות." if he else
                         "I could not verify a complete answer from these sources.")
            if any(f["kind"] == "excerpt" for f in ledger["findings"]):
                lines.append("קטעים מהמקורות" if he else "Source excerpts")
        scope_labels = {
            "undated": "ללא תאריך תוקף מאומת" if he else "Undated observation",
            "historical": "נתון היסטורי" if he else "Historical observation",
            "future": "נתון למועד עתידי" if he else "Future observation",
        }
        last_scope = None
        for row in ledger["findings"]:
            if row["kind"] == "calculated":
                label = "חישוב" if he else "Calculation"
                lines.append(f"{label} — {literal(row['text'])} [{row['source']}]")
            elif row["kind"] in {"interpretation", "explicit"}:
                lines.append(f"{literal(row.get('text', row['quote']))} [{row['source']}]")
            else:
                label = scope_labels.get(row.get("observation_scope"))
                if label and label != last_scope:
                    lines.append(label)
                last_scope = label
                lines.append(f"> {literal(row['quote'])} [{row['source']}]")
        if only_excerpts:
            cited = {row["source"] for row in ledger["findings"]}
            cited.update(sid for c in ledger["conflicts"] for sid in c["sources"])
            unused = [f"[{s['id']}]" for s in sources if s["id"] not in cited]
            if unused:
                lines.append(("מקורות שנבדקו ללא ממצא נוסף — " if he else
                              "Reviewed without additional findings — ") + " ".join(unused))
    missing = []
    for gap in ledger["gaps"]:
        if gap["reason"] in {"unlocated", "unconfirmed"}:
            missing.append(_FACETS[gap["field"]][3 if he else 2] if "field" in gap else gap["literal"])
        elif gap["reason"] == "opening_hours_missing":
            days = [f"יום {name}" if he else day.title() for name, day in _WEEKDAYS.items()
                    if day in gap.get("weekdays", ())]
            missing.append(("שעות הפתיחה" if he else "opening hours") + (" (" + ", ".join(days) + ")" if days else ""))
        elif gap["reason"] == "measurement_missing":
            label = literal(gap["literal"])
            lines.append(f"לא נמצא ערך שמוגדר במקור במפורש כ״{label}״ עבור הנושא המבוקש." if he else
                         f"No value explicitly identified as “{label}” was found for the requested subject.")
        elif gap["reason"] in {"coverage_incomplete", "incomplete_support"}:
            missing.append("כיסוי מלא של הבקשה" if he else "full coverage of the requested information")
        elif gap["reason"] == "no_announced_date":
            lines.append("ייתכן שיפורסמו מועדים בלוחות אחרים." if he else "Other calendars may list dates.")
        elif gap["reason"] == "independent_source_missing":
            missing.append("אימות הממצא בפרסום עצמאי נוסף" if he else "corroboration of the finding by an independent publisher")
        elif gap["reason"] == "conflict_outside_citation_limit":
            lines.append("מקור נוסף שנקרא חלק על הנתון." if he else "Another source read in this run disagreed.")
        elif gap["reason"] == "current_observation_missing":
            lines.append(("חסר מקור שמאשר שהמידע תקף ליום " if he else
                          "A dated source is needed to confirm what applies on ") + gap["date"] + ".")
    if missing:
        lines.append(("טרם אומתו — " if he else "Still unverified — ") + literal(", ".join(missing)) + ".")
    for conflict in ledger["conflicts"]:
        refs = " ".join(f"[{s}]" for s in conflict["sources"])
        lines.append(("המקורות מדווחים ערכים סותרים" if he else "Sources report conflicting values") + f" {refs}.")
    retrieval = max(s["retrieved_at"] for s in sources)[:10]
    lines.append(f"המקורות נבדקו לאחרונה ב־{retrieval} (UTC)." if he else f"Most recent source retrieval: {retrieval} (UTC).")
    lines.append("**מקורות**" if he else "**Sources**")
    links = []
    for source in sources:
        url = source["url"].replace("<", "%3C").replace(">", "%3E")
        links.append(f"- [{source['id']} · {literal(source['title'])}](<{url}>)")
    return "\n\n".join([*lines, "\n".join(links)])
