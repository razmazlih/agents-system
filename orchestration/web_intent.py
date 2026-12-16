"""Decide when to propose public-source research for a single chat message."""

import re
import unicodedata
from typing import Literal
from urllib.parse import parse_qsl, unquote, urlsplit

from integrations.net import NetworkDenied, public_resource_host


_OPT_OUT = re.compile(
    r"\b(?:offline|from memory only|without (?:(?:using|accessing) )?(?:the )?(?:web|internet|network|browsing|searching)|"
    r"(?:do not|don't|never|no) (?:(?:use|access) (?:the )?(?:web|internet|network)|go online|look online|look .*?up|browse|browsing|search|check online|web search|internet|network))\b|"
    r"(?:בלי|ללא) (?:גישה ל|שימוש ב|בדיקה ב)?(?:חיפוש|גלישה|ה?אינטרנט|ה?רשת|מקורות חיצוניים)|"
    r"(?:בלי|ללא|אין צורך|אין) (?:לבדוק|לחפש|לגלוש)\b|אל (?:תבדוק|תבדקי|תחפש|תגלוש|תשתמש|תשלח|תעשה חיפוש)(?:י)?\b|מהידע שלך בלבד"
)
_PRIVATE_CONTEXT = re.compile(
    r"@|```|(?:^|\s)(?:~/|/(?:users|home|private|etc|tmp)/)|"
    r"\b(?:localhost|127\.0\.0\.1|password|bearer|api[_ -]?key|access[_ -]?token|secret|"
    r"(?:sk-|ghp_|github_pat_)\w+|private|internal|confidential|this (?:chat|file|repo(?:sitory)?|project)|"
    r"(?:my|our) (?:app(?:lication)?|project|repo(?:sitory)?|files?|documents?|code|account|calendar|server|branch|messages?))\b|"
    r"(?:סיסמ[הא]|מפתח (?:גישה|api)|אסימון גישה|חסוי|פנימי|פרטי|(?:הקוד|הפרויקט|הקובץ|הקבצים|המסמך|המסמכים|השרת|החשבון|היומן) (?:שלי|שלנו|הזה))\b"
)
_PERSONAL_CONTEXT = re.compile(
    r"\b(?:my|our|i (?:am|live|work)|i'm|call me)\b|\b(?:שלי|שלנו|שמי|קוראים לי|אני גר(?:ה)?)\b|"
    r"\b(?:payroll|bank statement|[הב]?(?:יומן|תלוש|חיוב בכרטיס|מחלקת שכר|חשבון בנק))\b|"
    r"\b\d{7,}\b|\b0(?:5\d|[23489])[- ]?\d{7}\b|"
    r"\b(?:\+?1[- .]?)?\(?\d{3}\)?[- .]\d{3}[- .]\d{4}\b"
)
_EXPLICIT = re.compile(
    r"^(?:(?:can|could|would) you )?(?:please )?(?:look up|search for|research (?:whether|why|how|the)|find sources (?:on|for|about))\b|"
    r"^(?:according to|based on|using|consult|check) (?:the )?[^?!;]{2,65}?\b(?:website|official site|official page|official report)\b|"
    r"^(?:בבקשה )?(?:חקור|חקרי|תחקור|תחקרי|(?:מצא|מצאי|תמצא|תמצאי|ת?חפש(?:י)?) (?:לי )?(?:מקורות|מידע על))\s+|"
    r"^(?:בבקשה )?ת?חפש(?:י)? (?:לי )?על\s+|"
    r"\b(?:search|check|verify|look up|find) (?:.{0,64}? )?(?:online|on (?:the )?(?:web|internet)|"
    r"(?:the )?(?:web|internet)|official (?:sources?|docs|documentation))\b|\b(?:browse the web|cite (?:your |the )?sources)\b|"
    r"(?:חפש|חפשי|בדוק|בדקי|תבדוק|תבדקי|לחפש|לבדוק|תמצא|אמת) (?:.{0,64}? )?"
    r"(?:באינטרנט|ברשת|בגוגל|בוויקיפדיה|מול מקורות)\b|(?:צרף|הבא|תן) מקורות\b"
)
_PRODUCT_DISCOVERY = re.compile(
    r"^(?:(?:please |בבקשה )?(?:find|list|compare|show me|what are|which .*? are|"
    r"תמצא|מצא|מצאי|חפש|חפשי|הצג|תן|מהם|מהן|מי|אילו|איזה)\s+)"
    r"(?:.{0,48}?\s+)?(?:alternatives (?:to|for)|competitors (?:to|of|for)|"
    r"(?:ה)?(?:מתחרים|מתחרות|חלופות|אלטרנטיבות) (?:של |ל))"
)
_INFORMATION_REQUEST = re.compile(
    r"^(?:(?:please|בבקשה)\s+)?(?:what|which|who|when|where|how|is|are|has|have|does|did|will|can|could|would|"
    r"show|give|tell|find|compare|list|check|מה(?:ו|י|ם|ן)?|כמה|[בלמ]?איז[הו]|[בלמ]?אילו|מתי|איפה|מי|האם|"
    r"איך|תן|הצג|בדוק|תבדוק)\b"
)
_LOCAL_TASK = re.compile(
    r"^(?:please )?(?:calculate|solve|compute|simplify|factorize|compose|proofread|generate code|how (?:do|can) i (?:search|browse|cite)|(?:can|could|will) you (?:write|draft|translate|rewrite)|"
    r"what should i (?:write|cook|draw|learn|study|practice)|(?:write|draft|translate|rewrite)\b)|"
    r"^(?:בבקשה )?(?:חשב|חשבי|תחשב|פתור|פתרי|צייר|סכם את הטקסט|איך (?:אפשר )?(?:לחפש|לגלוש)|(?:כתוב|כתבי|תכתוב|נסח|תרגם|תרגמי)\b)"
)
_CREATIVE_OR_EDUCATIONAL = re.compile(
    r"^(?:(?:can|could|would|will) you )?(?:please )?(?:teach me|define|brainstorm|what does .+? mean\b|"
    r"(?:generate|write|invent) (?:a |an |another )?(?:joke|poem|story|idea)|"
    r"(?:tell|give) (?:me|us) (?:a |an |another )?(?:joke|poem|story|idea)|"
    r"(?:make up|imagine|invent|draw)\b|how (?:does|do) .+? work\b)|"
    r"^(?:בבקשה )?(?:אפשר )?(?:[תל]?למד(?:י)? אותי|מה (?:זה|פירוש)|איך (?:פועל|עובד)|"
    r"(?:[תל]?ספר(?:י)?|תן|תני|המצא|תמציא) (?:לי |לנו )?(?:סיפור|בדיחה|שיר|רעיון))\b"
)
_SMALL_TALK = re.compile(
    r"(?:(?:(?:hello|hi|hey)(?: there)?|good (?:morning|evening)|שלום|היי|הי|בוקר טוב|ערב טוב)[ ,!]+)?"
    r"(?:how are (?:you(?: doing| feeling)?|things)|how(?:'s| is) (?:it|your day) going|"
    r"what(?:'s| is) up|what are you up to|מה קורה|מה נשמע|מה שלומך|מה העניינים|איך עובר עליי?ך היום)"
    r"(?: (?:so far )?(?:today|right now|היום|כרגע))?"
)
_MISSING_TOPIC = re.compile(
    r"(?:(?:(?:can|could|would) you )?(?:please )?|בבקשה )"
    r"(?:(?:do you know )?what(?:'s| is) (?:new|the latest(?: release| version)?|happening)(?: today)?|"
    r"any (?:news|updates)|tell me more|"
    r"(?:check|explain|look up|search for) (?:it|this|that)(?: online| on the web)?|look (?:it|this|that) up|"
    r"(?:search|browse)(?: online| the web| the internet)?|look up|check online|"
    r"מה חדש(?: היום)?|מה העדכון|יש (?:עדכון|עדכונים)|(?:ת?ספר(?:י)?|ת?סביר(?:י)?) (?:לי )?עוד|"
    r"(?:ת?בדוק|תבדקי|ת?חפש(?:י)?|ת?סביר(?:י)?)(?: לי)?(?: (?:את זה|על זה))?(?: ברשת| באינטרנט)?)"
)
_SHORT_FOLLOWUP = frozenset({"מתי", "מי", "איפה", "when", "who", "where"})
# Only questions with an operational cue can ask the local classifier for help.
_SERVICE_LOOKUP = re.compile(
    r"\b(?:admit visitors|accepts? (?:visitors|reservations|bookings)|open to (?:visitors|the public)|"
    r"(?:requires?|needs?) (?:a reservation|an appointment)|"
    r"מקבל(?:ת|ים|ות)? (?:מבקרים|קהל)|פתוח(?:ה|ים|ות)? (?:למבקרים|לקהל))\b"
)
_NEWS_REQUEST = re.compile(
    r"^(?:(?:(?:please )?(?:tell me|give me|show me|explain|summari[sz]e)|what(?:'s| is| are)) (?:the )?)?"
    r"(?:(?:today's|latest|current|daily) (?:news|headlines)|(?:news|headlines) (?:today|from today))\b|"
    r"^(?:(?:בבקשה )?(?:ת?ספר(?:י)?|תן|תני|תביא|הצג|סכם) (?:לי |לנו )?|מה )?"
    r"(?:ה?חדשות|ה?כותרות) (?:מ?היום|העדכניות|האחרונות)\b"
)
_TIMELY = re.compile(
    r"\b(?:latest|newest|most recent|currently|right now|today|yesterday|tomorrow|this (?:week|month|year)|as of now|"
    r"what(?:'s| is) new|מה חדש|recent(?:ly)?|upcoming|still|this season|"
    r"in stock|tickets available|on sale|out of stock|"
    r"(?:last|next|previous) (?:match|game|round|race|vote|election|release|update|meeting|launch|flight|train|season)|"
    r"(?:ב|ל|מ)?(?:ה)?[א-ת]+ (?:האחרו(?:ן|נה|נים|נות)|הקרוב(?:ה|ים|ות)?|הבא(?:ה|ים|ות)?)|"
    r"לאחרונה|עדיין|בתוקף|במלאי|אזלו הכרטיסים|"
    r"היום|הערב|אתמול|מחר|כרגע|כעת|השבוע|נכון לעכשיו|(?:ה)?(?:עדכני|נוכחי)(?:ת|ות|ים)?|"
    r"(?:ה)?(?:גרס[הא]|מהדורה|חדשות|עדכונים) (?:הכי חדש(?:ה|ות|ים)|(?:ה)?אחרונ(?:ה|ות|ים)))\b|"
    r"\bcurrent (?:price|version|release|rate|law|guidelines?|president|prime minister|ceo)\b"
)
_LIVE_TOPIC = re.compile(
    r"\b(?:weather (?:like in|conditions in|in|for|forecast)|forecast for|(?:stock price|exchange rate|score|opening hours) (?:of|for|in|between)|"
    r"(?:the )?(?:president|prime minister|ceo) of|"
    r"(?:ה)?(?:תחזית מזג האוויר|מזג (?:ה)?אוויר) ב\S+|(?:ה)?שער (?:הדולר|האירו)|"
    r"כמה עולה|מי(?:הו|הי)? (?:ה)?נשיא(?:ת)? \S+|ראש (?:הממשלה|ממשלת \S+))\b"
)
_TOPIC_QUERY = re.compile(
    r"^(?:latest news|weather (?:in|for)|exchange rate (?:for|between)|תחזית מזג האוויר|"
    r"מזג (?:ה)?אוויר ב\S+|שער (?:הדולר|האירו))\b"
)
_FOLLOW_UP = re.compile(
    r"^(?:and (?:who|when|how|what|where|which)|what about|how about|against whom|"
    r"who (?:scored|won)(?: it| that| (?:in )?(?:the|their) (?:last )?(?:match|game))?(?=[?.!]*$)|"
    r"(?:who|when|where) (?:was|were) (?:it|that|they)|"
    r"ומה (?:עם|לגבי)|ומ(?:י|תי|ול מי)|ו(?:כמה|איפה|איזה|באיזה)|מול מי|מי (?:כבש|הבקיע|ניצח)(?: במשחק(?: האחרון)?)?(?=[?.!]*$)|מתי זה)\b"
)
_REPLACEMENT = re.compile(
    r"^(?:what about|how about|ומה לגבי|ומה עם)\s+(?P<new>[\w-]+(?: [\w-]+){0,5})\s+"
    r"(?:instead of|במקום)\s+(?P<old>[\w-]+(?: [\w-]+){0,5})[?.]?$", re.I)
