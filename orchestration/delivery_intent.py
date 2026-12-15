"""Recognize software deliverables in the user's instruction, without granting capabilities."""

from dataclasses import dataclass
import re

from execution.protocol import ExecutionError, source_path
from execution.web_builds import requested as web_build_requested
from orchestration.browser_revision_edits import footer_addition
from orchestration.reports import InvalidReport
from orchestration.source_actions import QUOTED_EXAMPLE, standalone_manifest


_REQUEST = re.compile(
    r"^(?:(?:please|can you|could you|i need you to|i want you to|now|go ahead and|בבקשה|אנא|עכשיו)\s+){1,2}",
    re.I,
)
_BUILD = r"^(?:build|create|implement|make|בנה|בני|תבנה|תבני|צור|צרי|תיצור|פתח|פתחי|תפתח)\s+"
_BUILD_DIRECTIVE = re.compile(_BUILD, re.I)
_ARTICLE = r"(?:(?:me|us|a|an|the|new|simple|small|private|לי|את)\s+){0,6}"
_DESCRIPTORS = r"complete|responsive|offline|hebrew|rtl|full[- ]stack|database[- ]backed"
_WEB_MODIFIERS = rf"(?:(?:{_DESCRIPTORS}|standalone|static|[a-z]{{2,24}}-[a-z]{{2,24}})\s+){{0,5}}"
_MANAGED = re.compile(_BUILD + _ARTICLE + rf"(?:(?:{_DESCRIPTORS})\s+){{0,5}}"
                      r"(?:crm|inventory (?:app|tracker)|managed app(?:lication)?|"
                      r"מערכת (?:crm|ל?ניהול (?:לקוחות|מלאי))|"
                      r"(?:אפליקצי(?:ה|ית)|יישום) לניהול ציוד)\b", re.I)
_MANAGED_EDIT = re.compile(
    r"^(?:(?:add|implement)\b[^\n.!?]{1,120}\b(?:to|in|for) (?:the|my|our) (?:existing |managed )?"
    r"(?:app|application|crm)|(?:הוסף|הוסיפי)\b[^\n.!?]{1,120}\s+ל(?:אפליקציה|יישום|מערכת crm))\b", re.I,
)
_EXPLICIT_MANAGED_EDIT = re.compile(
    r"\b(?:(?:crm|managed app(?:lication)?)|מערכת crm)\b", re.I,
)
_SOURCE = re.compile(_BUILD + _ARTICLE +
                     r"(?:(?:web|python|node|static|full[- ]stack|flask|javascript)\s+){1,2}"
                     r"app(?:lication)?\b", re.I)
_WEBSITE = re.compile(_BUILD + _ARTICLE + _WEB_MODIFIERS +
                      r"(?:web\s?site|landing page|web\s?page|אתר|דף נחיתה|עמוד אינטרנט)\b", re.I)
# A local demo can name its deliverable in the next sentence. A filename alone
# can also appear in a quote or an explanation and does not select execution.
_ENTRY = (r"(?:create|make|צור|צרי|תיצור)\s+(?:(?:a|an|the|file|קובץ)\s+){0,3}"
          r"(?:`index\.html`|index\.html)(?=$|[\s,;:!?]|\.(?![\w./]))")
_ENTRY_REQUEST = re.compile("^" + _ENTRY, re.I)
_DEMO_REQUEST = re.compile(
    _BUILD + _ARTICLE + r"(?:(?:local |small )?demo|דמו)\b[^.!?:;\n`\"]{0,140}(?:[.!?:;]\s+|\n\s*)"
    r"(?:(?:אל תכתוב לי תוכנית בלבד|do not (?:just )?give me (?:a )?plan):\s+)?"
    + _ENTRY, re.I,
)

