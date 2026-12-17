"""Decide when to propose public-source research for a single chat message."""

import re
import unicodedata
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

from integrations.net import NetworkDenied, decoded_public_text, public_resource_host
from integrations.public_data import (
    GROUP_DETAIL, THIRD_PARTY as _THIRD_PARTY, VISITOR_INFO as _VISITOR_INFO, ambiguous_recipient, carries_private_data,
)


_OPT_OUT = re.compile(
    r"\b(?:offline|from memory only|without going online|"
    r"without (?:(?:using|accessing|connecting to) )?(?:the )?(?:web|internet|network|browsing|searching)|"
    r"(?:do not|don't|never|no) (?:(?:use|access) (?:the )?(?:web|internet|network)|go online|look online|look .*?up|browse|browsing|search|check online|web search|internet|network))\b|"
    r"(?:בלי|ללא) (?:גישה ל|שימוש ב|בדיקה ב|לבצע |לעשות )?(?:חיפוש|גלישה|ה?אינטרנט|ה?רשת|מקורות חיצוניים)|"
    r"\b(?:בלי|ללא|לא|אל|אין|אסור)\s+(?:[א-ת]+\s+){1,3}(?:[למב]ה?(?:אינטרנט|רשת)|[ב]?חיפוש)\b|"
    r"\b(?:בלי|ללא|לא|אין|אסור) (?:להשתמש ב|(?:לצאת|להתחבר|להיכנס|לגשת|יציאה) ל)(?:ה?אינטרנט|ה?רשת)\b|"
    r"\b(?:לא|אין|אסור) (?:לחפש|לגלוש|לבדוק)(?: \w+){0,4} ב(?:אינטרנט|רשת|גוגל)\b|"
    r"(?:בלי|ללא|אין צורך|אין) (?:לבדוק|לחפש|לגלוש)\b|אל (?:תבדוק|תבדקי|תחפש|תגלוש|תשתמש|תשלח|תעשה חיפוש)(?:י)?\b|מהידע שלך בלבד"
)
# Match the scope of a prohibition before interpreting a search command. An
# intervening verb, quantifier or possessive can separate the two in either
# language. Do not infer a ban from a topic that happens to mention the web.
_LOCAL_KNOWLEDGE = (r"(?:(?:your|the) )?(?:(?:own|existing|prior|local|current|stored) )?"
                    r"(?:knowledge|training data|memory|what you (?:already )?know)")
_LOCAL_KNOWLEDGE_HE = (r"(?:ה?ידע (?:ה?קיים|שלך|ה?פנימי|שכבר (?:אצלך|יש לך))|ה?זי?כרון(?: שלך)?|"
                       r"מה (?:שאתה|שאת) כבר יודעת?|מה שכבר ידוע לך)")
_RESTRICTED_ACCESS = re.compile(
    r"\b(?:avoid|without|no|zero|never|do not|don['’]t|must not|refrain from)\s+"
    r"(?:(?!but\b|except\b|and\b|other\b)[\w'-]+\s+){0,7}"
    r"(?:web(?:sites?)?|internet|network|brows\w+|search\w*|lookups?|"
    r"(?:https?|external|outbound|outgoing|outside|online|remote|internet) (?:requests?|calls?|access|connections?|"
    r"research|sources?|information|lookups?|services?|sites?|apis?)|look(?:ing)? (?:\w+ ){0,2}up|"
    r"(?:contact(?:ing)?|reach(?:ing)? out to|visit(?:ing)?|open(?:ing)?) (?:(?:the|any|a|an) )?sites?|"
    r"(?:fetch|send|transfer|contact)(?:ing)? (?:\w+ ){0,3}(?:outside(?: (?:this|the) (?:device|computer))?|online)|"
    r"leaving (?:this|the) (?:device|computer))\b|"
    r"\b(?:block|prevent|disable) (?:(?:all|any) )?(?:external|outbound|outgoing|network) "
    r"(?:requests?|calls?|connections?|access)\b|"
    rf"\b(?:{_LOCAL_KNOWLEDGE} (?:only|alone)|"
    rf"(?:only|just|solely|exclusively) (?:(?:from|use|using|on) )?(?:{_LOCAL_KNOWLEDGE}|"
    r"(?:sources|materials?) already provided)|"
    r"(?:stick to|use|using) local (?:knowledge|answers only)|"
    r"keep (?:\w+ ){1,4}on (?:this|the) (?:device|computer)|"
    r"(?:stay|staying|remain|remaining) (?:\w+ ){0,2}off (?:the )?(?:web|internet|line)|"
    r"(?:browsing|network access) (?:turned |switched )?off|disconnected from the internet|"
    r"(?:respond|answer|work) (?:only locally|locally only))\b|"
    r"\b[ולמש]?(?:אל|לא|בלי|ללא|אין|אסור|הימנע[וי]?|להימנע|תימנע[וי]?|אוסר(?:ת)?)\s+"
    r"(?:(?!אבל\b|למעט\b|אלא\b)[א-ת]+\s+){0,5}"
    r"(?:[מלב]?ה?(?:רשת|אינטרנט|גוגל|ווב|אונליין|חיפוש(?:ים)?|גלישה|מנועי? חיפוש|אתרים|אתרי אינטרנט|"
    r"שאילתות|מקורות (?:חיצוניים|מבחוץ|מהרשת|באינטרנט))|[תל]חפש[וי]?|[תל]גלו?ש[וי]?|"
    r"(?:בקשות?|פני(?:י?ה|ות)|(?:קריא|בדיק)(?:ה|ות)|[למ]?שירות(?:ים)?) (?:חיצוני(?:ת|ים|ות)?|https?|api|החוצה|מחוץ)|"
    r"(?:לפתוח|לפנות|להיכנס|לגשת|לשלוח|שליחה) (?:[א-ת]+ ){0,2}ל?אתר|"
    r"(?:לצאת|[יתנ]צאו?|יוצאת?) מה?(?:מכשיר|מחשב)|"
    r"(?:להעביר|להוציא|לשלוח|לפנות) (?:[א-ת]+ ){0,3}(?:החוצה|מחוץ))\b|"
    rf"\b(?:ו?רק (?:לפי |על סמך |מ(?:תוך )?|על (?:בסיס )?){_LOCAL_KNOWLEDGE_HE}|"
    rf"(?:לפי |מ)?{_LOCAL_KNOWLEDGE_HE} בלבד|"
    r"ת?שאיר[וי]? (?:[א-ת]+ ){0,4}(?:על |ב)ה?(?:מכשיר|מחשב) בלבד|"
    r"גישה לרשת כבויה|(?:במצב |הישאר |תישאר )(?:לא מקוון|אופליין)|"
    r"(?:אל|לא|אין) (?:[א-ת]+ ){0,2}(?:לחפש|תחפש|תבדוק) מחוץ ל|"
    r"(?:ללא|בלי|הימנע[וי]?|תימנע[וי]?|להימנע) מ?(?:גלישה|חיפושים?|אינטרנט|רשת))\b")