_URL = re.compile(r"\b[a-z][a-z\d+.-]*://[^\s<>\"'`]+", re.I)
_SOURCE_REQUEST = re.compile(r"\b(?:read|look up|summari[sz]e|verify|check|review|compare|cite|סכם|תסכם|סכמי|בדוק|תבדוק|קרא|השווה)\b")
_CREDENTIAL_PARAM = re.compile(r"auth|token|key|secret|password|sign|credential|session|^sig$|^code$", re.I)
MAX_RESEARCH_QUESTION = 1200
MAX_CHAT_SOURCE_URLS = 16
SEARCH_QUERY_LIMIT = 360
_OPAQUE = re.compile(r"\S{65,}|\b(?:eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|[A-Fa-f0-9]{32,})\b")
_SENTENCES = re.compile(r"(?<=[.!?])\s+")
_CORRECTION = re.compile(
    r"^(?:correction(?: to (?:the |my )?(?:previous|earlier|last) [a-z-]{2,32})?|"
    r"תיקון(?: ל[א-ת]{2,20} (?:הקודמ(?:ת|ים|ות)?|האחרו(?:ן|נה|נים|נות)))?)\s*[:：!.,–—-]\s*", re.I)
# Delimit only complete clauses. A comma often joins the conditions of a single question.
_BACKGROUND_BOUNDARY = re.compile(r"(?<=[.!?:;])\s+|\s+[—–]\s+")
_BACKGROUND_CONSTRAINT = re.compile(
    r"\b(?:only|except|excluding|exclude|without|unless|must|required|instead of|subject to|"
    r"רק|למעט|מלבד|בתנאי|חובה|בלי|ללא|פרט ל)\b", re.I)