_REPO = re.compile(
    r"\b(?:(?:(?:in|inside) )?(?:this|the|my|our|a) (?:(?:multi-file|current|attached) )?(?:repository|repo|codebase)|"
    r"ב(?:תוך )?(?:ה?מאגר(?: הקוד)?|ה?ריפו|ה?קוד)(?: (?:הזה|שלי|שלנו|הפרויקט))?)\b", re.I,
)
_REPO_DECLARATION = re.compile(
    r"^(?:יש ב[^.!?\n:]{2,75} (?:באג|תקלה|כשל)|there is (?:a bug|a defect|a regression) in [^.!?\n:]{2,75})\.\s+",
    re.I,
)
_LEADING_CONTEXT = re.compile(r"^(?:(?:for|in|inside)\s+|[בל](?=\w))[^,\n.!?;:\"" r"“”>`]{1,80},\s*", re.I)
_REPOSITORY_EDIT = re.compile(
    r"^(?:(?:find and |מצא ו)?(?:fix|repair|תקן|תקני|תתקן|תתקני)|refactor|update|implement|modify|edit|change|extend|עדכן|שנה|ערוך|ממש)\s+",
    re.I,
)
_EDIT = re.compile(r"^(?:add|remove|rename|change|update|replace|fix|extend|"
                   r"הוסף|הוסיפי|תוסיף|תוסיפי|שנה|שני|תשנה|הסר|עדכן|תקן|החלף)\s+", re.I)
_PROJECT_TARGET = re.compile(
    r"\b(?:fields?|columns?|forms?|buttons?|filters?|functions?|methods?|tests?|modules?|endpoints?|"
    r"components?|pages?|schemas?|interfaces?|files?|classes?|validation|the (?:application|app|website|repo)|"
    r"(?:ה|ל|ב)?(?:שדה|שדות|עמודה|כפתור|טופס|טבלה|מסנן|סינון|פונקציה|בדיקה|בדיקות|רכיב|עמוד|קובץ|יישום|אפליקציה|אתר))\b",
    re.I,
)
_UNSCOPED_REPAIR = re.compile(
    r"^(?:fix|repair) (?:a |the )?(?:bug|regression|defect|failing test)\b|"
    r"^(?:תקן|תקני|תתקן|תתקני) (?:את )?(?:ה?באג|ה?תקלה|הבדיקה שנכשלה)\b", re.I,
)
_REFERENCES_DELIVERY = re.compile(
    r"(?:continue(?: (?:the work|working on it))?|(?:fix|repair|update|polish) (?:it|this|that)|"
    r"(?:make|render) (?:it|this|that) (?:more professional|clearer|better)|"
    r"(?:ת?משיך|תמשיכי|המשך|המשיכי)(?: (?:בעבודה|עם זה))?|"
    r"(?:ת?תקן|ת?תקני|שפר|שפרי|תשפר|תשפרי) את זה|"
    r"(?:תעשה|תעשי|הפוך|הפכי) (?:אותו|אותה|את זה) (?:יותר מקצועי(?:ת)?|למקצועי(?:ת)? יותר))",
    re.I,
)
_ADVICE = re.compile(
    r"\b(?:(?:do not|don't|never) (?:build|implement|modify|edit)|"
    r"(?:plan|explanation|advice|example) only|without (?:building|changing|editing|writing|creating)|"
    r"(?:website|app(?:lication)?|crm) (?:design brief|plan|tutorial|outline)|"
    r"(?:רק|בלבד) (?:הסבר|תכנון|דוגמה)|(?:הסבר|תכנון|דוגמה) בלבד|"
    r"(?:בלי|ללא) (?:מימוש|שינוי|שינויים|כתיבת קוד|עריכה)|"
    r"אל תתחיל(?:י)? (?:לבנות|לממש|לערוך)|"
    r"(?:do not|don't|never) (?:create|write|edit|modify) (?:any |the |a )?(?:files?|index\.html)|"
    r"(?:אל|לא) (?:תיצור|תצרי|תכתוב|תכתבי|תשנה|תשני|תערוך|תערכי|תבנה|תבני|תתקן|תתקני)"
    r"(?:\s+(?:שום |את )?(?:ה?קובץ|ה?קבצים|index\.html|ה?אתר|ה?קוד)|\s*$))\b", re.I,
)
# Only complete preservation clauses with known objects can exempt a local
# prohibition. Mask quotes with a sentinel so two separated objects cannot join.
_TESTS = (r"(?:(?:(?:the|any|all|original|existing|current|protected) ){0,3}(?:test suite|tests?)"
          r"|(?:את )?ה?(?:בדיקות(?: ה?(?:קיימות|מקוריות))?|בדיקה(?: ה?(?:קיימת|מקורית))?))")