_PRIVATE_CONTEXT = re.compile(
    r"@|```|(?<![\w./-])(?:~/|/(?:users|home|private|etc|tmp|volumes|mnt|media)/|[a-z]:[\\/]|/(?:[\w.-]+/){2,})|"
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
    r"what(?:'s| is) new|מה חדש|recent(?:ly)?|upcoming|(?P<continuation>still|עדיין)|this season|"
    r"in stock|tickets available|on sale|out of stock|"
    r"(?:last|next|previous) (?:match|game|round|race|vote|election|release|update|meeting|launch|flight|train|season)|"
    r"(?:ב|ל|מ)?(?:ה)?[א-ת]+ (?:האחרו(?:ן|נה|נים|נות)|הקרוב(?:ה|ים|ות)?|הבא(?:ה|ים|ות)?)|"
    r"לאחרונה|בתוקף|במלאי|אזלו הכרטיסים|"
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
_LINK_LIKE = re.compile(r"\b[a-z][a-z\d+.-]{0,30}:[/\\]|\bhttps?//|(?<!\S)//[a-z]", re.I)
MAX_RESEARCH_QUESTION = 1200
MAX_CHAT_SOURCE_URLS = 16
SEARCH_QUERY_LIMIT = 360
_OPAQUE = re.compile(r"\S{65,}|\b(?:eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|[A-Fa-f0-9]{32,})\b")
_SENTENCES = re.compile(r"""(?:(?<=[.!?])|(?<=[.!?]["'”’״»]))\s+""")
_QUOTED_CLAUSE = re.compile(
    r"""(?:(?<!\w)|(?<=\b[ובכלמשה]))"""
    r"""(?:"[^"\n]+"|“[^”\n]+”|[‘'](?:[^'’\n]|(?<=\w)['’](?=\w))+[’']|״[^״\n]+״|«[^»\n]+»)(?!\w)""")
_INLINE_CODE = re.compile(r"`+[^`\n]+`+")
# Assignments, function calls and shell arguments make a URL part of supplied code.
# This check can only withhold a request. No code here is executed or evaluated.
_URL_ARGUMENT = re.compile(
    r"""(?:\b[\w.]+\s*=\s*|\b[\w.]+\(\s*|\b(?:curl|wget)\s+|"""
    r"""(?:(?<!\S)--?[\w-]+\s+|(?:^|\s)\$\s+|"""
    r"""\b(?:(?:command|shell|[בהל]?פקוד[הת]|מה עושה)\b[^:!?;]{0,32}|what (?:does|will)\b[^:!?;]{1,48}\bdo)\s*[:：]\s*)"""
    r"""(?:\S+\s+){0,8})["'`]?https?://""")
_CORRECTION = re.compile(
    r"^(?:correction(?: to (?:the |my )?(?:previous|earlier|last) [a-z-]{2,32})?|"
    r"תיקון(?: ל[א-ת]{2,20} (?:הקודמ(?:ת|ים|ות)?|האחרו(?:ן|נה|נים|נות)))?)\s*[:：!.,–—-]\s*", re.I)
# Delimit only complete clauses. A comma often joins the conditions of a single question.
_BACKGROUND_BOUNDARY = re.compile(_SENTENCES.pattern + r"|(?<=[:;])\s+|\s+[—–]\s+")
# A clause can make a request unsafe to send without making it safe to cut
# out the rest. In particular, never extract a new search at a comma.
_CLAUSE_BREAK = re.compile(r"[,،;]|:(?=\s)|(?<=\s)[—–-](?=\s)")
_ATTACHMENT = re.compile(
    r"\b(?:with|using|via|under|based on|according to|עם|לפי|באמצעות|על פי|בהתבסס על|בצירוף|לגבי)\s+")
_RECORD = re.compile(
    r"\b(?:(?:an?|the|this)\s+)?(?:[\w'-]+\s+){0,2}"
    r"(?:documents?|details?|form|letter|report|receipt|statement|records?|confirmation|locator|"
    r"reservation|booking|itinerary|voucher|certificate|[הב]?(?:מסמ[ךכ]י?|אישור|אסמכת[את]|הזמנ[הת]|מכתב|"
    r"פרטי|רשומ[הת]|טופס|קבלה|תעוד[הת]))\b")
_PUBLISHED = re.compile(
    r"\b(?:official|public|published|government|[הב]?(?:רשמי|ציבורי|ממשלתי)(?:ת|ים|ות)?)\b")
_SCOPE_PREFIX = re.compile(
    r"(?:please|hello|hi|hey|בבקשה|היי?|שלום)|"
    r"(?:(?:in|at|near|on|during|for|regarding|about|לגבי)\s+|ב(?=[א-ת]))"
    r"[\w׳'־-]+(?: (?!(?:for|with|של|עם|עבור)\b)[\w׳'־-]+){0,3}|"
    r"for \d+ \w+(?: and \d+ \w+)+|ל\w+ \w+(?:ים|ות) ו\w+ \w+(?:ים|ות)|"
    r"(?:(?:according to|based on|using|on|from)\b.{1,90}\b(?:website|site|page|report)\b.{0,65}|"
    r"(?:לפי|על פי|באתר|בעמוד)\s+.{1,90})")
_SCOPE_DETAIL = re.compile(r"(?:include|including|also|with|give|provide|כולל|כלול|הוסף|ציין|גם)\b")
_COORDINATED = re.compile(r"\b(?:and|or|ו[א-ת]{2,})\b")
_BACKGROUND_CONSTRAINT = re.compile(
    r"\b(?:only|except|excluding|exclude|without|unless|must|required|instead of|subject to|"
    r"רק|למעט|מלבד|בתנאי|חובה|בלי|ללא|פרט ל)\b", re.I)
_FIRST_PERSON = re.compile(r"\b(?:i|we|my|our|mine|ours|אני|אנחנו|אנו|שלי|שלנו|לנו)\b", re.I)
_NARRATIVE = re.compile(
    r"(?:^|[,;.!?]\s*|\b(?:because|since|as)\s+)(?:i|we)\b|\b(?:i['’]m|we['’]re|אני|אנחנו|אנו)\b|"
    r"\b(?:i|we)\s+(?:\w+ed|have|had|own|lost|took|bought|hold|paid)\b|"
    r"\b(?:[וכבמל]?[כש][א-ת]{2,}תי|[ובכלמ]?(?:חשבוני|דרכוני|כתובתי|כרטיסי|הזמנתי))\b|"
    r"\b[וכש]*(?:הזמנתי|הזמנו|(?:שילמ|רכש|נסע|קיבל|הגש|הגע)(?:תי|נו))\b", re.I)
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
    r"(?:ה)?(?:הופעות קרובות|לוח הופעות|שעות ה?ביקור|מחיר ה?(?:כניסה|כרטיס)|דמי ה?כניסה)|"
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
        if url.endswith("?") and url.count("?") == 1:
            url = url[:-1]  # An empty query often doubles as the sentence's punctuation.
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if len(url) > 512:
            return []
        try:
            public_resource_host(url)
            decoded = decoded_public_text(url)
        except NetworkDenied:
            return []
        params = parse_qsl(urlsplit(url).query, keep_blank_values=True)
        if _PRIVATE_CONTEXT.search(decoded.casefold()) or any(_CREDENTIAL_PARAM.search(key) for key, _ in params):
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


def _quoted_question(text: str) -> str | None:
    """Return the user's separate question verbatim, excluding a quoted premise."""
    if len(text) > MAX_RESEARCH_QUESTION or not text.endswith("?"):
        return None
    for passage in _QUOTED_CLAUSE.finditer(text):
        lead = text[:passage.start()].casefold()
        if _INFORMATION_REQUEST.match(lead) or _EXPLICIT.match(lead):
            continue
        question = text[passage.end():].lstrip(" .!?,;:–—")
        if "?" in question[:-1] or _SENTENCES.search(question):
            continue
        # Without punctuation, require a new request after the quote. A quoted
        # product name within a standalone public question is part of its scope.
        if not (_SENTENCES.search(text, passage.end()) or _INFORMATION_REQUEST.match(question.casefold())
                or _EXPLICIT.match(question.casefold())):
            continue
        return question
    return None


def _mixed_search_scope(text: str) -> bool:
    """Check for a separate narrative around an otherwise standalone public question."""
    # A request to use a supporting record is not permission to disclose it.
    # Check the relation before stripping quotations, shortening or rewriting
    # the question. Public reports still have to pass the full payload checks.
    normalized = unicodedata.normalize("NFKC", text).casefold()
    if _THIRD_PARTY.search(normalized):
        return True
    for match in _ATTACHMENT.finditer(normalized):
        fragment = normalized[match.end():].strip()
        record = _RECORD.match(fragment)
        if record and not _PUBLISHED.search(fragment[:record.end()]):
            tail = fragment[record.end():].strip(" .,?!")
            # A generic booking option qualified by location is different from
            # a specific attached record. Never exempt owners or identifiers.
            option = (match[0].strip() == "with" and
                      re.fullmatch(r"an? (?:[a-z-]+ ){1,2}(?:reservation|booking)", record[0]) and
                      re.fullmatch(r"(?:in|at|near) [^\W\d_]+(?: [^\W\d_]+){0,2}", tail))
            if tail and not option:
                return True
    # Multiple sentences already require individual review. Don't recast
    # subordinate clauses in a long question as a new public request.
    if not _CLAUSE_BREAK.search(text) or _SENTENCES.search(text):
        return False
    # Preserve numeric separators and commas before the year within a date.
    text = re.sub(r"(?<=\d)[,،](?=\d|\s+\d{4}\b)", "", user_intent_text(text))
    text = _AS_OF.sub("", _CORRECTION.sub("", text))

    def request(clause):
        return any(p.match(clause) for p in (_INFORMATION_REQUEST, _EXPLICIT, _SOURCE_REQUEST, _TOPIC_QUERY, _NEWS_REQUEST))

    for marker in _CLAUSE_BREAK.finditer(text):
        lead = text[:marker.start()].strip()
        tail = text[marker.end():].strip()
        if not lead or not tail:
            continue
        if request(tail):
            if not (request(lead) or _TIMELY.fullmatch(lead) or _SCOPE_PREFIX.fullmatch(lead)):
                return True
        # A detached label and value can be as short as two words. Preserve
        # coordinated lists, explicit constraints and ordinary query modifiers.
        elif request(lead) and (marker[0] in ";—–-" or " " in tail and not _COORDINATED.search(tail)):
            if not (_SCOPE_DETAIL.match(tail) or GROUP_DETAIL.fullmatch(tail) or _BACKGROUND_CONSTRAINT.match(tail)
                    or _SCOPE_PREFIX.fullmatch(tail) or _PUBLIC_TERMS.match(tail) or _VISITOR_INFO.match(tail)):
                return True
    return False


def _private_payload(prose: str, *, source_read=False) -> bool:
    """Check before shortening a query or isolating a public request from its background."""
    try:
        original = decoded_public_text(prose)
        decoded = original.casefold().replace("’", "'")
    except NetworkDenied:
        return True
    if re.search(r"\$(?:\{[a-z_]\w*\}|\()", decoded):
        return True
    # Data attached to an otherwise public question is not a search term. A
    # separate personal aside, annotated record or labeled value can be in a
    # different language. Withhold the whole search, never rewrite its scope.
    if not source_read and (
            re.search(r"[\[(](?:[^\s\])]+\s+){2,}[^\s\])]+[\])]", original)
            or re.search(r"(?:^|\s)[\w-]+\s*=\s*[A-Z][\w'’-]{2,}", original)
            or re.search(r"<[\w:.-]+(?:\s+[^>]*)?>[^<]+</[\w:.-]+>", original)):
        return True
    # A direct page read never transmits the prose. A search would send it,
    # including code. Permit inline formatting of a single name such as an API.
    if not source_read and "`" in decoded:
        if "`" in _INLINE_CODE.sub("", decoded) or any(
                not _QUERY_WORD.fullmatch(m[0].strip("`").removesuffix("()")) for m in _INLINE_CODE.finditer(decoded)):
            return True
    # Valid literal links were removed separately. Encoded or malformed links
    # must never become a search-provider query when URL validation fails.
    return bool(carries_private_data(original) or _LINK_LIKE.search(decoded)
                or original != prose and (_PRIVATE_CONTEXT.search(decoded) or network_excluded(decoded)
                                         or ambiguous_recipient(original)
                                         or _PERSONAL_CONTEXT.search(decoded) or _NARRATIVE.search(decoded)))


def _code_url(text: str) -> bool:
    return bool(_URL_ARGUMENT.search(text) or any("://" in m[0] for m in _INLINE_CODE.finditer(text)))


def user_intent_text(message: str) -> str:
    """Project only the user's instructions. Never use this view for privacy checks or outbound text."""
    text = unicodedata.normalize("NFKC", message).casefold().replace("’", "'")
    if "://" in text and _code_url(text):
        return ""
    text = _INLINE_CODE.sub(" ", _QUOTED_CLAUSE.sub(" ", text))
    # Retain a terminal question mark but never a URL's query parameters.
    def punctuation(match):
        token = match.group()
        return " ? " if token.endswith("?") and token.count("?") == 1 else " "

    return " ".join(_URL.sub(punctuation, text).split())


_ATTRIBUTION = r"(?:according\s+to|based\s+on|לפי|על\s+(?:פי|סמך))"
_DENIED_READ = re.compile(
    r"\b(?:(?:not|don't|never|no|without)\s+(?:\w+\s+){0,2}(?:open|access|visit|read|fetch|use|check|"
    r"consult|request|contact|load|go to|click|navigate to|retrieve)(?:ing)?|"
    r"[ו]?(?:אל|לא|בלי|ללא|אסור)\s+(?:\w+\s+){0,2}(?:[תל]?(?:קרא|קרוא|פתח|פתוח|בדוק|היכנס|יכנס|"
    r"גשת|גש|גלוש|שתמש|השתמש|בקר|לחץ)[וי]?|קריאה|גישה|כניסה|פתיחה))\b"
)
_EXCLUDED_URL = re.compile(
    r"""\b(?:not|except|skip|ignore|exclude|excluding|instead of|rather than|[ו]?(?:לא|למעט|במקום|מלבד|דלג|התעלם))"""
    r"""\s+(?:(?:the|את|על|מ)\s+)?["'(<]?https?://"""
)


def _source_excluded(text: str) -> bool:
    """Source reads dispatch every listed URL. Never guess a subset after a veto."""
    if _EXCLUDED_URL.search(text):
        return True
    prose = " ".join(_URL.sub(" ", text).split())
    if _DENIED_READ.search(prose):
        return True
    if text.count("://") == 1:
        return False
    # A mixed narrative can quote a former target alongside the desired one.
    # A simple list (including individually quoted addresses) is unambiguous.
    return bool((individual_query_review(prose) or _SENTENCES.search(text)) and user_intent_text(text).strip(" ,;")
                or re.search(r"\b(?:not|never|don't|except|instead|without|skip|exclude|ignore|"
                             r"[ו]?(?:אל|לא|למעט|במקום|מלבד|בלי|ללא))\b", prose))


_ADDRESS_QUERY = re.compile(
    r"^(?:(?:what|which)\s+(?:(?:is|are)\s+)?(?:the\s+)?(?:url\s+)?"
    r"(?:host(?:name)?|domain(?: name)?|subdomain|scheme|protocol|url path|query string|fragment|port number)\b"
    r"|(?:does|is|has)\s+(?:(?:this|the|that|a)\s+)?(?:url|link|address)?\s*(?:use|using|contain|an?)?\s*"
    r"(?:https?|a valid url|relative|absolute)\b"
    r"|(?:מה|מהו|מהי|איזה|איזו)\s+(?:שם\s+)?ה?(?:דומיין|מתחם|פרוטוקול|מארח|נתיב|פורט)\b"
    r"|האם\s+(?:ה?(?:קישור|כתובת|לינק)\s+)?(?:משתמשת?\s+ב[-־]?)?(?:https?|תקינ[ה]?)\b)")
_NO_REDIRECT = re.compile(
    r"\b(?:stay|remain|keep|stick) (?:on|at|within|to) (?:this|the|that) (?:exact |same |supplied |provided )?"
    r"(?:page|url|address|path)\b|"
    r"\b(?:(?:stop|halt|abort) (?:if|on|when) (?:\w+ ){0,3}(?:redirect\w*|moves?|changes?)|"
    r"ו?עצור אם (?:[א-ת]+ ){0,3}(?:מפנה|מועבר[ת]?))\b|"
    r"\b(?:no|not|never|don't|without|disable|prevent|avoid|skip|decline|deny|reject|block|refuse|"
    r"[ו]?(?:אל|לא|בלי|ללא|מנע|אסור|חסום|דחה))\s+"
    r"(?:[\w'-]+\s+){0,5}(?:redirect(?:s|ion|ions|ing)?|ה?הפני(?:ה|ות)|[לב]?(?:עמוד|כתובת|דף|יעד) אחר[ת]?|"
    r"(?:chang(?:e|ing)|switch(?:ing)?) (?:the |its )?(?:address|location|url|path|destination))\b")


# The automatic path can change engines, reformulate a query and read other
# hosts. A grant for that path does not cover a narrower transfer contract.
_QUERY_RESTRICTION = re.compile(
    r"\b(?:(?:without|don't|do not|never|avoid|no)\s+(?:\w+\s+){0,2}"
    r"(?:send(?:ing)?|shar(?:e|ing)|forward(?:ing)?|submit(?:ting)?|transmit(?:ting)?|disclos(?:e|ing))"
    r"|[ו]?(?:בלי|ללא|אל|לא|אין)\s+(?:\w+\s+){0,2}(?:[לת]?(?:שלוח|שלח|שתף|העביר|עביר|מסור|מסר)[וי]?|שיתוף|שליחת?)"
    r"|(?:using|via|through|search|consult|use)\s+(?:only|exclusively|solely)\s+(?:the\s+)?[\w.-]+"
    r"|(?:only|exclusively|solely)\s+(?:via|through|using|on)\s+[\w.-]+"
    r"|(?:רק|בלבד)\s+(?:דרך|באמצעות|בעזרת|באתר)\s+[\w.-]+"
    r"|(?:only|exclusively|solely|just|never|except|without|ו?רק|בלבד|מלבד|בלי)\s+"
    r"(?:(?:use|using|search|via|through|on|with|the|consult|[במ]?דרך|באמצעות|[במ]מנוע|חיפוש)\s+){0,3}"
    r"[במ]?(?:duckduckgo|bing|google|mwmbl|brave search|yahoo|גוגל|בינג)"
    r"|(?:[במ](?:מנוע|אתר)\s+[\w.-]+|[במ]?(?:duckduckgo|bing|google|mwmbl|brave search|yahoo|גוגל|בינג))"
    r"\s+(?:only|exclusively|בלבד)"
    r"|(?:using|via|through|on|דרך|באמצעות)\s+[^\s,.;!?]+\s+(?:only|exclusively|בלבד))\b")


_PAGE = r"(?:address|url|link|location|page|document|resource)"
_HE_PAGE = r"(?:כתובת|דף|עמוד|קישור|מסמך|לינק)"
_EXACT_SOURCE = re.compile(
    rf"\b(?:only|just|solely|exclusively|limit\w* to|confine\w* to|one|single|exact(?:ly)?|precise(?:ly)?|original|pasted|supplied|no other) "
    rf"(?:[a-z'-]+ ){{0,3}}{_PAGE}\b|\b{_PAGE} (?:[a-z'-]+ ){{0,2}}(?:only|alone|exclusively)\b|"
    rf"\b(?:ו?רק|הגבל[וי]?|היצמד[וי]?|אל|לא|אין|מ?בלי|ללא) (?:[א-ת]+ ){{0,4}}[בלמ]?ה?{_HE_PAGE}\b|"
    rf"\b[בלמ]?ה?{_HE_PAGE} (?:[א-ת]+ ){{0,3}}(?:בלבד|אח[דת]|המקורי[ת]?|המדויק[ת]?)\b|"
    r"\b(?:no navigation|without (?:leaving|navigating|visiting another)|(?:do not|don't|never) (?:navigate|leave))\b")


# Retain the position of a literal address while ignoring its contents.
# "Only <URL>" narrows the address. "Only this site" narrows the host.
_EXCLUSIVE_URL = re.compile(
    r"\b(?:only|just|exclusively|solely|exactly|precisely|ו?רק|בדיוק) "
    r"(?:(?:from|at|on|via|read|check|open|use|the|following|את|לפי|קרא|בדוק) ){0,3}@|"
    r"@ (?:and )?(?:alone|only|exclusively|solely|(?:nothing|nowhere) else|בלבד|ותו לא|ו?לא (?:עוד|יותר|מעבר))\b")
_SITE_ONLY = re.compile(r"\b(?:(?:site|website|domain|host) (?:only|alone|exclusively)|"
                        r"ב?ה?אתר (?:הזה |זה )?בלבד)\b")


def redirects_allowed(question: str) -> bool:
    """A per-request restriction can narrow an existing publisher-read grant."""
    text = _policy_text(_URL.sub(" ", question))
    # The user can constrain the destination without knowing how a redirect
    # works. This restriction includes navigation within the same host.
    if _NO_REDIRECT.search(text):
        return False
    if "://" not in question:
        return True
    marked = " ".join(re.findall(r"@|\w+", _policy_text(_URL.sub(" @ ", question))))
    return not (_EXACT_SOURCE.search(text) or _EXCLUSIVE_URL.search(_SITE_ONLY.sub(" ", marked)))


def linked_site_question(question: str) -> bool:
    """A URL alone or a request confined to supplied content stays on those pages."""
    if individual_query_review(question) or not redirects_allowed(question):
        return False
    text = user_intent_text(question)
    if _SITE_ONLY.search(text) or re.search(
                 r"\b(?:only|solely|exclusively|just|nowhere else|confin(?:e|ed)|limit(?:ed)? to|"
                 r"(?:within|restrict\w*|keep to) (?:\w+ ){0,4}(?:site|website|domain|host)|"
                 r"ו?ת?י?צמד|בתחו(?:ם|מי) ה?אתר|"
                 r"restrict(?:ed)? to|this (?:page|link|document)|(?:stay|remain|keep|stick) (?:on|in|within|to)|"
                 r"(?:same|single) (?:site|domain|host|page)|[ו]?(?:הגבל|תתמקד|היצמד|הסתמך|הישאר|תישאר|השאר)[וי]?|"
                 rf"{_ATTRIBUTION}|no|not|never|don't|without|summari[sz]e|translate|quote|"
                 r"רק|בלבד|בלי|ללא|[ו]?(?:אל|לא)|ב(?:עמוד|דף|קישור|מסמך)|ת?סכ[םמ]י?|ת?תרג[םמ]י?|צטט)\b", text):
        return False
    return bool(("?" in text and _INFORMATION_REQUEST.match(text))
                or re.search(r"\b(?:find|search|explore|research|verify|ת?חפש[וי]?|מצא[וי]?|חקור|אמת)\b", text))


def public_question_private(question: str) -> bool:
    """Inspect the entire question before producing any search terms."""
    original = unicodedata.normalize("NFKC", question)
    text = original.casefold().replace("’", "'")
    # Keep the original case for structured fields, locator codes and names.
    raw_prose = _URL.sub("", original)
    prose = raw_prose.casefold().replace("’", "'")
    if _QUERY_RESTRICTION.search(prose):
        return True
    if "://" in text and (not public_source_urls(question) or _source_excluded(text) or _code_url(text) or _quoted_question(text)
            or any("://" in m[0] and not _URL.fullmatch(m[0][1:-1]) for m in _QUOTED_CLAUSE.finditer(text))):
        return True
    return bool(not question.isprintable() or _supplied_correction(text) or network_excluded(text) or _PRIVATE_CONTEXT.search(text)
                or "://" not in text and _mixed_search_scope(text)
                or _PERSONAL_CONTEXT.search(prose) or _NARRATIVE.search(prose) or _OPAQUE.search(raw_prose)
                or _private_payload(raw_prose, source_read="://" in text))


def individual_query_review(message: str) -> bool:
    """A standing grant covers a short, impersonal request, not arbitrary surrounding prose."""
    normalized = unicodedata.normalize("NFKC", message)
    return bool(_FIRST_PERSON.search(message) or _NARRATIVE.search(message) or _REPLACEMENT.fullmatch(message.strip())
                or ambiguous_recipient(normalized)
                or _SENTENCES.search(message) or len(message.strip()) > SEARCH_QUERY_LIMIT
                or _SENTENCES.search(normalized) or _mixed_search_scope(normalized) or _quoted_question(message.strip()))


def followup_query(previous: str, prompt: str) -> str | None:
    """Resolve a literal correction only against the immediately preceding public search."""
    if _mixed_search_scope(prompt):
        return None
    # A new owner or beneficiary in a dependent question isn't covered by
    # the preceding lookup. Keep explicit public place references intact.
    if any(not _PUBLIC_HE_NAME.fullmatch(m[1].removeprefix("ה"))
           for m in re.finditer(r"\bשל\s+([א-ת׳'-]+\s+[א-ת׳'-]+)\b", prompt)):
        return None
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
    # A service on the previous turn and a recipient on this turn can
    # form a private disclosure only when joined. Recheck at dispatch too.
    if len(query) <= SEARCH_QUERY_LIMIT and not public_question_private(query) and not ambiguous_recipient(query):
        return query
    return None


def matches_public_turn(prompt: str, previous: str | None, query: str, sources: list[str]) -> bool:
    """A planning result cannot introduce terms from documents, model output or unrelated turns."""
    if not prompt or public_question_private(query) or sources != public_source_urls(query):
        return False
    intent = web_intent(prompt)
    if sources:
        return intent == "current" and query == prompt
    if individual_query_review(prompt) or len(query) > SEARCH_QUERY_LIMIT:
        return False
    if intent == "followup":
        return bool(previous and not individual_query_review(previous) and web_intent(previous) != "local"
                    and followup_query(previous, prompt) == query)
    return intent == "current" and query == prompt


def reviewed_public_subquestion(message: str) -> str | None:
    """Pick one intact, separately reviewable public question from a mixed personal turn."""
    text = message.strip()
    folded = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    if (len(text) > MAX_RESEARCH_QUESTION or not text.isprintable() or "://" in text or _QUERY_RESTRICTION.search(folded)
            or _supplied_correction(folded) or network_excluded(folded) or _PRIVATE_CONTEXT.search(folded) or _OPAQUE.search(text)
            or _private_payload(text)
            or any(any(ch.isdigit() for ch in m[0]) for m in _PERSONAL_CONTEXT.finditer(folded))):
        return None
    quoted = _quoted_question(text)
    if quoted and supplied_question(folded):
        return None
    sentences = [text[:-len(quoted)], quoted] if quoted else _BACKGROUND_BOUNDARY.split(text)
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


def _policy_text(message: str) -> str:
    # Normalize only the local inspection copy. Retain the actual wire text.
    text = unicodedata.normalize("NFKC", message).casefold().replace("’", "'")
    text = re.sub("[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]", "", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return " ".join(re.sub("[־‐‑–—-]", " ", text).split())


def network_excluded(message: str) -> bool:
    text = _policy_text(message)
    return bool(_OPT_OUT.search(text) or _RESTRICTED_ACCESS.search(text))


def conversation_web_exclusion(message: str) -> bool:
    """Carry only explicitly ongoing restrictions. Never grant web authority here."""
    text = _policy_text(message)
    command = text.removeprefix("please ").rstrip(".!")
    standing = command.startswith("never ") and (_OPT_OUT.fullmatch(command) or _RESTRICTED_ACCESS.fullmatch(command))
    return network_excluded(text) and not translation_payload(message) and bool(standing or re.search(
            r"\b(?:never (?:use|search|browse|look|go online)|"
            r"(?:until|unless) (?:further notice|(?:i|we) (?:allow|approve|authori[sz]e|give|say|ask|permit))|"
            r"(?:all|any) (?:of )?(?:my |our |the )?(?:next|future|following|remaining|subsequent) "
            r"(?:responses|replies|turns|questions|answers|messages|exchanges)|"
            r"(?:this|our|the whole|the entire) (?:discussion|session|exchange[s]?|thread|conversation|chat)|"
            r"לעולם|תמיד|מכאן ואילך|עד (?:ש(?:א|נ)[א-ת]+|להודעה (?:חדשה|נוספת))|"
            r"(?:עד ל?סיום|בשאר|עד ש[א-ת]+ את|ל(?:כל )?אורך|במשך|למשך) (?:כל )?ה?(?:דיון|דו שיח|שיח|שיחה|התכתבות|צ['׳]?אט)|"
            r"[בל]?כל (?:עוד (?:אנו|אנחנו) (?:מדברים|מתכתבים)|ה(?:תשובות|שאלות|הודעות|פניות|תגובות) (?:של[ינ]ו?|הבאות)))\b|"
            r"\b(?:from (?:now|this point|here) (?:on|onward[s]?|forward)|for the rest of (?:this|the) (?:chat|conversation)|"
            r"(?:this|the)(?: (?:current|entire|whole))? (?:chat|conversation)|"
            r"until (?:i|we) (?:say|ask|request) otherwise|all (?:future|subsequent|further) (?:messages|turns|replies)|"
            r"מעכשיו|מעתה|מכאן והלאה|מהרגע הזה|עד (?:שאגיד|שאומר|שאציין|להודעה) אחרת|"
            r"ו?עד (?:סוף|תום) (?:הדיון|השיחה|הצ['׳]?אט)|"
            r"(?:בכל|במשך|למשך|לאורך|בהמשך|לכל אורך)(?: כל)? (?:השיחה|הדיון|הצ['׳]?אט|ההתכתבות)|"
            r"ב(?:שיחה|דיון|צ['׳]?אט|התכתבות) (?:זה|הזה|זו|הזו|הזאת|הנוכחי[ת]?))\b", text))


def explicit_web_lookup(message: str) -> bool:
    """A fresh explicit lookup still has to pass the normal policy and review."""
    text = user_intent_text(message)
    return bool(_EXPLICIT.search(text) and web_intent(message) == "current")


def translation_payload(message: str) -> bool:
    """After an explicit translation header the payload is data, including imperatives."""
    header, separator, body = message.partition(":")
    return bool(separator and body.strip() and re.fullmatch(
        r"(?:(?:please )?translate|(?:בבקשה )?תרג(?:ם|מי))(?: [a-zא-ת-]+){0,5}",
        header.strip().casefold()))


def supplied_question(text: str) -> bool:
    """Is the freshness cue in the premises rather than in the question?

    Narrow the route only. Explicit lookups and questions about real services
    still pass through the ordinary public-query controls.
    """
    if question := _quoted_question(text):
        # Dates and commands in the document cannot request a lookup. A
        # continuation cue alone can refer to unresolved facts in the text.
        return not (any(match.lastgroup != "continuation" for match in _TIMELY.finditer(question))
                    or any(pattern.search(question) for pattern in (
                        _EXPLICIT, _DATED, _PUBLIC_TERMS, _LIVE_TOPIC, _PUBLISHED_RATE, _SERVICE_LOOKUP,
                        _PRODUCT_DISCOVERY, _DOCUMENT_REQUEST, _NEWS_REQUEST, _TOPIC_QUERY)))
    if "?" not in text or "://" in text or _EXPLICIT.search(text) or _DATED.search(text):
        return False
    parts = _SENTENCES.split(text)
    if len(parts) < 2 or "?" in text[:-1] or not text.endswith("?"):
        return False
    question = parts[-1]
    if (not _INFORMATION_REQUEST.match(question) or _PUBLIC_TERMS.search(text)
            or _LIVE_TOPIC.search(text) or _PUBLISHED_RATE.search(text) or _SERVICE_LOOKUP.search(text)
            or _PRODUCT_DISCOVERY.search(text) or _DOCUMENT_REQUEST.search(text)):
        return False
    premises = " ".join(parts[:-1])
    cues = list(_TIMELY.finditer(text))
    if (cues and all(cue.lastgroup == "continuation" for cue in cues)
            and (len(parts) >= 3 or not _TIMELY.search(question))
            and re.match(r"^(?:what|which|how many|מה|אילו|איזה|כמה)\b", question)
            and not _VISITOR_INFO.search(question)
            and not any(pattern.search(text) for pattern in (_NEWS_REQUEST, _TOPIC_QUERY))):
        # A question about what remains unresolved can apply to the
        # preceding statements even without quotation marks or numbers.
        return True
    return not _TIMELY.search(question) and len(re.findall(r"\d+(?:[.,]\d+)?", premises)) >= 2


def answer_request(message: str) -> bool:
    """Recognize conversation work independently of whether the web is available."""
    text = unicodedata.normalize("NFKC", message).strip().casefold().replace("’", "'")
    return bool(_supplied_correction(text) or supplied_question(text) or _CREATIVE_OR_EDUCATIONAL.search(text)
                or _SMALL_TALK.fullmatch(text.rstrip("?!.,").strip())
                or _LOCAL_TASK.search(text) and not _PUBLISHED_RATE.search(_QUOTED_CLAUSE.sub(" ", text)))


_SITE_INQUIRY = re.compile(
    r"^(?:(?:please )?(?:check|verify|look up|find) (?:.{0,68} )?(?:website|official site|official page)\b|"
    r"(?:בבקשה )?(?:ת?בדוק|בדקי|ברר|בררי|חפש|חפשי|תמצא|מצא)(?: לי)? "
    r"(?:(?:ברשת|באינטרנט) (?:[א-ת]+ ){0,7})?(?:באתר|בעמוד)(?: הרשמי)? (?:של )?)",
    re.I,
)
_SITE_WORK = re.compile(
    r"\b(?:app|code|this|our|my|your|test|build|fix|edit|change|add|book|order|buy|log ?in|sign ?in|"
    r"[ובל]?(?:האתר|באתר) (?:הזה|שלנו|שלי|שבנית)|[וה]?(?:אפליקציה|קוד|פרויקט|בדיקות|טופס|תקלה|כפתור)|"
    r"[ול]?(?:ת?תקנ[וי]|ת?תקן|בנה|תבנה|הוסף|תוסיף|הוסיפ[וי]|שנה|ערוך|שמור|קנה|הזמן|התחבר|שלח))\b", re.I,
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
    supplied = _CORRECTION.sub("", text)
    # Quoted names remain part of an authorized query. Commands, questions and
    # freshness cues inside those quotes cannot themselves authorize research.
    text = user_intent_text(supplied)
    remainder = _AS_OF.sub("", text)
    cost_lookup = bool(re.match(r"(?:calculate|compute|חשב(?:י)?|תחשב)\b", remainder)
                       and _PUBLISHED_RATE.search(remainder))
    if public_question_private(query) or (_LOCAL_TASK.search(remainder) and not cost_lookup):
        return "local"
    if "://" in supplied:
        # The address itself is enough evidence for questions about its
        # structure. A URL appearing in a question does not imply a page read.
        if _ADDRESS_QUERY.match(text):
            return "local"
        sources = public_source_urls(query)
        # A leading attribution identifies a supplied page, never a search
        # grant. Require a question or request outside the URL and quotations.
        if re.match(_ATTRIBUTION + r"\s+https://", supplied):
            request = re.sub("^" + _ATTRIBUTION, "", text).lstrip(" ,")
            if _INFORMATION_REQUEST.match(request) or re.match(r"(?:מצא[וי]?|ת?חפש[וי]?)\b", request):
                return "current" if sources else "local"
        requests_sources = (not _URL.sub("", query).strip(" ,;") or _SOURCE_REQUEST.search(text)
                            or _INFORMATION_REQUEST.search(text))
        return "current" if sources and requests_sources else "local"
    if len(query) > SEARCH_QUERY_LIMIT and not public_search_text(query):
        return "local"
    if _CREATIVE_OR_EDUCATIONAL.search(remainder) or supplied_question(supplied):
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