_FIRST_PERSON = re.compile(r"\b(?:i|we|my|our|mine|ours|אני|אנחנו|אנו|שלי|שלנו|לנו)\b", re.I)
_NARRATIVE = re.compile(
    r"(?:^|[,;.!?]\s*|\b(?:because|since|as)\s+)(?:i|we)\b|\b(?:i['’]m|we['’]re|אני|אנחנו|אנו)\b|"
    r"\b(?:i|we)\s+(?:\w+ed|have|had|own|lost|took|bought|hold|paid)\b|"
    r"\b(?:[וכבמל]?[כש][א-ת]{2,}תי|[ובכלמ]?(?:חשבוני|דרכוני|כתובתי|כרטיסי|הזמנתי))\b|"
    r"\b[וכש]*(?:הזמנתי|שילמתי|רכשתי|נסעתי|קיבלתי|הגשתי|הגעתי|שילמנו|רכשנו|הזמנו)\b", re.I)
_DEPENDENT = re.compile(r"\b(?:this|that|those|these|there|here|it|they|them|above|nearby|"
                        r"שם|לשם|משם|כאן|מכאן|הזה|הזאת|האלה|שלה|שלו|עבורו|אותה|אותו|אצלם|הנ[״\"]ל)\b", re.I)
_PUBLIC_HE_NAME = re.compile(r"\b(?:מוזיאון|ספריית|אוניברסיטת|עיריית|תחנת|רכבת|נמל|משרד)\s+[א-ת]{2,}")
_DOCUMENT_REQUEST = re.compile(
    r"\b(?:according to|reconcile|cross[- ]check|verify (?:against|using)|confirmed by)\b.{0,100}?"
    r"\b(?:official|published|reports?|records?|tables?|filings?|schedules?|revisions?)\b|"
    r"\b(?:לפי|על פי|השווה|הצלב|אמת)\b.{0,65}?(?:הדוח|הדוחות|הטבלה|המסמך הרשמי|הפרסום הרשמי|הודעת התיקון)")