_RUN_TESTS = rf"\b(?:(?:re-?)?run|execute|ו?(?:הרץ|הריצי|תריץ|תריצי)) (?:first |תחילה )?{_TESTS}\b"
_TIMING = (r"(?:before(?: and after)?(?: (?:(?:the|your) )?(?:fix|change|edit|repair|patch|changes|editing))?"
           r"|לפני(?: ואחרי)?(?: ה?(?:תיקון|שינוי|עריכה))?(?: ואחר(?:יו|יה))?)")
_BASELINE = re.compile(
    rf"{_RUN_TESTS} (?:{_TIMING}|first|תחילה)\b|\b(?:first|תחילה),? {_RUN_TESTS}"
    rf"|\b(?:run|execute|הרץ|הריצי) (?:first|תחילה) {_TESTS}\b", re.I,
)
_CHECK_THEN_EDIT = re.compile(
    rf"^{_RUN_TESTS}(?: first| תחילה)?(?:[.,;] +(?:then |and |ואז )?| (?:and |then |ו))", re.I,
)
_NEGATIVE = (r"(?:(?:do not|don't|never) (?:modify|edit|change)|without (?:changing|editing|modifying)"
             r"|ו?אל (?:תשנה|תשני|תערוך|תערכי)|(?:בלי|ללא) (?:לשנות|לערוך))")
_KEEP = r"(?:keep|leave|ו?(?:השאר|השאירי|הותר))"
_UNCHANGED = r"(?:unchanged|intact|(?:בלי|ללא) שינוי(?:ים)?)"
_END = r"(?=[ \t]*(?:$|\n|[.!?;](?:\s|$)))"
# A single grammatical subject in the immediately preceding clause can
# supply a referent. Lists, quoted text and intervening directives cannot.
_TEST_SUBJECT = (rf"(?:^|[.!?;]\s+){_TESTS} "
                 r"(?:(?:are |is )?(?:already )?(?:included|present|available|ready|passing|exist)"
                 r"|(?:כבר )?(?:קיימות|מוכנות|עוברות|כלולות))")
_TEST_REFERENCE = re.compile(
    rf"(?:{_RUN_TESTS}(?: {_TIMING})?|{_TEST_SUBJECT})[,.;]? +(?:and )?"
    rf"(?:{_KEEP} (?:them|אותן) {_UNCHANGED}|{_NEGATIVE} (?:them|אותן)){_END}", re.I,
)
_LITERAL_FILE = r"[\w/-][\w./-]{0,171}\.[a-z0-9]{1,7}"
_FILE_JOIN = r"(?:, (?:and )?| and | ואת )"
_FILE_LIST = rf"{_LITERAL_FILE}(?:{_FILE_JOIN}{_LITERAL_FILE}){{0,23}}"
_OBJECT = rf"(?:{_TESTS}|(?:את )?{_FILE_LIST})"
_PRESERVE = re.compile(
    rf"(?:,? and )?\b(?:(?:{_NEGATIVE}|preserve|ו?שמור על) (?P<negative>{_OBJECT})|{_KEEP} "
    rf"(?:(?P<default>את [\w -]{{1,80}} כברירת מחדל) ו)?(?P<keep>{_OBJECT}) {_UNCHANGED}){_END}", re.I,
)
_ONLY = r"(?:(?:edit|change|modify|update) only |(?:שנה|עדכן|ערוך) רק (?:את )?)"
# A second, complete check instruction can terminate the list. An arbitrary
# conjunction might name another file, so keep it unresolved.
_FILE_LIMIT = re.compile(rf"\b{_ONLY}(?P<paths>{_FILE_LIST})(?:{_END}|(?=,? (?:and )?{_RUN_TESTS}{_END}))", re.I)
_UNRESOLVED = re.compile(
    rf"\b{_ONLY}|\b{_KEEP} (?=[^!?;\n]{{1,200}} {_UNCHANGED}\b)"
    rf"(?:…|{_LITERAL_FILE}|(?:the |all |any ){{0,2}}(?:them|it|אותן|אותם|files?|code|project|repo(?:sitory)?|tests?|everything(?! else))\b)"
    r"|\b(?:read[- ]only|discussion only|"
    r"no (?:code |file )?(?:edits|changes)|do not make (?:any )?changes|לקריאה בלבד|"
    r"(?:do not|don't|never) (?:run|execute)|אל (?:תריץ|תריצי))\b", re.I,
)
# Negated return values describe function behavior, not permission to mutate.
# Every other unclassified prohibition remains a veto on a scoped edit.
_OTHER_BAN = re.compile(r"\b(?:never|do not|don't|without|אל|בלי|ללא|לא)\b"
                        r"(?! (?:return|returning|להחזיר|תחזיר|מחזיר[ה]?)\b)", re.I)