_AS_OF = re.compile(r"^(?:(?:as (?:of|at)|נכון ל(?:מועד|תאריך)?)[־\s-]*)[^,;?]{0,55}[,;]\s*", re.I)
_DATED = re.compile(r"\bas (?:of|at)\s+(?:\d|[a-z]+\s+\d)|נכון ל(?:מועד|תאריך)?[־\s-]*\d|"
                    r"(?<!\w)\d{4}-\d{2}-\d{2}(?!\d)")
_PUBLIC_TERMS = re.compile(
    r"\b(?:eligibility (?:rules|criteria)|registration deadline|refund policy|stable release|affected versions|"
    r"supported versions|opening hours|hours of operation|admission (?:fee|price|cost)|ticket prices?|"
    r"billing minimum|closing date|release notes|entry into force|"
    r"(?:next|upcoming) (?:concert|gig|performance|show)s?|(?:perform|play) next|"
    r"(?:ה)?(?:הופעות קרובות|לוח הופעות|שעות ביקור|מחיר כניסה|דמי כניסה|מחיר כרטיס)|"
    r"מתי (?:יש |תתקיים |מתקיימת |תהיה )?(?:ה?הופעה|ה?מופע|הופעות) של|"
    r"תנאי (?:ה)?(?:זכאות|הרשמה|ביטול)|שעות (?:ה)?פתיחה|תאריך (?:ה)?תחולה|מועד (?:ה)?הגשה|"
    r"גרסה יציבה|גרסאות (?:מושפעות|נתמכות))\b"
)
_PUBLISHED_RATE = re.compile(r"\b(?:published|official|current|latest)\s+(?:price|rate|tariff|fee)s?\b|"
                             r"(?:תעריף|מחירון|מחיר|עמלה)\s+(?:ה)?(?:מפורסם|עדכני|נוכחי|רשמי)", re.I)