@dataclass(frozen=True, slots=True)
class RepositoryConstraints:
    only: tuple[str, ...]
    preserve: frozenset[str]
    baseline: bool
    scoped: bool
    blocked: bool


def repository_constraints(prompt):
    """Resolve current user instructions only. File lists never grant access."""
    text = _QUOTES.sub("…", prompt.lstrip().replace("’", "'"))
    remaining, references = _TEST_REFERENCE.subn(" ", text)
    preserve = set()

    def keep(match):
        target = match["negative"] or match["keep"]
        if not re.fullmatch(_TESTS, target, re.I):
            preserve.update(re.split(_FILE_JOIN, target.removeprefix("את ").casefold()))
        return match["default"] or " "

    remaining, protections = _PRESERVE.subn(keep, remaining)
    limits = _FILE_LIMIT.findall(remaining)
    only = tuple(re.split(_FILE_JOIN, limits[0], flags=re.I)) if limits else ()
    scoped = bool(only or references or protections)
    remaining = _FILE_LIMIT.sub(" ", remaining)
    folded = {path.casefold() for path in only}
    blocked = bool(len(limits) > 1 or len(folded) != len(only) or folded & preserve
                   or _ADVICE.search(remaining) or _NO_MUTATION.search(remaining)
                   or _UNRESOLVED.search(remaining) or scoped and _OTHER_BAN.search(remaining))
    try:
        for path in (*only, *preserve):
            source_path(path)
    except ExecutionError:
        blocked = True
    return RepositoryConstraints(only, frozenset(preserve), bool(_BASELINE.search(text) or _CHECK_THEN_EDIT.match(text)),
                                 scoped, blocked)


def restricted_edit_path(prompt):
    constraints = repository_constraints(prompt)
    return constraints.only[0] if not constraints.blocked and len(constraints.only) == 1 else None


_DISCUSSION = re.compile(
    r"^(?:how (?:can|do|should|would|to)|explain|summari[sz]e|give me advice|review this quote|"
    r"איך|הסבר|הסבירי|תסביר|סכם|סכמי|תן לי עצה)(?:\s|:|$)", re.I,
)
_ACKNOWLEDGE_FUTURE = re.compile(
    r"\b(?:for future reference|for (?:a|the) (?:future|next) (?:update|revision)|for later)\b"
    r"[^.!?\n]*(?:[.!?]\s+|\n\s*)(?:please\s+)?(?:just\s+)?"
    r"acknowledge(?:\s+\w+){0,5}[.!]?\s*$",
    re.I,
)
# A request for a receipt alone does not authorize executing the work
# described in a note, even in a conversation with an active project.
_ACKNOWLEDGE_ONLY = re.compile(
    r"(?:^|[.!?;:,\n]|\bbut\b|\bאבל\b)\s*(?:(?:for now|now|כרגע|בינתיים|כעת)[,\s]+)?(?:please |אנא |בבקשה )?"
    r"(?:(?:only|just) (?:acknowledge|confirm receipt|confirm you (?:got|received|understood))"
    r"(?:\s+(?!and\b|then\b)\w+){0,5}(?:,? and wait)?"
    r"|רק (?:ת?אשר(?:י)?|אשרו|אישור קבלה)(?:\s+(?!ו\w)\w+){0,5}(?:,? והמת[ןי])?)[.!]?\s*$", re.I,
)
_QUOTES = re.compile(QUOTED_EXAMPLE.pattern + r"|`[^`\n]+`|(?<!\w)'[^'\n]+'(?!\w)", re.M)
_TEXT_ONLY = re.compile(
    r"^(?:show|give|send) (?:me |us )?(?:an? )?(?:code |python |javascript )?(?:example|snippet)\b|"
    r"^(?:תן|תני|תראה|תראי|הראה|הראי)(?: לי)? (?:דוגמה|דוגמא|קטע קוד)\b|"
    r"^(?:what (?:is|are|was|were)|מה (?:זה|הם|הן|היה|הייתה|היו))(?:\s|$)", re.I,
)
_SHORT_CREATIVE_REPLY = re.compile(
    r"(?:write|compose|tell) (?:me |us )?(?:(?:a|an) )?(?:short |brief )?"
    r"(?:greeting|poem|haiku|joke|story|toast|birthday wish)|"
    r"(?:ת?כתוב|כתבי|ת?ספר|ספרי|ת?מציא|המציאי)(?: לי)? "
    r"(?:ברכה|שיר|בדיחה|סיפור)(?: קצר[ה]?)?", re.I,
)
_CHECK_REQUEST = re.compile(
    r"^(?:(?:run|rerun|re-run|execute) (?:all |(?:the|existing|current) ){0,3}(?:tests|checks|test suite)|"
    r"(?:verify|test) (?:this|the|my|our) (?:app|website|repository|code|project)|"
    r"(?:הרץ|הריצי|תריץ|תריצי|ת?בדוק|בדקי)(?: שוב)?(?: את)? "
    r"(?:הבדיקות|היישום|האפליקציה|האתר|הקוד|הפרויקט))(?:\s|$|[.,!?])", re.I,
)
_NO_MUTATION = re.compile(
    r"\b(?:(?:don't|do not|never) (?:modify|edit|change|write|fix|repair)|"
    r"without (?:modifying|editing|changing|writing|fixing|repairing))\b|"
    r"(?:בלי|ללא) (?:שינוי|שינויים|עריכ[הת]|תיקון|לערוך|לשנות|לתקן)|"
    r"אל (?:תשנ[הי]|תערו[ךכ]|תתקנ[יי])", re.I,
)
_INLINE_CODE_REQUEST = re.compile(
    r"^(?:write|show|give|כתוב|תכתוב|הראה)\b[^.?!\n]{0,100}\b(?:function|method|snippet|פונקציה|קטע קוד)\b", re.I,
)
_CODE_BLOCK_REPLY = re.compile(r"\b(?:code block|בלוק קוד|בלוק של קוד)\b", re.I)
_CODE_DELIVERY_SCOPE = re.compile(
    r"\b(?:files?|repo(?:sitory)?|workspace|deliver|download|artifact|zip|קובץ|קבצים|ריפו|מאגר|תוצר)\b"
    r"|\b[\w-]+\.(?:[cm]?js|tsx?|jsx|py|html|css)\b", re.I,
)
# These hints affect the error shown when semantic routing is unavailable.
_SOFTWARE_SURFACE = re.compile(
    r"\b(?:app(?:s?|lications?)|web\w*|code\w*|script\w*|software|program\w*|system\w*|"
    r"game\w*|tool\w*|automat\w*|files?|folder\w*|repo(?:s|sitory|sitories)?|test\w*|bug\w*|"
    r"dashboard\w*|forms?|button\w*|interface\w*|feature\w*|tracker\w*|interactive|browser|"
    r"python|javascript|html|sql|cli|api|crm|inventory)\b|"
    r"(?<!\w)[ובכלמשה]{0,4}(?:אתר|אפליקצי[הת]|יישום|מערכ[תו]|תוכנ[הת]|קוד|סקריפט|משחק|"
    r"קובץ|קבצים|כלי|תיקי[יה]|אוטומצי[הת]|ריפו|בדיק[תהו]|תקלו?[הת]|באג|טופס|כפתור|לוח בקרה|ממשק|מלאי)",
    re.I,
)
_CAPABILITY_QUESTION = re.compile(
    r"^(?:what (?:can|is) (?:relay|you) (?:build|do|able to (?:do|build))|"
    r"(?:can|could) (?:relay|you) (?:build|create|run|test|deliver) (?:a |an )?"
    r"(?:site|website|app(?:lication)?|software|programs?|systems?|websites?|applications?)|"
    r"(?:what (?:are|is) (?:your|relay's) (?:capabilities|abilities))|"
    r"(?:מה (?:אתה|את|ריליי|relay) (?:יכול|יכולה) (?:לעשות|לבנות|ליצור))|"
    r"(?:מה (?:הן )?היכולות (?:שלך|של (?:relay|ריליי)))|"
    r"(?:(?:האם )?(?:אתה|את|ריליי|relay) (?:יכול|יכולה|מסוגל|מסוגלת) "
    r"(?:לבנות|ליצור|להריץ|לבדוק) (?:אתר(?:ים)?|אפליקצי[הת]|אפליקציות|מערכת|מערכות|תוכנה|תוכנות)))"
    r"[\s?.!]*$", re.I,
)
_EXPLICIT_CAPABILITY_ONLY = re.compile(
    r"(?:(?:before i (?:send|share|give you) (?:a|my|the) (?:brief|request|specification)),\s*)?"
    r"(?:can|could) (?:you|relay) (?:build|create|run|test|check|verify|deliver) [^.!?\n]{1,220}\?\s*"
    r"(?:i am|i'm|i’m) (?:only asking|asking) about (?:your |the )?(?:current )?"
    r"capabilities(?: only)?[.!]?\s*", re.I,
)
_WORK_REQUEST = re.compile(
    r"^(?:(?:i (?:would like|could use|want|need)|we (?:want|need)|could we|let's)\b|"
    r"(?:build|make|create|write|set up|ship|develop|implement|run|re-run|test|verify|fix|change|add|remove|try)\b|"
    r"(?:אני (?:רוצה|צריך|צריכה|מחפש|מחפשת)|צרי(?:ך|כה)|בוא(?:י)?|אשמח|אפשר|"
    r"ת?(?:בנה|בני|יצור|צרי|צור|פתח|כין|כתוב|תקן|וסיף|ריץ|בדוק|בדקי|שנה|סדר|עשה|עשי))\b)", re.I,
)
_FACT_QUESTION = re.compile(
    r"(?:what|which|who|when|where|מה|מהו|מהי|מהם|מהן|מי|מתי|איפה|היכן)\s+[^?!\r\n.;:]{2,100}\?", re.I,
)
_FACT_REPLY = re.compile(
    r"(?:answer|reply)(?:\s+only)?(?:\s+in (?:one (?:word|sentence)|(?:hebrew|english))){1,2}"
    r"|(?:ענה|עני|השב|השיבי)(?:\s+רק)?(?:\s+(?:במשפט אחד|במילה אחת|בעברית|באנגלית)){1,2}", re.I,
)
_FACT_ACTION = re.compile(
    r"\b(?:can|could|would|should|need|want|build|create|deliver|change|fix|run|test|find|send|"
    r"אתה|צריך|צריכה|רוצה|יכול|יכולה|אפשר|תוכל|תוכלי|נדרש|לבנות|ליצור|לתקן|להריץ|לבדוק|לשלוח)\b", re.I,
)
_TEXT_REFERENCE = re.compile(
    r"(?:give|tell|show|return) (?:me )?(?:the )?"
    r"(?:(?:original|previous|full|entire|first|last|second|same) )+"
    r"(?:name|words?|text|sentence|phrase|title|answer)\b[^.?!;:\r\n]{0,90}"
    r"|(?:תן|תני|החזר|החזירי|תגיד|תגידי)(?: לי)? (?:את )?"
    r"(?:השם|המילה|הטקסט|המשפט|הכותרת|התשובה) (?:המקורי[ת]?|הקודמ[ת]?|הראשונ[הת]|המלא[ה]?)"
    r"\b[^.?!;:\r\n]{0,90}", re.I,
)