_QUERY_WORD = re.compile(r"[\w]+(?:[.+:/-][\w]+)*[+#]*", re.UNICODE)
_FILLER = frozenset("""what which who would were could with from also when where does please
    the and for that this these those האם אילו איזה מה של את אשר תוך אנא אפשר יש גם""".split())


def public_search_text(question: str) -> str:
    """Compact long questions for the provider. Keep the complete question for local checks."""
    if len(question) <= SEARCH_QUERY_LIMIT:
        return question
    words = {}
    for match in _QUERY_WORD.finditer(question):
        word = match.group()
        key = word.casefold()
        if key not in _FILLER and key not in words:
            words[key] = (match.start(), word)
    # Prefer names, quantities and version identifiers. Restore source order for search.
    def priority(entry):
        position, word = entry
        return (not any(ch.isdigit() or ch.isupper() for ch in word), position)

    selected = []
    length = 0
    for position, word in sorted(words.values(), key=priority):
        if length + len(word) + bool(selected) <= SEARCH_QUERY_LIMIT:
            length += len(word) + bool(selected)
            selected.append((position, word))
    return " ".join(word for _, word in sorted(selected))


def public_source_urls(message: str) -> list[str]:
    """Return literal public URL candidates. The Web provider enforces the project allowlist."""
    urls = []
    matches = list(_URL.finditer(message))
    if (len(message) > MAX_RESEARCH_QUESTION or len(matches) != message.count("://")
            or len(matches) > MAX_CHAT_SOURCE_URLS):
        return []
    for match in matches:
        url = match.group().rstrip(".,;!")
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if len(url) > 512:
            return []
        try:
            public_resource_host(url)
        except NetworkDenied:
            return []
        params = parse_qsl(urlsplit(url).query, keep_blank_values=True)
        if _PRIVATE_CONTEXT.search(unquote(url).casefold()) or any(_CREDENTIAL_PARAM.search(key) for key, _ in params):
            return []
        if url not in urls:
            urls.append(url)
    return urls