@dataclass(frozen=True, slots=True)
class DeliveryIntent:
    mode: str = "auto"
    discussion: bool = False
    repository_scope_needed: bool = False
    follows_project_work: bool = False
    explicit_managed_edit: bool = False
    reference_only: bool = False
    artifact_scope_needed: bool = False
    confirm_scoped_edit: bool = False


def _directive(prompt):
    """Separate one bounded contextual phrase from the user's leading directive."""
    text = _REQUEST.sub("", prompt)
    preface = _LEADING_CONTEXT.match(text) or _REPO_DECLARATION.match(text)
    if preface:
        return _REQUEST.sub("", text[preface.end():]), bool(_REPO.search(preface[0]))
    return text, False


def requested_source_inventory(text):
    """A valid closed list is strong evidence of a source deliverable."""
    try:
        return bool(standalone_manifest(text)[0])
    except (ExecutionError, InvalidReport):
        return False


def delivery_intent(prompt, *, mode="auto", check_workspace=False):
    text = prompt.lstrip().replace("’", "'")
    directive, repository = _directive(text)
    unquoted = _QUOTES.sub(lambda match: " " * len(match[0]), text)
    line = re.split(r"[.?!:;\n]", directive, maxsplit=1)[0]
    instruction = _QUOTES.sub("…", directive)
    if first := _CHECK_THEN_EDIT.match(instruction):
        instruction = _REQUEST.sub("", instruction[first.end():])
    sentences = re.split(r"\.(?=\s|$)", instruction)
    edit_directive = _REPOSITORY_EDIT.match(sentences[0])
    repository_edit = edit_directive and (repository or _REPO.search(sentences[0]))
    future_note = _ACKNOWLEDGE_FUTURE.search(unquoted)
    acknowledge_later = future_note and (_EDIT.match(directive) is None
        and not any(_BUILD_DIRECTIVE.match(clause) or _EDIT.match(clause)
                    for sentence in re.split(r"[.!?;\n]+", unquoted[:future_note.start()])
                    if (clause := _REQUEST.sub("", sentence.strip()))))
    if (text.startswith(('>', '"', "'", '“', '‘', '```', '~~~')) or _DISCUSSION.match(directive)
            or _TEXT_ONLY.match(directive) or acknowledge_later or _ACKNOWLEDGE_ONLY.search(unquoted)
            or _SHORT_CREATIVE_REPLY.fullmatch(directive.strip().rstrip(".!?"))):
        return DeliveryIntent(discussion=True)
    # The task may start with a repository, symptoms and expected behavior.
    # Only a separate imperative can authorize editing. Stop at a different
    # request, a question or an example instead of mining it for commands.
    constraints = repository_constraints(text)
    # Only a caller that separately checks the project can resolve a missing
    # repository noun. A file limit alone is never an instruction to edit.
    scoped_target = (check_workspace and mode == "auto" and bool(constraints.only) and not constraints.blocked
                     and not (repository or _REPO.search(sentences[0])) and "?" not in instruction)
    confirm_edit = False
    if scoped_target and edit_directive and not re.match(_ONLY, sentences[0], re.I):
        repository_edit = True
        # A preface may qualify the apparent imperative as hypothetical
        # or future work. Classify the complete request in that case.
        confirm_edit = directive != _REQUEST.sub("", text)
    if not repository_edit and (scoped_target or repository or _REPO.search(sentences[0])):
        for index, sentence in enumerate(sentences):
            clause = _REQUEST.sub("", sentence.strip())
            if (not clause or _DISCUSSION.match(clause) or _TEXT_ONLY.match(clause)
                    or _ACKNOWLEDGE_ONLY.search(clause) or _BUILD_DIRECTIVE.match(clause)
                    or re.search(r"[?>\n]|^(?:plan|outline|תכנן|תכנני)\b", clause, re.I)):
                break
            if index and _REPOSITORY_EDIT.match(clause) and not re.match(_ONLY, clause, re.I):
                repository_edit = True
                confirm_edit = scoped_target
                break
            if ":" in clause:
                break
    if constraints.scoped:
        if (constraints.blocked or mode not in {"auto", "repository"}
                or not (repository_edit or mode == "repository" and edit_directive)
                or _MANAGED_EDIT.match(directive)
                or _BUILD_DIRECTIVE.match(directive) and not (repository_edit and constraints.only)):
            return DeliveryIntent(discussion=True)
        if confirm_edit:
            # A later imperative in an unscoped narrative could be an
            # illustration. Require the semantic decision as well.
            return DeliveryIntent(confirm_scoped_edit=True)
        return DeliveryIntent(mode="repository")
    if constraints.blocked:
        return DeliveryIntent(discussion=True)
    if _BUILD_DIRECTIVE.match(directive) and web_build_requested(instruction) and not repository_edit:
        return DeliveryIntent(mode="engineering")
    if _MANAGED_EDIT.match(directive):
        return DeliveryIntent(mode="application", follows_project_work=True,
                              explicit_managed_edit=bool(_EXPLICIT_MANAGED_EDIT.search(directive)))
    if _BUILD_DIRECTIVE.match(directive) and requested_source_inventory(directive):
        return DeliveryIntent(mode="engineering")
    if _MANAGED.match(directive):
        return DeliveryIntent(mode="application")
    if (_WEBSITE.match(directive) or _SOURCE.match(directive) or _ENTRY_REQUEST.match(directive)
            or _DEMO_REQUEST.match(directive)):
        return DeliveryIntent(mode="engineering")
    if repository_edit:
        return DeliveryIntent(mode="repository")
    if footer_addition(text):
        return DeliveryIntent(follows_project_work=True, artifact_scope_needed=True)
    if _INLINE_CODE_REQUEST.match(line) and not repository:
        explicit = _QUOTES.sub("", directive)
        if _CODE_BLOCK_REPLY.search(explicit) and not _CODE_DELIVERY_SCOPE.search(directive):
            return DeliveryIntent(discussion=True)
    needs_scope = bool(_UNSCOPED_REPAIR.match(line))
    references_delivery = bool(_REFERENCES_DELIVERY.fullmatch(directive.strip().rstrip(".!?")))
    return DeliveryIntent(repository_scope_needed=needs_scope,
                          reference_only=references_delivery,
                          follows_project_work=bool(references_delivery or
                                                    _EDIT.match(line) and (_PROJECT_TARGET.search(line) or needs_scope)))


def delivery_mode(mode, prompt):
    return delivery_intent(prompt).mode if mode == "auto" else mode


_GITHUB_STATUS = re.compile(
    r"(?:(?:האם\s+)?(?:(?:אתה|את|ריליי|relay)\s+מחובר(?:ת)?\s+ל|יש\s+לך\s+(?:גישה|חיבור)\s+ל)"
    r"[-־\s]*(?:github|גיט\s*הא?ב|גיטאב)|"
    r"(?:(?:are you|is relay) connected to|(?:do you|does relay) have access to) github)[?.!]*",
    re.I,
)


def github_status_question(prompt: str) -> bool:
    return bool(_GITHUB_STATUS.fullmatch(" ".join(prompt.split())))


def capability_question(prompt: str) -> bool:
    text = prompt.strip().replace("’", "'")
    return bool(github_status_question(text) or _CAPABILITY_QUESTION.fullmatch(text)
                or _EXPLICIT_CAPABILITY_ONLY.fullmatch(text))


def explicitly_read_only_check(prompt: str) -> bool:
    """An instruction to run an existing check with an explicit ban on changes."""
    text = _QUOTES.sub("", prompt.lstrip().replace("’", "'"))
    directive, _ = _directive(text)
    return bool(_CHECK_REQUEST.match(directive) and _NO_MUTATION.search(text)
                and not (_ACKNOWLEDGE_ONLY.search(text) or _ACKNOWLEDGE_FUTURE.search(text)))