def _supplied_correction(text: str) -> bool:
    marker = _CORRECTION.match(text)
    if marker is None:
        return False
    lead = _SENTENCES.split(text[marker.end():], maxsplit=1)[0]
    return not any(pattern.match(lead) for pattern in (_INFORMATION_REQUEST, _EXPLICIT, _NEWS_REQUEST, _TOPIC_QUERY))


def public_question_private(question: str) -> bool:
    """Inspect the entire question before producing any search terms."""
    text = unicodedata.normalize("NFKC", question).casefold().replace("’", "'")
    prose = _URL.sub("", text)
    if "://" in text and not public_source_urls(question):
        return True
    return bool(not question.isprintable() or _supplied_correction(text) or _OPT_OUT.search(text) or _PRIVATE_CONTEXT.search(text)
                or _PERSONAL_CONTEXT.search(prose) or _NARRATIVE.search(prose) or _OPAQUE.search(prose))


def individual_query_review(message: str) -> bool:
    """A standing grant covers a short, impersonal request, not arbitrary surrounding prose."""
    return bool(_FIRST_PERSON.search(message) or _NARRATIVE.search(message) or _REPLACEMENT.fullmatch(message.strip())
                or _SENTENCES.search(message) or len(message.strip()) > SEARCH_QUERY_LIMIT)


def followup_query(previous: str, prompt: str) -> str | None:
    """Resolve a literal correction only against the immediately preceding public search."""
    correction = _REPLACEMENT.fullmatch(prompt)
    if correction:
        old = re.compile(r"(?<!\w)" + re.escape(correction["old"]) + r"(?!\w)", re.I)
        if len(old.findall(previous)) != 1 or _DEPENDENT.search(correction["new"]):
            return None
        query = old.sub(lambda _: correction["new"], previous)
    else:
        if re.search(r"\b(?:instead of|במקום)\b", prompt, re.I):
            return None
        query = f"{previous} {prompt}"
    if len(query) <= SEARCH_QUERY_LIMIT and not public_question_private(query):
        return query
    return None


def reviewed_public_subquestion(message: str) -> str | None:
    """Pick one intact, separately reviewable public question from a mixed personal turn."""
    text = message.strip()
    folded = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    if (len(text) > MAX_RESEARCH_QUESTION or not text.isprintable() or "://" in text
            or _supplied_correction(folded) or _OPT_OUT.search(folded) or _PRIVATE_CONTEXT.search(folded) or _OPAQUE.search(text)
            or any(any(ch.isdigit() for ch in m[0]) for m in _PERSONAL_CONTEXT.finditer(folded))):
        return None
    sentences = _BACKGROUND_BOUNDARY.split(text)
    intro = _AS_OF.sub("", sentences[0].casefold())
    if len(sentences) < 2 or _LOCAL_TASK.search(intro):
        return None
    if not (_FIRST_PERSON.search(text) or _NARRATIVE.search(text)) and (
            _INFORMATION_REQUEST.match(intro) or _EXPLICIT.search(intro)):
        return None
    # A trailing instruction or a second question changes the scope. Never drop it
    # or choose which of several questions the user meant to release.
    sentence = sentences[-1]
    background = " ".join(sentences[:-1])
    if ("?" in background or _BACKGROUND_CONSTRAINT.search(background)
            or len(sentence) > SEARCH_QUERY_LIMIT or not sentence.endswith("?")
            or not _INFORMATION_REQUEST.match(sentence.casefold()) or _DEPENDENT.search(sentence)
            or _FIRST_PERSON.search(sentence) or public_question_private(sentence)):
        return None
    # A generic follow-up would require silently moving the private context into search.
    subject = re.search(r"\b[A-Z][A-Za-z0-9_-]{2,}\b", sentence.partition(" ")[2]) or _PUBLIC_HE_NAME.search(sentence)
    if subject and web_intent(sentence) == "current":
        return sentence
    return None


def needs_topic_context(message: str) -> bool:
    """A short reference needs conversation history or a clarifying question."""
    text = unicodedata.normalize("NFKC", message).casefold().replace("’", "'").strip().rstrip("?!.,").strip()
    return bool(_MISSING_TOPIC.fullmatch(text) or text in _SHORT_FOLLOWUP)


def standalone_network_exclusion(clause: str) -> bool:
    """Only a complete opt-out clause can be dropped from a local calculation."""
    text = clause.casefold().replace("’", "'")
    match = _OPT_OUT.match(text)
    return bool(match and text[match.end():] in ("", " ברשת", " באינטרנט", " online", " access"))


def network_excluded(message: str) -> bool:
    text = unicodedata.normalize("NFKC", message).casefold().replace("’", "'")
    return bool(_OPT_OUT.search(" ".join(text.split())))


def conversation_web_exclusion(message: str) -> bool:
    """Carry only explicitly ongoing restrictions. Never grant web authority here."""
    text = " ".join(unicodedata.normalize("NFKC", message).casefold().replace("’", "'").split())
    return network_excluded(text) and not translation_payload(message) and bool(re.search(
            r"\b(?:from now on|for the rest of (?:this|the) (?:chat|conversation)|"
            r"(?:in|throughout) this (?:chat|conversation)|מעכשיו|מעתה|בכל השיחה|בשיחה (?:זו|הזאת))\b", text))


def explicit_web_lookup(message: str) -> bool:
    """A fresh explicit lookup still has to pass the normal policy and review."""
    return bool(_EXPLICIT.search(message.strip().casefold()) and web_intent(message) == "current")


def translation_payload(message: str) -> bool:
    """After an explicit translation header the payload is data, including imperatives."""
    header, separator, body = message.partition(":")
    return bool(separator and body.strip() and re.fullmatch(
        r"(?:(?:please )?translate|(?:בבקשה )?תרג(?:ם|מי))(?: [a-zא-ת-]+){0,5}",
        header.strip().casefold()))


def answer_request(message: str) -> bool:
    """Recognize conversation work independently of whether the web is available."""
    text = unicodedata.normalize("NFKC", message).strip().casefold().replace("’", "'")
    return bool(_supplied_correction(text) or _CREATIVE_OR_EDUCATIONAL.search(text)
                or _SMALL_TALK.fullmatch(text.rstrip("?!.,").strip())
                or _LOCAL_TASK.search(text) and not _PUBLISHED_RATE.search(text))


_SITE_INQUIRY = re.compile(
    r"^(?:(?:please )?(?:check|verify|look up|find) (?:.{0,68} )?(?:website|official site|official page)\b|"
    r"(?:בבקשה )?(?:ת?בדוק|בדקי|ברר|בררי|חפש|חפשי|תמצא|מצא)(?: לי)? (?:באתר|בעמוד)(?: הרשמי)? (?:של )?)",
    re.I,
)
_VISITOR_INFO = re.compile(
    r"\b(?:opens?|closes?|hours|times?|schedule|admission|prices?|costs?|tickets?|fee|availability|"
    r"ימים|בימי|שעות|שעה|שעת|תאריך|כרטיסים|לוח|זמני|[הבמ]?(?:כניסה|פתיחה|סגירה|מחיר|קבלה)|"
    r"נפתח(?:ת|ים|ות)?|נסגר(?:ת|ים|ות)?|פתוח(?:ה|ים|ות)?|סגור(?:ה|ים|ות)?)\b", re.I,
)
_SITE_WORK = re.compile(
    r"\b(?:app|code|this|our|my|your|test|build|fix|edit|change|add|book|order|buy|log ?in|sign ?in|"
    r"[ובל]?(?:האתר|באתר) (?:הזה|שלנו|שלי|שבנית)|[וה]?(?:אפליקציה|קוד|פרויקט|בדיקות|טופס|תקלה|כפתור)|"
    r"[ול]?(?:ת?תקן|בנה|תבנה|הוסף|תוסיף|שנה|ערוך|שמור|קנה|הזמן|התחבר|שלח))\b", re.I,
)