def short_factual_question(prompt: str) -> bool:
    """Skip software classification for a single bounded fact question and answer format."""
    question, marker, suffix = prompt.strip().partition("?")
    return bool(marker and _FACT_QUESTION.fullmatch(question + marker)
                and (not suffix.strip() or _FACT_REPLY.fullmatch(suffix.strip().removesuffix(".")))
                and not (_SOFTWARE_SURFACE.search(question) or _FACT_ACTION.search(question)))


def conversation_text_reference(prompt: str) -> bool:
    """Recognize an explicit reference to a previous textual answer or value."""
    text = _REQUEST.sub("", prompt.strip()).rstrip(".!?")
    return bool(_TEXT_REFERENCE.fullmatch(text) and not (_SOFTWARE_SURFACE.search(text) or _FACT_ACTION.search(text)))


def likely_delivery_request(prompt: str, *, current_artifact: bool) -> bool:
    """Distinguish blocking routing failures from best-effort fallback for ordinary chat."""
    directive, _ = _directive(_QUOTES.sub("", prompt.lstrip().replace("’", "'")))
    software = bool(_SOFTWARE_SURFACE.search(directive))
    action = bool(_WORK_REQUEST.match(directive))
    return action and (software or current_artifact)


def work_directive(prompt: str, *, current_artifact: bool) -> bool:
    """Check all clauses before treating a question or calculation as answer-only."""
    for clause in re.split(r"[.!?;:\n]+", _QUOTES.sub("", prompt)):
        directive, _ = _directive(clause.strip().replace("’", "'"))
        if (_BUILD_DIRECTIVE.match(directive) or likely_delivery_request(clause, current_artifact=current_artifact)
                or _EDIT.match(directive) and (current_artifact or _PROJECT_TARGET.search(directive))):
            return True
    return False