def public_site_inquiry(message: str) -> bool:
    """A factual visitor inquiry about a public site is separate from testing an app."""
    text = message.strip()
    return bool(_SITE_INQUIRY.search(text) and _VISITOR_INFO.search(text) and not _SITE_WORK.search(text)
                and not public_question_private(text) and not individual_query_review(text)
                and "://" not in text and ";" not in text)


def prefers_publisher(question: str) -> bool:
    """Treat mutable facts and requests naming a publisher as poor encyclopedia targets."""
    text = question.casefold()
    return bool(_TIMELY.search(text) or _PUBLIC_TERMS.search(text) or _VISITOR_INFO.search(text)
                or _LIVE_TOPIC.search(text) or _DOCUMENT_REQUEST.search(text) or _PUBLISHED_RATE.search(text)
                or re.search(r"\b(?:cite|official|website|publication|published|רשמי|האתר|האתרים|באתר|מקורות|תיעוד)\b", text))


def web_intent(message: str) -> Literal["local", "current", "followup", "ambiguous"]:
    """Select a public question for the project’s chat research policy."""
    query = message.strip()
    if network_excluded(query) or _supplied_correction(query.casefold()):
        return "local"
    if query.casefold().rstrip("?") in _SHORT_FOLLOWUP:
        return "followup"
    if not 5 <= len(query) <= MAX_RESEARCH_QUESTION or not query.isprintable():
        return "local"
    text = unicodedata.normalize("NFKC", query).casefold().replace("’", "'")
    if needs_topic_context(query) or _SMALL_TALK.fullmatch(text.rstrip("?!.,").strip()):
        return "local"
    text = _CORRECTION.sub("", text)
    remainder = _AS_OF.sub("", text)
    cost_lookup = bool(re.match(r"(?:calculate|compute|חשב(?:י)?|תחשב)\b", remainder)
                       and _PUBLISHED_RATE.search(remainder))
    if public_question_private(query) or (_LOCAL_TASK.search(remainder) and not cost_lookup):
        return "local"
    if "://" in text:
        sources = public_source_urls(query)
        requests_sources = (not _URL.sub("", query).strip(" ,;") or _SOURCE_REQUEST.search(text)
                            or _INFORMATION_REQUEST.search(text))
        return "current" if sources and requests_sources else "local"
    if len(query) > SEARCH_QUERY_LIMIT and not public_search_text(query):
        return "local"
    if _CREATIVE_OR_EDUCATIONAL.search(remainder):
        return "local"
    if (cost_lookup or public_site_inquiry(query) or _EXPLICIT.search(text) or _DOCUMENT_REQUEST.search(text)
            or _NEWS_REQUEST.search(text) or _TOPIC_QUERY.search(text) or _PRODUCT_DISCOVERY.search(text)
            or (re.match(r"(?:please )?explain\b|(?:בבקשה )?ת?סביר(?:י)?\b", text) and _LIVE_TOPIC.search(text))):
        return "current"
    if _FOLLOW_UP.search(text):
        return "followup"
    asks = bool(_INFORMATION_REQUEST.search(text) or "?" in text)
    # A date-qualified instruction often starts with a reference date, then an imperative.
    dated_request = _DATED.search(text) and (asks or re.search(
        r"(?:,\s*|^)(?:please\s+)?(?:check|identify|determine|compare|find|give|report|verify|"
        r"בדוק|בדקי|ברר|השווה|מצא|ציין|קבע|חשב|פרט)\b", text))
    if dated_request or (asks and (_TIMELY.search(text) or _LIVE_TOPIC.search(text)
                                  or _PUBLIC_TERMS.search(text) or _PUBLISHED_RATE.search(text))):
        return "current"
    if asks and _SERVICE_LOOKUP.search(text):
        return "ambiguous"
    return "local"


def needs_web_research(message: str) -> bool:
    """Recognize definite public research requests without calling a model."""
    return web_intent(message) == "current"
