"""Recognize software deliverables in the user's instruction, without granting capabilities."""

from dataclasses import dataclass
import re

from execution import request_examples, web_builds
from execution.protocol import ExecutionError, source_path
from execution.repository_edits import eligible_source_path, is_public_test_path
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

_REPO_EN = r"(?:this|the|my|our|a) (?:(?:multi-file|current|attached) )?(?:repository|repo|codebase)"
_REPO_HE = r"ב(?:תוך )?(?:ה?מאגר(?: הקוד)?|ה?ריפו|ה?קוד)(?: (?:הזה|שלי|שלנו|הפרויקט))?"
_REPO = re.compile(rf"\b(?:(?:(?:in|inside) )?{_REPO_EN}|{_REPO_HE})\b", re.I)
_REPO_DECLARATION = re.compile(
    r"^(?:יש ב[^.!?\n:]{2,75} (?:באג|תקלה|כשל)|there is (?:a bug|a defect|a regression) in [^.!?\n:]{2,75})\.\s+",
    re.I,
)
_LEADING_CONTEXT = re.compile(r"^(?:(?:for|in|inside)\s+|[בל](?=\w))[^,\n.!?;:\"" r"“”>`]{1,80},\s*", re.I)
_REPOSITORY_EDIT = re.compile(
    r"^(?:(?:find and |מצא ו)?(?:fix|repair|תקן|תקני|תתקן|תתקני)|refactor|update|implement|modify|edit|change|extend|עדכן|שנה|ערוך|ממש)\s+",
    re.I,
)
# A short tool or mode qualifier can precede an imperative. It never
# authorizes execution. Only consider it under a separate file limit,
# with a verified workspace and a semantic decision on the whole request.
_TOOL_PREFIX = re.compile(r"^(?:use [\w+-]{1,32} to |using [\w+-]{1,32},? |במצב [\w+-]{1,32},? )", re.I)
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
# A definite reference needs a delivered source in this conversation.
# Bound both the noun phrase and its end so prose about an app is not an edit.
_SAME_ARTIFACT = re.compile(
    r"^(?:(?:modify|extend|change|update|edit|fix|improve) (?:the|this|that) same "
    r"(?:(?!(?:of|for|on|in|about|by|with|from|to|into|and|or|the|an?)\b)[\w/+-]{1,32} ){0,4}"
    r"(?:app(?:lication)?|web ?site|site|dashboard|web ?page)"
    r"(?=$|[.,!;:\n]| (?:and|with|by|so|to|without|keeping)\b)"
    r"|(?:ערוך|ערכי|עדכן|עדכני|שנה|שני|הרחב|הרחיבי|תקן|תקני|שפר|שפרי) (?:את )?"
    r"(?:אותו (?:אתר|יישום|עמוד|דף)|אותה אפליקציה)"
    r"(?=$|[.,!;:\n]| (?:עם|בלי|ללא|כך|ו(?:הוסף|הוסיפי|שמור|שמרי|שנה|שני))\b))", re.I,
)
# A UI action can leave a displayed value unchanged. Require the trigger,
# the state object and its boundary in one clause of a definite page edit.
_UI_TRIGGER = re.compile(
    r"\b(?:(?:on|after|with|for) (?:each |every |a )?(?:click|input|toggle|keystroke|tap|selection|change)"
    r"|(?:בכל |לאחר |עם ה?)(?:לחיצה|הקלדה|בחירה|נגיעה|שינוי))\b", re.I,
)
_STABLE_VALUE = re.compile(
    r"\b(?:without changing (?:the )?(?:(?:selected|current|visible|displayed|original|row|column|item|"
    r"record|entry|image|photo|tab|sort) )?(?:count|score|value|order|selection|position|total)"
    r"|(?:בלי|ללא) לשנות (?:את )?ה?(?:מיקום|בחירה|ערך|ניקוד|סכום|סדר|מספר)"
    r"(?: ה?(?:נוכחי|נבחר|מוצג|פריטים|רשומות|שורות|עמודות|תמונות|מקומות|אפשרויות))?)"
    r"(?=[ \t]*(?:$|\n|[.!;](?:\s|$)|, and (?:keep|show|display|update) the \w+\b))", re.I,
)
_WEB_PRODUCT = re.compile(
    _BUILD + _ARTICLE + _WEB_MODIFIERS +
    r"(?:(?:react(?:\.js)?|vite|typescript|tsx?|js)(?:\s*[/+]\s*|\s+)){0,5}"
    r"(?:(?!(?:a|an|the|of|for|about|with|using|without|not|no|instead|but|except|and|or|to|on|in|"
    r"as|from|than|if|later|only|before|after|versus|vs)\b)[a-z-]{2,32} ){0,3}"
    r"(?:app(?:lication)?|web ?(?:site|page)|site|dashboard|אתר|אפליקציה|יישום)"
    r"(?=$|[,.?!;:\n]| (?:for|with|in|that|using|to|on)\b| [בלעם])", re.I,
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
_TESTS_RE = re.compile(rf"\b{_TESTS}\b", re.I)
_RUN_TESTS = rf"\b(?:(?:re-?)?run|execute|ו?(?:הרץ|הריצי|תריץ|תריצי)) (?:first |תחילה )?{_TESTS}\b"
_TIMING = (r"(?:before(?: and after)?(?: (?:(?:the|your) )?(?:fix|change|edit|repair|patch|changes|editing))?"
           r"|לפני(?: ואחרי)?(?: ה?(?:תיקון|שינוי|עריכה))?(?: ואחר(?:יו|יה))?)")
_BASELINE = re.compile(
    rf"{_RUN_TESTS} (?:{_TIMING}|first|תחילה)\b|\b(?:first|תחילה),? {_RUN_TESTS}"
    rf"|\b(?:run|execute|הרץ|הריצי) (?:first|תחילה) {_TESTS}\b", re.I,
)
_CHECK_THEN_EDIT = re.compile(
    rf"^{_RUN_TESTS}(?P<workspace> (?:(?:in|inside|on) (?!a ){_REPO_EN}|{_REPO_HE}))?"
    rf"(?: (?:first|תחילה|{_TIMING}))?(?:[.,;] +(?:then |and |ואז )?| (?:and |then |ואז |ו))", re.I,
)
_NEGATIVE = (r"(?:(?:do not|don't|never) (?:modify|edit|change)|without (?:changing|editing|modifying)"
             r"|ו?אל (?:תשנה|תשני|תערוך|תערכי)|(?:בלי|ללא) (?:לשנות|לערוך))")
_KEEP = r"(?:keep|leave|ו?(?:השאר|השאירי|הותר))"
_UNCHANGED = r"(?:unchanged|intact|(?:בלי|ללא) שינוי(?:ים)?)"
_FILE_UNCHANGED = rf"(?:{_UNCHANGED}|as[ -]is|alone|untouched)"
_END = r"(?=[ \t]*(?:$|\n|[.!?;](?:\s|$)))"
# A preservation clause about data content is a constraint on the change,
# not a veto on the change. Recognize complete clauses with a bounded
# data object so a data condition can be carried into the edit decision.
# The separator is punctuation or a single space before the constraint; a
# bounded gap keeps the pattern linear and never crosses a sentence end.
_DATA_OBJECT = (r"(?:data|records?|entries?|rows?|database|db|content|items?)"
                r"(?: ה?(?:קיימ(?:ים|ות)?|שלו|שלה|שלנו|מאגר|המאגר)?)?"
                r"|נתונים(?: הקיימ(?:ים|ות)?)?")
_DATA_EN = (r"(?:(?<![.!?])[,;]\s+|\.\s+|\s)(?:(?:and|but|yet|although|though|even though)\s+)?"
            r"(?:do not|don't|never|without)\s*"
            r"(?:[a-z ]{0,40}?(?:change|modify|edit|touch|alter|delete|remove|replace|overwrite|update)[a-z ]{0,40}?)?"
            r"(?:(?:any|all|the|some|my|our|your|existing|current|original|already existing|"
            r"preexisting|stored|saved|previous|real|live|changing|editing|modifying|touching|altering|deleting|removing) ){0,3}"
            r"(?:" + _DATA_OBJECT + r")" + _END)
_DATA_HE = (r"(?:(?<![.!?])[,;]\s+|\.\s+|\s)(?:(?:אבל|וגם)\s+)?"
            r"(?:בלי|ללא|אל)\s+(?:לשנות|לערוך|לגעת|למחוק|לחדל|תשנה|תשני|תערוך|תערכי|תתקן|תתקני|תיגע|תמחק|תחדל)"
            r"[^.!?\n]{0,20}?(?:את\s+)?(?:" + _DATA_OBJECT + r")" + _END)
_DATA_CONSTRAINT = re.compile(rf"(?:{_DATA_EN})|(?:{_DATA_HE})", re.I)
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
    rf"(?:,? and )?\b(?:(?:{_NEGATIVE}|(?:do not|don't|never) (?:touch|alter)|preserve|ו?שמור על) "
    rf"(?P<negative>{_OBJECT})|{_KEEP} "
    rf"(?:(?P<default>את [\w -]{{1,80}} כברירת מחדל) ו)?(?P<keep>{_OBJECT}) "
    rf"{_FILE_UNCHANGED}){_END}", re.I,
)
# A single prohibition can cover immutable evidence and named source paths.
# Parse the entire list or leave the restriction intact for the normal veto.
_TEST_ARTIFACT = (rf"(?:{_TESTS}|(?:the )?(?:(?:original|existing|current) )?test files?"
                  r"|ה?קוב(?:ץ|צי) ה?בדיק(?:ה|ות)(?: ה?(?:מקורי|קיים)(?:ים)?)?|בדיקות המקור)")
_PRESERVED_ITEM = rf"(?:{_TEST_ARTIFACT}|(?:the |הקובץ )?(?:{_LITERAL_FILE}|README))"
_ITEM_SEPARATOR = r"(?:, (?:and )?| and | ואת | ועל )"
_PRESERVED_LIST = re.compile(
    rf"(?:^|(?<=[.;!])\s+|(?<=\n)[ \t]*)(?:(?P<keep>{_KEEP})|preserve|ו?(?:שמור|שמרי) על) (?:את )?"
    rf"(?P<items>{_PRESERVED_ITEM}(?:{_ITEM_SEPARATOR}{_PRESERVED_ITEM}){{1,23}})"
    rf"(?(keep) {_FILE_UNCHANGED}|(?: {_FILE_UNCHANGED})?){_END}", re.I,
)
_ONLY = r"(?:(?:edit|change|modify|update) only |(?:שנה|עדכן|ערוך) רק (?:את )?)"
# A complete restriction can narrow a separate edit instruction. It cannot
# establish an edit by itself. Keep partial and qualified objects unresolved.
_EDIT_LIMIT = r"(?:edits?|changes?|modifications?|editing|writes?)"
_BOUND = (rf"(?:(?:limit|restrict|confine) (?:(?:all|the|your) )?{_EDIT_LIMIT} to|"
          rf"{_EDIT_LIMIT} (?:must be|are|is) (?:limited|restricted|confined) to|"
          r"(?:הגבל|הגבילי|צמצם) (?:את )?ה?(?:עריכות|שינויים|תיקונים) ל)")
_PERMITTED = r"(?:מותר|ניתן) ל(?:ערוך|שנות|עדכן|תקן) רק "
_LOCATION = rf"(?:(?:make|apply) )?(?:all )?{_EDIT_LIMIT} (?:in|within|to) "
_LOCATION_LIMIT = re.compile(
    rf"(?:(?<=[.!;])\s+|\n[ \t]*|,? and ){_LOCATION}(?P<paths>{_FILE_LIST}) only{_END}", re.I,
)
_LIMIT_CLAUSE = re.compile(
    rf"(?:(?<=[.!;])\s+|\n[ \t]*)(?:(?:please|you may) )?"
    rf"(?:only (?:edit|change|modify|update|fix|repair|touch) |(?:fix|repair|touch) only |"
    rf"{_BOUND}(?:[־-]|:? +(?:the file )?|קובץ )|ת?תקן רק (?:את |בקובץ )?|{_PERMITTED}(?:את )?)"
    rf"(?P<paths>{_FILE_LIST})(?=[ \t]*(?:$|\n|[.!;](?:\s|$)))", re.I,
)
# A second, complete check instruction can terminate the list. An arbitrary
# conjunction might name another file, so keep it unresolved.
_FILE_LIMIT = re.compile(rf"\b{_ONLY}(?P<paths>{_FILE_LIST})(?:{_END}|(?=,? (?:and )?{_RUN_TESTS}{_END}))", re.I)
# Only a complete, single-function object can impose this narrower scope.
# A descriptive preface still needs the ordinary semantic intent check.
_BODY_EN = r"(?:fix|repair|edit|change|modify|update|refactor)"
_BODY_HE = r"(?:תקן|תקני|תתקן|תתקני|עדכן|שנה|ערוך)"
_BODY_OBJECT = re.compile(
    rf"\b(?:{_BODY_EN} (?:please )?only (?:(?:the )?function )?"
    rf"|{_BODY_HE} (?:בבקשה )?רק (?:את )?(?:הפונקציה )?)"
    r"(?P<symbol>(?a:[a-z_][a-z0-9_]{0,63}))(?:\(\))? "
    r"(?:in (?:the )?(?:file )?|בקובץ |במודול )(?P<file>[\w/-][\w./-]{0,171}\.py)(?=[.,;!]?(?:\s|$))", re.I,
)
_UNRESOLVED_BODY = re.compile(
    rf"\b(?:(?:{_BODY_EN}|touch|alter) (?:please )?(?:only|just)|(?:only|just) (?:{_BODY_EN}|touch|alter)|"
    rf"{_BODY_HE} (?:בבקשה )?רק|רק {_BODY_HE}|"
    r"(?:only|just) (?:in )?(?:the )?(?:body|function|class|method)|רק (?:ב|את )?ה?(?:גוף|פונקציה|מחלקה)|"
    rf"preserve|ו?שמור על|{_KEEP} [^!?\n;]{{1,120}} {_UNCHANGED})\b", re.I,
)
_BODY_PRESERVE = re.compile(
    rf"\b(?:{_NEGATIVE}|preserve|ו?שמור על) "
    rf"(?:(?:the )?(?:public )?(?:api|signature|interface)|(?:את )?ה?(?:ממשק|חתימה))"
    rf"(?: (?:or |and |או |ו){_TESTS})?{_END}", re.I,
)
# A fixed Python call boundary can be enforced by the broker's single-body
# check. A broader module or public-interface constraint remains unresolved.
_SIGNATURE = r"(?:(?:the )?(?:function )?signature|(?:את )?ה?חתימה)"
_GUARD_INTERFACE = rf"(?:{_NEGATIVE}|ו?אין (?:לשנות|לערוך)|preserve|ו?שמור על)"
_WITH_TESTS = rf"(?: (?:or |and |או |ו){_TESTS})?"
_INTERFACE_OBJECTS = rf"(?:{_SIGNATURE}{_WITH_TESTS}|{_TESTS} (?:and |or |או |ו){_SIGNATURE})"
_FIXED_SIGNATURE = re.compile(
    rf"\b(?:{_KEEP} {_INTERFACE_OBJECTS} {_UNCHANGED}|{_GUARD_INTERFACE} {_INTERFACE_OBJECTS}){_END}", re.I,
)
_PYTHON_API = re.compile(
    # The standalone interface clause is enforceable only with the same
    # single-source, single-function restriction as a Python API request.
    rf"(?:\b{_GUARD_INTERFACE} (?:(?:the )?inputs?(?:,| and) )?(?:the )?(?:(?:existing|current) )?api|"
    rf"(?:(?<=[.!;])\s+|\n[ \t]*){_GUARD_INTERFACE} (?:(?:the )?interface|(?:את )?ה?ממשק)){_WITH_TESTS}{_END}", re.I,
)
_FAILURE_PREFIX = re.compile(
    r"(?:the|my|our|this|an?) [\w -]{1,72} (?:fails?|failed|(?:is|are) (?:failing|broken|wrong|incorrect))"
    r"(?: [\w -]{1,50})?|[\w -]{1,72} (?:נכשלת?|שגוי(?:ה|ים|ות)?|מחזיר[ה]? שגיאה)", re.I,
)
# Optional values and empty collections describe the requested return value.
# Only consume a complete default-behavior object or a bounded condition
# immediately followed by a result. Never consume another instruction.
_DEFAULT_BEHAVIOR = re.compile(
    rf"\b(?:(?:או|(?:אם |כש)ה?(?:ערך|פרמטר|קלט|ארגומנט)) לא (?:נמסר|סופק|הוגדר),? )?"
    rf"שמור על (?:ההתנהגות (?:הקיימת|המקורית)|ברירת המחדל){_END}",
)
_EMPTY_VALUE = re.compile(
    r"\bל(?!(?:בינתיים|עתיד|תכנון|פני|עכשיו)\b)[א-ת]{2,20} (?:בלי|ללא) "
    r"(?!(?:קבצים|אישורים|שינויים|בדיקות|עריכות|הרצות|נגיעות|תיקונים|הרשאות)\b)[א-ת]{1,18}(?:ים|ות),? "
    rf"(?:ה?תוצאה|ה?פלט) (?:(?:היא|הוא) )?(?:אפס|ריק[ה]?|[0-9]+|True|False|None){_END}",
)
# A closed comparison can qualify an output. Leave ambiguous prefixes
# ("For the number of changes: ...") and trailing units unresolved.
_NUMBER = r"[+-]?[0-9]+(?:\.[0-9]+)?"
_RESULT_BOUND = re.compile(
    r"(?P<start>^|[.!;\n][ \t]*|\b(?:and|but) |(?=\bו))"
    r"(?:(?:do not|don't|never) (?:let (?:the )?(?:result|value|output|total) )?"
    rf"(?:(?:go|fall|drop) below|(?:go|rise) above) (?:zero|{_NUMBER})|"
    r"ו?(?:אל|ה(?:תוצאה|ערך|פלט|סכום) לא) "
    rf"(?:[ית]רדי? מתחת ל[־-]? ?|[ית]על[הי] מעל )(?:אפס|{_NUMBER})){_END}", re.I,
)
# A body-bound transformation can preserve pieces of its output. Only
# complete lists of data units qualify, never a source path or arbitrary tail.
_DATA_UNIT = (r"(?:(?:the|any|all|each|every|other|repeated|earlier|later|first|last|internal|leading|trailing|original) ){0,3}"
              r"(?:digits?|letters?|characters?|punctuation|whitespace|spaces?|separators?|delimiters?|"
              r"tabs?|newlines?|periods?|dots?|commas?|hyphens?|underscores?)")
_PRESERVE_DATA = re.compile(rf"\bpreserve {_DATA_UNIT}(?:,? (?:including|and) {_DATA_UNIT})?{_END}", re.I)
_EXCLUSIVE_BOUND = re.compile(rf"\bלא כולל{_END}")
# A trailing conjunction may be left by a consumed scope restriction. An
# open list with any other object still fails the ordinary prohibition check.
_NO_IMPORTS = re.compile(rf"\b(?:without (?:any )?imports|(?:בלי|ללא) ייבוא(?:ים)?)(?: and )?{_END}", re.I)
_EDIT_OBJECT = re.compile(
    rf"(?:^(?:(?:the )?file |(?:את )?(?:הקובץ )?)|\b(?:in(?:side)? (?:the )?(?:file )?|בקובץ |במודול ))"
    rf"(?P<target>{_LITERAL_FILE})(?=[,;! \t]|$)", re.I,
)
_CONDITIONAL_EDIT = re.compile(
    r"\b(?:if|unless|hypothetical|example|later|once approved|after approval|"
    r"אם|בתנאי|לדוגמה|למשל|בעתיד|אחר כך|אחרי אישור)\b", re.I,
)
# A later instruction can withhold permission for the entire request.
# Check the unquoted request before using an inferred or explicit edit limit.
# Waiting for an application event such as a click is a product requirement.
_DEFER_EDIT = re.compile(
    r"\b(?:(?:wait (?:for|until|till)|await|hold (?:for|until)) (?:me|my|our|us|I|we)|hold (?:on|off)|"
    r"(?:only )?(?:once|after|when|if|until|upon) (?:(?:I|we) (?:authori[sz]e|approve|agree|confirm|permit|consent)|"
    r"(?:you (?:get|have|receive)|receiving|getting) (?:my |our )?(?:approval|permission|consent|confirmation))|"
    r"(?:do|apply|make|start) (?:it|this|that|the (?:edit|change|patch|work)) (?:later|tomorrow|next week)|"
    r"(?:not (?:yet|now)|עדיין לא|לא עכשיו)(?=\s*(?:[.!?;]|$))|"
    r"(?:אחרי|לאחר|עד|עם|לפני) (?:קבלת ה?(?:הרשאה|רשות|אישור)|ש?אתן (?:רשות|הרשאה|אישור))|"
    r"(?:המתן|המתיני|ת?חכה|ת?חכי) (?:עד ש?א\w+|(?:ל|לפי )ה?(?:הודעה|הנחיות|תשובה) ממני)|"
    r"(?:wait|hold|המתן|המתיני|ת?חכה|ת?חכי)(?=\s*(?:[.!?;]|$))|(?:until|after|when|if) I sign off|"
    r"(?:just|only) (?:discuss|suggest|propose|advise|review)|(?:discussion|suggestions?|proposal) only|"
    r"אין (?:לי |לך )?(?:אישור|רשות|הרשאה)|רק (?:הצע|תציע|תציעי|הצעי|הצעה)|"
    r"(?:wait (?:until|till)|only (?:if|when|after)) I (?:reply|respond|answer|review|say (?:yes|ok(?:ay)?))|"
    r"first,? (?:show|present|explain|outline|send) (?:me )?(?:(?:the|a|your) )?(?:plan|proposal|patch|diff)|"
    r"first (?:ask me|get (?:my )?(?:approval|permission|consent))|"
    r"(?:have not|haven't|hasn't|not yet) (?:been )?(?:approved|confirmed|authorized)|"
    r"ask (?:me )?(?:before|first|for (?:my )?(?:permission|approval))|"
    r"(?:after|pending|requires?|until|only with|wait for|await) (?:my |your |explicit |the ){0,2}"
    r"(?:permission|approval|confirmation|consent|review|sign[ -]?off)|"
    r"(?:once|when|if|after|until) (?:I (?:approve|confirm|agree|give (?:permission|the go[- ]ahead))|approved)|"
    r"I (?:want|need) to (?:approve|confirm|review)|"
    r"(?:show|explain|present|tell me|send me|outline)\b[^.!?;\n]{0,96}\bbefore "
    r"(?:editing|touching|changing|modifying|writing|applying|you (?:edit|modify|apply)|making (?:any )?changes)|"
    r"(?:explain|describe|review|report|outline|propose|preview) only|"
    r"(?:only (?:need|want)|give me) (?:an? )?(?:explanation|proposal|plan)|"
    r"(?:only )?show (?:me )?(?:the |a )?(?:plan|proposal) first|only show (?:me )?(?:the |a )?plan|"
    r"(?:if|when|once|until) (?:I|we) (?:ask|request|say so)|"
    r"(?<!#)(?:defer|delay|skip|postpone|pause|suspend) (?:this |the |any |all )?"
    r"(?:edits?|changes?|work|patch|editing|implementation)|"
    r"(?:edit|execute|implement|apply|write|make|commit|save|change|patch|modify|start|do)"
    r"(?: (?:it|this|that|the (?:code|changes?|files?)))? (?:later|tomorrow|next week)|"
    r"(?:leave|save) (?:it|this|that|(?:the |any |actual |all ){0,3}(?:edits?|changes?|work|implementation)) for "
    r"(?:later|tomorrow|next week)|"
    r"(?:discuss|describe|review|explain|ask)(?: it| this| the (?:change|plan))? first|"
    r"(?:only|just) (?:give me|write|provide|want|need) (?:(?:the|an?|your) )?(?:advice|guidance|plan|proposal|explanation)|"
    r"dry[- ]run|(?:only|just|for now,?) (?:explain|describe|outline|propose|show me|plan)|"
    r"(?:this is|it's|that is) (?:only |just )?(?:an? )?(?:example|hypothetical|proposal)|"
    r"ו?(?:המתן|המתיני|תמתין|תמתיני|ת?חכה|ת?חכי) "
    r"(?:ל(?:י|ה?אישור|תשובתי|תגובה שלי|תשובה שלי)|(?:עד )?ש(?:אאשר|אענה|אגיב|אתן אישור))|"
    r"(?:אם|אחרי ש|לאחר ש|עד ש) ?(?:א(?:גיד|ומר) כן|אתן אישור)|"
    r"קודם(?: כול| כל)?,? (?:תרא[הי]|הצג|הציגי|תסבירי?) (?:לי )?(?:את )?(?:ה?תוכ?נית|ה?הצעה)|"
    r"(?:אחרי|לאחר|עד|אם|כש|בכפוף ל)(?: ?ש?אאשר| ?ה?אישור| ?ש?אתן אישור)|"
    r"ת?שאלי? אותי לפני|"
    r"ה?(?:יישום|ביצוע|עבודה|תיקון|עריכה|שינוי|שינויים) (?:השאר|השאירי|דחה|דחי) ל(?:מחר|אחר כך|המשך)|"
    r"לפני (?:כל |ה)?(?:שינוי|עריכה|ביצוע|הרצה),? (?:ת?שאלי?|ת?בקשי?)|"
    r"(?:הצג|הציגי|תראה|תראי|תאר|תארי) [^.!?;\n]{1,84}לפני (?:כל |ה)?(?:ביצוע|שינוי|עריכה|הרצה)|"
    r"ו?ת?בקש(?:י)? (?:ממני )?אישור|רק (?:תסבירי?|הסבירי|תארי?|תכנן|תכנני)|"
    r"(?:רק )?(?:אם|כש|עד ש) ?(?:אבקש|נבקש)|"
    r"ו?(?:דחה|דחי|לדחות|השהה|השהי) (?:את )?ה?(?:שינוי|שינויים|ביצוע|תיקון|עבודה|עריכה)|"
    r"ו?אין (?:לבצע|להריץ|להפעיל|לערוך|לשנות)|(?:זו|זאת|זה) (?:רק )?דוגמ[אה])\b", re.I,
)
# Standalone postponements have no object of their own. Recognize the
# whole clause so that a date or an instruction to stop a loop remains data.
_HOLD_CLAUSE = re.compile(
    r"(?:^|[.!?;,\n]\s*)(?:please |בבקשה )?(?:later|tomorrow|next (?:week|time)|"
    r"(?:stop|wait|hold|pause)(?: here| for now| now)?|(?:עצור|עצרי|המתן|חכה)(?: כרגע| עכשיו| כאן)?|"
    rf"(?:מחר|אחר כך|בהמשך|בשלב הבא)(?: בלבד)?){_END}", re.I,
)
_OTHER_SCOPE = re.compile(
    r"\b(?:(?:in|inside|from|for|to|use) (?:(?:the|my|our|a) )?(?:previous|other|another|different|separate) "
    r"(?:chat|conversation|project|workspace|repo|repository)|"
    r"[במל]ה?(?:שיחה|פרויקט|מאגר|ריפו|צ'אט) ה?(?:קוד(?:ם|מת)|אחרת?|נפרדת?))\b", re.I,
)
_ILLUSTRATION = re.compile(
    r"^(?:in the future|for later|for (?:an? |the )?(?:future|hypothetical|example)|"
    r"(?:here is |as )?(?:an? |the )?(?:hypothetical|example)|if (?:I|we) (?:want|wanted|ask|asked)|"
    r"בעתיד|(?:ב|ל)דוגמ[אה]|לשם המחשה|אם (?:ארצה|אבקש))\b", re.I,
)
_NO_RUN = re.compile(r"\b(?:(?:do not|don't|never) (?:run|execute)|ו?אל (?:תריץ|תריצי))\b", re.I)
# Remaining exclusivity limits have not been translated into a path or body
# contract. They must not be lost behind another, supported restriction.
_EXCLUSIVE_SOURCE = re.compile(
    rf"\b(?:(?:edit|modify|change|touch|update|write|work on|work) (?:exclusively|solely)|"
    rf"(?:edit|modify|change|touch|update|write) (?:the |existing |these |all |test ){{0,3}}"
    rf"(?:{_LITERAL_FILE}|files?|tests?|sources?|code|modules?) (?:only|exclusively|solely)|"
    rf"(?:ערוך|שנה|עדכן|תקן) (?:את )?(?:{_LITERAL_FILE}|ה?(?:קבצים|קובץ|בדיקות|בדיקה|קוד)) בלבד)\b",
    re.I,
)
# A path inside a narrower instruction (for example a class or method
# boundary) must never be reinterpreted as permission for a whole file.
_UNRESOLVED_PATH = re.compile(
    rf"\b(?:{_PERMITTED}|{_LOCATION}[^\n!?;]{{1,180}}?\bonly\b)|"
    rf"\b(?:{_BOUND}|{_KEEP} (?:(?:the|all|other|any) ){{0,3}}(?:files?\b|(?:את )?{_LITERAL_FILE})|"
    rf"{_LITERAL_FILE} (?:must |should )?(?:remain|stay|be kept) |"
    rf"(?:only|just) (?:{_BODY_EN}|touch) {_LITERAL_FILE}|"
    rf"(?:{_BODY_EN}|{_BODY_HE}) (?:(?![.!;](?:\s|$))[^\n]){{0,150}}(?:"
    r"(?:only|just|solely|exclusively) (?:in|within|inside|to) (?:[\w-]{1,32} ){0,3}"
    r"(?:methods?|class(?:es)?|functions?|bodies|body|lines?|blocks?)|"
    r"רק ב?ה?(?:גוף|פונקצי(?:ה|ות)|מחלק(?:ה|ות)|שור(?:ה|ות)))\b)", re.I,
)
# A prohibition can precede or follow its object. Keep unparsed denials
# local to the source clause so restrictions on the app's users do not
# control what the operator may edit.
_PROHIBITION = re.compile(
    r"\b(?:off[ -]limits|out of (?:bounds|scope)|forbidden|prohibited|not permitted|"
    r"(?:אסור|אין|לא ניתן) ל(?:שנות|ערוך|גע|תקן|עדכן|החליף|מחוק)|מחוץ לתחום)\b", re.I,
)


def _denied_source(text):
    return bool(_PROHIBITION.search(text) and any(
        _PROHIBITION.search(clause) and re.search(_LITERAL_FILE, clause, re.I)
        for clause in re.split(r"[.;!?](?=\s|$)|\n", text)
    ))


_UNRESOLVED = re.compile(
    rf"\b{_ONLY}|\b{_KEEP} (?=[^!?;\n]{{1,200}} {_FILE_UNCHANGED}\b)"
    rf"(?:…|{_LITERAL_FILE}|(?:the |all |any |other ){{0,3}}(?:them|it|אותן|אותם|files?|code|project|repo(?:sitory)?|tests?|everything(?! else))\b)"
    r"|\b(?:read[- ]only|discussion only|(?:preserve|keep|leave) (?:just|only)|"
    r"no (?:writing|creating|adding|touching|modifying|editing|changing)(?: (?:any|the|new|existing)){0,2}"
    r"(?: (?:code|files?|tests?|source))?|"
    r"no (?:(?:code|file|new|additional|further|more|actual|direct) ){0,2}"
    r"(?:files?|edits?|changes?|writes?|commits?|modifications?)|do not make (?:any )?changes|לקריאה בלבד)\b", re.I,
)
# Negated return values describe function behavior, not permission to mutate.
# Every other unclassified prohibition remains a veto on a scoped edit.
_RETURN_FORMAT = re.compile(
    rf"(?P<output>\b(?:returns?|returning|ש?תחזיר|החזר|להחזיר|ש?מחזיר[ה]?)\b[^.!?;\n]{{0,120}}? )"
    rf"(?:without (?:(?:leading|trailing|extra|surrounding) )?(?:spaces|whitespace)"
    rf"|(?:בלי|ללא) רווחים(?: מיותרים| בקצוות(?: ה?(?:טקסט|תוצאה|פלט))?)?){_END}", re.I,
)
# Negation in a numeric adjective belongs to the input type. Only neutralize
# this token pair in the catch-all veto, never in the edit or scope checks.
_INPUT_SIGN = re.compile(
    r"\b(?:ה?קלט(?:ים)?(?: (?:הוא|הם))?(?: מספר(?:ים)?)?|מספר(?:ים)?)"
    r"(?: של(?:ם|מים))? ו?לא שלילי(?:ים)?\b"
)
_OTHER_BAN = re.compile(r"\b(?:never|do not|don't|without|ו?(?:אל|בלי|ללא|לא))\b"
                        r"(?! (?:return|returning|להחזיר|תחזיר|מחזיר[ה]?)\b)", re.I)


@dataclass(frozen=True, slots=True)
class RepositoryConstraints:
    only: tuple[str, ...]
    preserve: frozenset[str]
    baseline: bool
    scoped: bool
    blocked: bool
    body_only: str | None = None
    fixed_signature: bool = False
    no_imports: bool = False


_LEADING_MODULE = re.compile(
    r"^(?:in (?:the )?(?:file |module )?|בקובץ |במודול )(?P<path>[\w/-][\w./-]{0,171}\.py)"
    r"(?: in (?:this|the|the current) (?:repository|repo)| במאגר(?: הזה)?)?,?\s+"
    rf"(?:(?:please )?(?:{_BODY_EN}|adjust)|(?:בבקשה )?{_BODY_HE}|(?:יש|צריך) ל(?:תקן|שנות|עדכן))\s+",
    re.I,
)


def _leading_module(text):
    """A fronted file can narrow a request, but cannot select execution by itself."""
    match = _LEADING_MODULE.match(text)
    if not match or "?" in text or len(re.findall(_LITERAL_FILE, text, re.I)) != 1:
        return None
    clause = re.split(r"\.(?=\s|$)|[;\n]", text[match.end():], maxsplit=1)[0]
    if not clause or _CONDITIONAL_EDIT.search(clause) or re.search(r"\b(?:only|just|רק)\b", clause, re.I):
        return None
    return match["path"]


def _after_check(directive):
    """Carry the workspace across a check only to a separate, direct edit instruction."""
    if first := _CHECK_THEN_EDIT.match(directive):
        following = _REQUEST.sub("", directive[first.end():])
        if not first["workspace"] or _REPOSITORY_EDIT.match(following):
            return following, first
    return directive, None


def _named_edit(text, *, explicit_limit):
    """Find one direct object of a leading edit, never a path from a restriction or example."""
    directive, _ = _after_check(_REQUEST.sub("", text.strip()))
    clause = re.split(r"\.(?=\s|$)|[;\n]", directive, maxsplit=1)[0]
    verb = _REPOSITORY_EDIT.match(clause)
    if not verb or re.match(_ONLY, clause, re.I) or "?" in text or _CONDITIONAL_EDIT.search(clause):
        return None
    subject = clause[verb.end():]
    match = _EDIT_OBJECT.search(subject)
    if not match or len(re.findall(_LITERAL_FILE, directive, re.I)) != 1:
        return None
    target = match["target"]
    # An explicit source limit can disambiguate the location of a reported
    # symptom. Never reinterpret a direct request to edit a protected file.
    if explicit_limit and match.start() and (is_public_test_path(target) or target.casefold().endswith(".md")):
        return None
    return target


def _illustrative(text):
    """A standalone command to act now can follow a preference for future reference."""
    if not _ILLUSTRATION.match(text):
        return False
    if not re.match(r"for future reference\b", text, re.I):
        return True
    note, *rest = re.split(r"\.(?=\s|$)|[;\n]", text)
    if (_CONDITIONAL_EDIT.search(note) or re.search(r"\b(?:commands?|examples?|quotes?)\b|[?:…]", note, re.I)):
        return True
    current = [_REQUEST.sub("", part.strip()) for part in rest if part.strip()]
    current = [line for line in current if not re.fullmatch(r"acknowledge(?:\s+\w+){0,5}", line, re.I)]
    if len(current) != 1:
        return True
    action = current[0]
    return not (re.search(r"\bnow!?$", action, re.I) and not _CONDITIONAL_EDIT.search(action)
                and not re.search(r"[?:…]", action) and not _OTHER_BAN.search(action)
                and (_REPOSITORY_EDIT.match(action) or _BUILD_DIRECTIVE.match(action)))


_DEFER_SOURCE = re.compile(r"\b(?:later|tomorrow|in the future|ל?מחר|ל?אחר כך|בעתיד)\b", re.I)
_DEFER_REFERENCE = re.compile(
    rf"(?:^|[.,;:!?\n]\s*|\b(?:{_BODY_EN}|leave|save|do|handle|{_BODY_HE}|השאר|תשאיר) )"
    r"(?:the (?:first|second|other|last|latter)(?: file| one)? (?:(?:for|until|only|can wait until) )?|"
    rf"(?:את )?(?:הקובץ )?ה(?:ראשון|שני|אחרון|אחר) (?:(?:השאר|תשאיר|{_BODY_HE}) )?(?:רק )?)"
    + _DEFER_SOURCE.pattern, re.I,
)


def _source_on_hold(text):
    # Two requested edits need not have the same timing. Dropping the
    # deferred object must never broaden an edit to the whole repository.
    if not _DEFER_SOURCE.search(text):
        return False
    for clause in re.split(r"\.(?=\s|$)|[;!?\n]", text):
        if _DEFER_SOURCE.search(clause) and re.search(_LITERAL_FILE, clause, re.I):
            return True
    # A subsequent sentence may refer back to one of several files.
    # Do not infer a path by ordinal or treat a value comparison as a hold.
    return bool(_DEFER_REFERENCE.search(text) and len(re.findall(_LITERAL_FILE, text, re.I)) > 1)


def repository_constraints(prompt):
    """Resolve current user instructions only. File lists never grant access."""
    text = _QUOTES.sub("…", prompt.lstrip().replace("’", "'"))
    # Mask only in the constraint parser, before a decimal can be mistaken
    # for a second filename and obscure a file or function boundary.
    remaining = _RESULT_BOUND.sub(r"\g<start>…", text)
    remaining, references = _TEST_REFERENCE.subn(" ", remaining)
    preserve = set()
    # A data-preservation clause is a constraint on the change, not a veto.
    # Strip it from the prohibition text before the catch-all veto checks
    # run, but only when the prompt contains an edit directive. This prevents
    # a data condition from being misclassified as a discussion-only request.
    has_edit = bool(_REPOSITORY_EDIT.match(remaining) or _EDIT.match(remaining)
                    or _BUILD_DIRECTIVE.match(remaining))
    if has_edit and _DATA_CONSTRAINT.search(remaining):
        remaining = _DATA_CONSTRAINT.sub(" ", remaining)

    def keep(match):
        target = match["negative"] or match["keep"]
        if not re.fullmatch(_TESTS, target, re.I):
            preserve.update(re.split(_FILE_JOIN, target.removeprefix("את ").casefold()))
        return match["default"] or " "

    body = _BODY_OBJECT.search(remaining)
    invalid_body = False
    if body:
        clause = re.split(r"\.(?=\s|$)|[;\n]", remaining[body.end():], maxsplit=1)[0]
        invalid_body = (re.findall(_LITERAL_FILE, remaining, re.I) != [body["file"]] or "?" in remaining
                        or _CONDITIONAL_EDIT.search(clause) or _CONDITIONAL_EDIT.search(remaining[:body.start()])
                        or not eligible_source_path(body["file"]))
        remaining = _BODY_PRESERVE.sub(" ", _BODY_OBJECT.sub(" ", remaining, count=1))
    # Remove only a complete terminal restriction first. This leaves the
    # punctuation terminating any preceding protection in a joined clause.
    locations = _LOCATION_LIMIT.findall(remaining)
    if locations:
        remaining = _LOCATION_LIMIT.sub(" ", remaining)
    remaining, protections = _PRESERVE.subn(keep, remaining)
    if _REPO.search(text):
        def keep_list(match):
            for item in re.split(_ITEM_SEPARATOR, match["items"], flags=re.I):
                if not re.fullmatch(_TEST_ARTIFACT, item, re.I):
                    preserve.add(re.sub(r"^(?:the |הקובץ )", "", item, flags=re.I).casefold())
            return " "

        remaining, groups = _PRESERVED_LIST.subn(keep_list, remaining)
        protections += groups
    remaining, signatures = _FIXED_SIGNATURE.subn(" ", remaining)
    if re.search(r"\.py\b", remaining, re.I):
        remaining, apis = _PYTHON_API.subn(" ", remaining)
        signatures += apis
    # Keep the imperative and independently parsed constraints separate.
    # A conditional prefix or a question must not become a positive grant.
    separate = locations + _LIMIT_CLAUSE.findall(remaining)
    if separate:
        remaining = _LIMIT_CLAUSE.sub(" ", remaining)
    limits = separate + _FILE_LIMIT.findall(remaining)
    only = tuple(re.split(_FILE_JOIN, limits[0], flags=re.I)) if limits else ()
    if body:
        only = (body["file"],)
    _, check = _after_check(_REQUEST.sub("", text))
    # A named file following the repository check must resolve to an
    # enforceable target. Never fall back to the whole project on ambiguity.
    checked_file = bool(check and check["workspace"] and re.search(_LITERAL_FILE, remaining, re.I))
    scoped = bool(only or references or protections or signatures or checked_file)
    remaining = _FILE_LIMIT.sub(" ", remaining)
    # A preservation clause is a veto on its own object. A separate edit
    # can still have a concrete target. Intersect it with the broker's
    # existing inventory at inspection, just like an explicit file limit.
    named = _named_edit(remaining, explicit_limit=bool(only)) if scoped else None
    if signatures and not (only or named):
        named = _leading_module(remaining)
    if signatures and not (only or named):
        # A symptom may precede the actual edit instruction. The Auto
        # strategy must still confirm the later directive in context.
        first, *rest = re.split(r"\.(?=\s|$)", remaining.strip(), maxsplit=1)
        if (rest and _FAILURE_PREFIX.fullmatch(first) and not _CONDITIONAL_EDIT.search(first)
                and not _REPO.search(first)):
            named = _named_edit(rest[0], explicit_limit=False)
    if named and not only:
        only = (named,)
    no_imports = 0
    prohibitions = remaining
    if len(only) == 1 and only[0].endswith(".py"):
        if signatures or body:
            remaining = _PRESERVE_DATA.sub(" ", remaining)
            remaining = _EXCLUSIVE_BOUND.sub(" ", remaining)
            remaining, no_imports = _NO_IMPORTS.subn(" ", remaining)
        remaining = _DEFAULT_BEHAVIOR.sub(" ", remaining)
        prohibitions = _EMPTY_VALUE.sub(" ", remaining)
    folded = {path.casefold() for path in only}
    if scoped:
        prohibitions = _RETURN_FORMAT.sub(r"\g<output>…", prohibitions)
        prohibitions = _INPUT_SIGN.sub("…", prohibitions)
    blocked = bool(_source_on_hold(text) or _HOLD_CLAUSE.search(text) or invalid_body or body and limits
                   or len(limits) > 1 or len(folded) != len(only) or folded & preserve or checked_file and not only
                   or signatures and (len(only) != 1 or not only[0].endswith(".py"))
                   # A quoted identifier is deliberately opaque. Do not lose
                   # a narrower limit when a file or symbol was masked.
                   or _UNRESOLVED_BODY.search(remaining) and re.search(r"\.py\b", prompt, re.I)
                   or (separate or protections) and "?" in text
                   or separate and _CONDITIONAL_EDIT.search(remaining)
                   or _UNRESOLVED_PATH.search(remaining) and re.search(_LITERAL_FILE, text, re.I)
                   or _denied_source(remaining)
                   or named and (named not in only or not eligible_source_path(named))
                   or _ADVICE.search(remaining) or _NO_MUTATION.search(remaining) or _DEFER_EDIT.search(remaining)
                   or _NO_RUN.search(remaining) or _OTHER_SCOPE.search(remaining) or _illustrative(_REQUEST.sub("", text))
                   or _EXCLUSIVE_SOURCE.search(remaining) or _UNRESOLVED.search(remaining)
                   or scoped and _OTHER_BAN.search(prohibitions))
    try:
        for path in (*only, *preserve):
            source_path(path)
    except ExecutionError:
        blocked = True
    baseline = bool(_BASELINE.search(text) or check)
    return RepositoryConstraints(only, frozenset(preserve), baseline,
                                 scoped, blocked, body["symbol"] if body else None, bool(signatures), bool(no_imports))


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
_CHECK_ONLY = re.compile(
    rf"\b(?:(?:only|just|רק) (?:{_RUN_TESTS}|{_TESTS}|check|ת?בדוק|בדקי)|"
    rf"(?:{_TESTS}|check) (?:only|בלבד)){_END}", re.I,
)
_NO_MUTATION = re.compile(
    r"\b(?:(?:don't|do not|never) (?:modify|edit|change|write|fix|repair|touch|alter)|"
    r"without (?:modifying|editing|changing|writing|fixing|repairing|acting (?:on|upon) (?:it|this|them)))\b|"
    r"(?:בלי|ללא) (?:שינוי|שינויים|עריכ[הת]|תיקון|לערוך|לשנות|לתקן)|"
    r"אל (?:תשנ[הי]|תערו[ךכ]|תתקנ[יי]|תיגע[י]?|תבצעי?\b)", re.I,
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
    r"(?:answer|reply)(?:\s+only)?(?:\s+(?:(?:in|with|using) (?:one|a single) (?:word|sentence)|in (?:hebrew|english))){1,2}"
    r"|(?:ענה|עני|השב|השיבי)(?:\s+רק)?(?:\s+(?:במשפט אחד|במילה אחת|בעברית|באנגלית)){1,2}"
    r"|(?:in )?(?:one|a single|[1-9]) (?:short |simple |brief )?(?:words?|sentences?|lines?)"
    r"|ב?(?:משפט אחד(?: קצר| פשוט)?|(?:מילה|שורה) אחת(?: קצרה| פשוטה)?|[2-9] (?:מילים|שורות|משפטים))", re.I,
)
_FACT_ACTION = re.compile(
    r"\b(?:can|could|would|should|need|want|build|create|deliver|change|fix|run|test|find|send|"
    r"אתה|צריך|צריכה|רוצה|יכול|יכולה|אפשר|תוכל|תוכלי|נדרש|לבנות|ליצור|לתקן|להריץ|לבדוק|לשלוח)\b", re.I,
)
_RETURN_TO_TOPIC = re.compile(
    r"(?:(?:resume|continue|return to|back to)\s+(?:(?:the|our|this|my)\s+)?"
    r"(?:[\w'-]{1,28}\s+){0,4}(?:project|task|discussion|conversation|thread)"
    r"|(?:נחזור ל|בחזרה ל|(?:המשך|המשיכי|נמשיך) (?:ב|את )?)ה?(?:פרויקט|משימה|דיון|שיחה|נושא)"
    r"(?:\s+[\w'-]{1,28}){0,4})\s*[.,:]\s+", re.I,
)
_PAST_CHOICE = re.compile(
    r"\b(?:did|have)\s+(?:we|you|I)\s+(?:agree|choos|chos|decid|pick|select|settle|call|nam|set|say|record)\w*\b"
    r"|\bש?(?:בחר|החלט|סיכמ|קבע|אמר|רשמ|קרא)(?:נו|תי|ת|תם)\b", re.I,
)
_COMPOUND_TOPIC = re.compile(
    r"\b(?:building|editing|implementing|developing|testing|writing|fixing|and|also|then|update|apply|add|"
    r"remove|edit|implement|publish|deploy|להוסיף|לשנות|לכתוב|לעדכן|וגם|ואז|ותוסיף|ותעדכן|בהוספת|בבניית)\b", re.I,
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
    illustrative: bool = False
    unresolved_archive: bool = False


def _directive(prompt):
    """Separate one bounded contextual phrase from the user's leading directive."""
    text = _REQUEST.sub("", prompt)
    # A Hebrew build verb can itself start with ב. Do not strip the whole
    # leading instruction as a location just because a comma follows it.
    if _BUILD_DIRECTIVE.match(text):
        return text, False
    preface = _LEADING_CONTEXT.match(text) or _REPO_DECLARATION.match(text)
    if preface:
        return _REQUEST.sub("", text[preface.end():]), bool(_REPO.search(preface[0]))
    return text, False


# This never grants execution. A request for a concrete downloadable result
# cannot be fulfilled by a prose answer when the edit scope was unresolved.
_ARCHIVE_ORDER = re.compile(
    r"(?:^|[.!?;,\n]\s*|\band |\bו)(?:please |בבקשה )?"
    r"(?:deliver|provide|return|give me|send me|מסור|מסרי|החזר|החזירי|תן לי|תני לי)\s+"
    r"(?P<object>[^.?!;\n]{0,100})\b(?:ו?[בכל]?־?zip|downloadable (?:archive|files?)|קובץ להורדה)\b",
    re.I,
)
# A ZIP can be the topic of an explanation. Only exempt a single textual
# object. A later demand for an archive still needs resolution.
_ARCHIVE_TOPIC = re.compile(
    r"(?:(?:an?|the) )?(?:(?:short|simple|brief|concise|detailed|step-by-step) )?"
    r"(?:explanation|definition|description|instructions|guide) (?:of|on|about|for|to) "
    r"(?:(?:how to [a-z]{2,24}|[a-z]{2,24}ing) )?(?:an? |the )?"
    r"|(?:הסבר|הגדרה|תיאור|הוראות|מדריך) (?:קצר(?:ה)? |פשוט(?:ה)? )?(?:על |ל|של )"
    r"(?:(?:יצירת|פתיחת) )?(?:ה?קובץ )?",
    re.I,
)


def _unresolved_edit(instruction):
    requested = (_BUILD_DIRECTIVE.match(instruction) or _REPOSITORY_EDIT.match(instruction)
                 or _EDIT.match(instruction) or _SAME_ARTIFACT.match(instruction))
    archive = bool(requested) and any(
        not _ARCHIVE_TOPIC.fullmatch(order["object"]) for order in _ARCHIVE_ORDER.finditer(instruction)
    )
    return DeliveryIntent(discussion=True, unresolved_archive=archive)


def requested_source_inventory(text):
    """A valid closed list is strong evidence of a source deliverable."""
    try:
        return bool(standalone_manifest(text)[0])
    except (ExecutionError, InvalidReport):
        return False


_UI_ID = r"#[A-Za-z][A-Za-z0-9_-]{0,63}(?![\w-])"
_NAMED_CONTROL = re.compile(
    rf"(?:{_UI_ID} (?:button|switch|checkbox|input)\b|"
    rf"\b(?:button|switch|checkbox|input|ה?(?:כפתור|לחצן|מתג|שדה)) {_UI_ID})", re.I,
)
_STABLE_SELECTOR = re.compile(
    rf"\b(?:without changing |(?:בלי|ללא) לשנות (?:את )?)(?P<id>{_UI_ID}){_END}",
    re.I,
)
_PAGE_EDIT = re.compile(
    r"^(?:(?:update|extend|modify|change) (?:the|this) (?:web ?site|web ?page|site|page)"
    r"(?=$|[.!,;:]| (?:with|by|to|so|and)\b)|(?:עדכן|עדכני|שנה|שני|הרחב|הרחיבי) (?:את )?ה(?:אתר|עמוד|דף)"
    r"(?=$|[.!,;:]| (?:עם|כדי|כך|והוסף|והוסיפי)\b))", re.I,
)
_CONTROL_CLICK = re.compile(
    rf"\b(?:click(?:ing)? (?:on )?(?:the )?(?:(?:new )?button )?|"
    rf"לחיצה על (?:ה?(?:כפתור|לחצן)(?: ה?חדש)? )?){_UI_ID}",
    re.I,
)
_DISPLAY_PAIR = re.compile(
    rf"\b(?:without changing (?:the )?(?:draft|input|selection) (?:or|and) (?:the )?(?:output|display|result)"
    rf"|(?:בלי|ללא) לשנות (?:את )?ה?(?:טיוטה|קלט|בחירה) (?:או |ו)ה?(?:פלט|תצוגה|תוצאה)){_END}", re.I,
)

# A runtime guard is narrower than a permission to write. Only recognize
# a complete state object, after a UI event and a separate comparison.
_GUARDED_VALUE = re.compile(
    r"(?:^|[.!;\n])[ \t]*(?:if|אם) (?P<condition>[^.!?,;:\n]{1,120}), "
    r"(?P<keep>(?:do not|don't) change the (?:value|balance|count|total|score|quantity)"
    rf"|אל תשנ[הי] את ה(?:ערך|יתרה|מספר|סכום|ניקוד|כמות)){_END}", re.I,
)
_COMPARISON = re.compile(r"[<>]|\b(?:(?:less|more|greater) than|above|below)\b"
                         r"|\b(?:פחות|יותר|קטנה|קטן|גדולה?) מ", re.I)
# Only a positive comparison with the remaining quantity supports deriving
# a boundary test. A comparison alone says nothing about the units or limit.
_EXCEEDS_AVAILABLE = re.compile(
    r"(?:the )?(?:requested )?(?:demand|amount|quantity|request) *(?:>|(?:is )?(?:more|greater) than ) *"
    r"(?:the )?(?:availability|(?:available|remaining)(?: amount| quantity| balance)?|what is available)"
    r"|(?:מבקשים|הכמות(?: המבוקשת)?) *(?:>|(?:יותר|גדולה) מ) *(?:מה שיש|היתרה|המלאי|מה שנותר)", re.I,
)


def guarded_page_edit(prompt, *, relative_upper=False):
    """Retain the condition itself and every other restriction, even inside the condition."""
    text = _QUOTES.sub("…", prompt.lstrip().replace("’", "'"))
    guard = _GUARDED_VALUE.search(text)
    if not guard or "?" in text or not _COMPARISON.search(guard["condition"]):
        return False
    if relative_upper:
        # A comparison can govern some *other* display, such as a score.
        # Infer a quantity only from an unqualified reference to the balance
        # in this clause. Leave numerical specifications and named measures
        # elsewhere in the request to the planner.
        measure = guard["keep"].rsplit(" ", 1)[-1].casefold()
        rest = text[:guard.start()] + " " + text[guard.end():]
        if (measure not in {"balance", "count", "היתרה", "הכמות"}
                or not _EXCEEDS_AVAILABLE.fullmatch(guard["condition"])
                or re.search(rf"\d|\b{re.escape(measure)}\b", rest, re.I)):
            return False
    before = text[:guard.start()]
    if not (_UI_TRIGGER.search(before) or re.search(r"\bכשלוחצים על ה?(?:כפתור|לחצן)\b", before)):
        return False
    if any(_CONDITIONAL_EDIT.search(part) for part in (before, guard["condition"], text[guard.end():])):
        return False
    return _no_other_restrictions(text[:guard.start("keep")] + "…" + text[guard.end():])


def _keep_displays(match):
    """Require an actual control and a second DOM target in the same interaction."""
    clause = re.split(r"[.!?;\n]", match.string[max(0, match.start() - 160):match.start()])[-1]
    click = _CONTROL_CLICK.search(clause)
    if not click or len(set(re.findall(_UI_ID, clause[click.start():]))) < 2:
        return match[0]
    return " " * len(match[0])


def _display_only_constraint(text):
    """Only a UI condition may be removed. File scopes and other vetoes still apply."""
    remaining = _DISPLAY_PAIR.sub(_keep_displays, text)
    return remaining != text and _no_other_restrictions(remaining)


def _no_other_restrictions(remaining):
    if _OTHER_BAN.search(remaining):
        return False
    constraints = repository_constraints(remaining)
    return not constraints.blocked and not constraints.scoped


def _page_requirements(text):
    """Distinguish an interaction preserving a displayed value from a veto on editing."""
    # The state selector must already appear in the unquoted requirements.
    # A control alone cannot excuse a file, another selector or an open list.
    positions = {}
    for selector in re.finditer(_UI_ID, text):
        positions.setdefault(selector[0], selector.start())

    def preserve_state(match):
        before = re.split(r"[.!?;\n]", text[max(0, match.start() - 160):match.start()])[-1]
        if match.re is _STABLE_SELECTOR:
            if (positions.get(match["id"], match.start()) >= match.start()
                    or not (_UI_TRIGGER.search(before) or _NAMED_CONTROL.search(before))):
                return match[0]
        elif not _UI_TRIGGER.search(before):
            return match[0]
        return " " * len(match[0])

    return _STABLE_VALUE.sub(preserve_state, _STABLE_SELECTOR.sub(preserve_state, text))


_STARTER_JOIN = re.compile(rf"\b({_LITERAL_FILE}) ו[־-](?={_LITERAL_FILE}(?: {_UNCHANGED})?{_END})", re.I)
_COMPONENT_TARGET = re.compile(
    rf"(?:^|[.!?;\n]\s+)(?:place|put|implement|define|render|write) [^.!?;\n]{{1,120}}?\b"
    rf"(?:in|into) ({_LITERAL_FILE})(?=[!?,;\s]|$|\.(?:\s|$))",
    re.I,
)


def _web_profile(instruction, prompt):
    """Recognize a web product or an explicit request to implement controls in profile-owned sources."""
    if not _BUILD_DIRECTIVE.match(instruction):
        return None
    profile = web_builds.BUILDS.get(web_builds.requested(instruction))
    if not profile or profile.profile != web_builds.requested(prompt):
        return None
    if _WEB_PRODUCT.match(instruction):
        return profile
    opening = re.split(r"[.!?;](?=\s|$)|\n", instruction, maxsplit=1)[0]
    stack = re.findall(r"\b(?:using|with|in) ([\w./+-]+)", opening, re.I)
    if (not any(profile.requested(term) for term in stack) or not _NAMED_CONTROL.search(instruction)
            or _CONDITIONAL_EDIT.search(opening) or _DEFER_SOURCE.search(opening)
            or re.search(r"\b(?:guide|tutorial|plan|proposal|brief|example|about|outline|explanation|report|"
                         r"not|except|instead|avoid)\b", opening, re.I)):
        return None
    try:
        targets = [source_path(path) for path in _COMPONENT_TARGET.findall(instruction)]
    except ExecutionError:
        return None
    return profile if targets and all(profile.editable(path) for path in targets) else None


def _profile_already_protects(instruction, constraints, profile):
    """Resolve only preservation of non-editable files in the selected web starter."""
    if (not profile or constraints.blocked or constraints.only or not constraints.preserve
            or _TESTS_RE.search(instruction) or _REPO.search(instruction)):
        return False
    opening = re.split(r"[.!?;](?=\s|$)|\n", instruction, maxsplit=1)[0]
    if profile.profile != web_builds.requested(opening):
        return False
    paths = {path for match in _PRESERVE.finditer(instruction)
             for path in re.split(_FILE_JOIN, (match["negative"] or match["keep"]).removeprefix("את "), flags=re.I)}
    return (constraints.preserve == {path.casefold() for path in paths}
            and paths <= {path for path in profile.starter() if not profile.editable(path)})


def build_subject(prompt):
    """A bounded display suggestion from the build directive. Never a path."""
    directive, _ = _directive(prompt.strip().replace("’", "'"))
    subject = re.sub(_BUILD + _ARTICLE, "", directive, count=1, flags=re.I)
    clause = re.split(r"[.!?;,\n:\x60<>|/\\]|[—–]", subject, maxsplit=1)[0].strip()
    words = []
    for word in clause.split()[:9]:
        if not re.fullmatch(r"[\w\u0591-\u05c7'’\"״-]{1,24}", word) or len(" ".join([*words, word])) > 48:
            break
        words.append(word)
    return " ".join(words).strip("'’\"״-")


def _preserved_repository_request(instruction, constraints):
    """A protected file can narrow a proposal, never supply its target or authorize a write."""
    if (not constraints.preserve or constraints.only or constraints.blocked
            or _CONDITIONAL_EDIT.search(instruction) or re.search(r"[?:>…]", instruction)):
        return False
    # Additional lines must all be data the verification broker understands.
    # It normally ignores non-example lines, which could include a hold here.
    instruction, separator, examples = instruction.partition("\n")
    if separator:
        count = len(examples.splitlines())
        if not 1 <= count <= 8:
            return False
        try:
            if len(request_examples.requested_examples(examples)) != count:
                return False
        except ExecutionError:
            return False
    # Require a repository location and an imperative in the same leading clause.
    # In particular, don't promote a later command in a narrative or a quoted example.
    first, *rest = re.split(r"[.!;]\s+", instruction.strip().rstrip(".!;"))
    if not rest or not all(_PRESERVE.fullmatch(r) or _PRESERVED_LIST.fullmatch(r) for r in rest):
        return False
    location = _REPO.search(first)
    if (not location or not re.match(r"(?:in(?:side)? |ב)", location[0], re.I) or "," in first
            or re.search(_LITERAL_FILE, first, re.I) or re.search(r"\b(?:only|just|רק)\b", first, re.I)):
        return False
    action = _REQUEST.sub("", first[location.end():].lstrip()) if location.start() == 0 else first
    return bool(_REPOSITORY_EDIT.match(action) or _EDIT.match(action))


def delivery_intent(prompt, *, mode="auto", check_workspace=False, current_page=False):
    text = prompt.lstrip().replace("’", "'")
    directive, repository = _directive(text)
    unquoted = _QUOTES.sub(lambda match: " " * len(match[0]), text)
    line = re.split(r"[.?!:;\n]", directive, maxsplit=1)[0]
    if _CHECK_REQUEST.match(directive) and _CHECK_ONLY.search(unquoted):
        return DeliveryIntent(discussion=True)
    instruction, check = _after_check(_QUOTES.sub("…", directive))
    if check and check["workspace"]:
        if (directive != _REQUEST.sub("", text) or "?" in instruction or "…" in instruction
                or _CONDITIONAL_EDIT.search(instruction) or _DEFER_SOURCE.search(instruction)
                or _TESTS_RE.match(_REPOSITORY_EDIT.sub("", instruction))
                or _UNRESOLVED_BODY.match(instruction) and not _BODY_OBJECT.match(instruction)):
            return DeliveryIntent(discussion=True)
        repository = True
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
    same_artifact = _SAME_ARTIFACT.match(instruction)
    prefaced = directive != _REQUEST.sub("", text)
    if prefaced and same_artifact:
        return DeliveryIntent(discussion=True)
    local_page = mode in {"auto", "engineering"} and not prefaced and not _REPO.search(unquoted)
    profile = _web_profile(instruction, prompt) if local_page else None
    fresh_page = local_page and (_WEBSITE.match(instruction) or profile)
    rules = _QUOTES.sub("…", text)
    if profile:
        # Canonicalize the Hebrew connector only between literal filenames in
        # a web build. The profile still has to protect every exact path.
        rules = _STARTER_JOIN.sub(r"\1 ואת ", rules)
        instruction = _STARTER_JOIN.sub(r"\1 ואת ", instruction)
    constraints = repository_constraints(_page_requirements(rules) if same_artifact or fresh_page else text)
    if _illustrative(_REQUEST.sub("", _QUOTES.sub("…", text))):
        # A classifier can distinguish a question from an ambiguous example.
        # It cannot turn an example or future intent into authority to edit.
        if mode == "auto" and check_workspace and constraints.only:
            return DeliveryIntent(confirm_scoped_edit=True, illustrative=True)
        return DeliveryIntent(discussion=True)
    # Only a caller that separately checks the project can resolve a missing
    # repository noun. A file limit alone is never an instruction to edit.
    scoped_target = (check_workspace and mode == "auto" and bool(constraints.only) and not constraints.blocked
                     and not (repository or _REPO.search(sentences[0])) and "?" not in instruction)
    confirm_edit = False
    if scoped_target and edit_directive and (not re.match(_ONLY, sentences[0], re.I) or _BODY_OBJECT.match(sentences[0])):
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
            if index and _REPOSITORY_EDIT.match(clause) and (not re.match(_ONLY, clause, re.I) or _BODY_OBJECT.match(clause)):
                repository_edit = True
                confirm_edit = scoped_target
                break
            if ":" in clause:
                break
    if constraints.scoped:
        if (mode == "auto" and check_workspace and not prefaced and not repository_edit
                and not _MANAGED_EDIT.match(directive) and not _BUILD_DIRECTIVE.match(directive)
                and _preserved_repository_request(instruction, constraints)):
            return DeliveryIntent(confirm_scoped_edit=True)
        if (mode == "auto" and check_workspace and constraints.only and not constraints.blocked
                and not prefaced and "?" not in text and not _CONDITIONAL_EDIT.search(text)
                and not _DEFER_SOURCE.search(text) and (prefix := _TOOL_PREFIX.match(instruction))
                and _REPOSITORY_EDIT.match(instruction[prefix.end():])
                and not re.match(_ONLY, instruction[prefix.end():], re.I)):
            return DeliveryIntent(confirm_scoped_edit=True)
        if (check_workspace and mode == "auto" and not constraints.blocked and constraints.fixed_signature
                and _leading_module(unquoted) == constraints.only[0]):
            return DeliveryIntent(confirm_scoped_edit=True)
        if (mode in {"auto", "engineering"} and not prefaced and not repository and not repository_edit
                and _profile_already_protects(instruction, constraints, profile)):
            return DeliveryIntent(mode="engineering")
        if (constraints.blocked or mode not in {"auto", "repository"}
                or not (repository_edit or mode == "repository" and edit_directive)
                or _MANAGED_EDIT.match(directive)
                or _BUILD_DIRECTIVE.match(directive) and not (repository_edit and constraints.only)):
            return _unresolved_edit(instruction)
        if confirm_edit:
            # A later imperative in an unscoped narrative could be an
            # illustration. Require the semantic decision as well.
            return DeliveryIntent(confirm_scoped_edit=True)
        return DeliveryIntent(mode="repository")
    if constraints.blocked:
        if (mode == "auto" and current_page and local_page and _EDIT.match(instruction)
                and guarded_page_edit(text)):
            return DeliveryIntent(follows_project_work=True, artifact_scope_needed=True)
        if (mode == "auto" and local_page and (same_artifact or _PAGE_EDIT.match(instruction))
                and _display_only_constraint(rules)):
            return DeliveryIntent(follows_project_work=True, artifact_scope_needed=True)
        return _unresolved_edit(instruction)
    if _BUILD_DIRECTIVE.match(directive) and web_builds.requested(instruction) and not repository_edit:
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
    if same_artifact or footer_addition(text):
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
    text = _QUOTES.sub("…", prompt.lstrip().replace("’", "'"))
    directive, _ = _directive(text)
    if not _CHECK_REQUEST.match(directive):
        return False
    # A ban on changing a specific object does not cancel a separate repair.
    # Keep unrecognized and project-wide prohibitions in force.
    _, check = _after_check(directive)
    restrictions = _PRESERVE.sub(" ", text) if check and check["workspace"] else text
    return bool((_NO_MUTATION.search(restrictions) or _CHECK_ONLY.search(text))
                and not (_ACKNOWLEDGE_ONLY.search(text) or _ACKNOWLEDGE_FUTURE.search(text)
                         or _NO_RUN.search(text) or _OTHER_SCOPE.search(text) or _DEFER_EDIT.search(text)
                         or _ILLUSTRATION.match(_REQUEST.sub("", text))))


def short_factual_question(prompt: str) -> bool:
    """Skip software classification for a single bounded fact question and answer format."""
    question, marker, suffix = prompt.strip().partition("?")
    return bool(marker and _FACT_QUESTION.fullmatch(question + marker)
                and (not suffix.strip() or _FACT_REPLY.fullmatch(suffix.strip().removesuffix(".")))
                and not (_SOFTWARE_SURFACE.search(question) or _FACT_ACTION.search(question)))


def prose_intent(prompt: str) -> str | None:
    """Return a prose request, an ambiguous noun compound, or no additional signal."""
    text = _QUOTES.sub(" ", prompt)
    if _SOFTWARE_SURFACE.search(text):
        return None
    last = re.split(r"[.!?]\s+|\n+", text.strip())[-1]
    request = re.match(
        r"^(?:(?:please|בבקשה)\s+)?(?:write|draft|rewrite|compose|ת?כת(?:וב|בי)|ת?נסח[וי]?|תן|תני)\s+"
        r"(?:[\w'-]+\s+){0,5}(?:(?P<english>message|letter|note|email|reply|text)|הודעה|מכתב|נוסח|תגובה|ניסוח)\b",
        last, re.I)
    if not request:
        return None
    # An English noun may instead modify the thing to build. Let the intent
    # classifier inspect the complete request before choosing a route.
    if request["english"] and not re.match(
            r"\s*(?:$|[.,:!?]|(?:to|for|from|with|of|in|about|that|asking|without)\b)", last[request.end():], re.I):
        return "ambiguous"
    return "prose"


def project_recall_question(prompt: str) -> bool:
    """A topic followed by one question about a past choice is not a work order."""
    text = prompt.strip()
    topic = _RETURN_TO_TOPIC.match(text)
    if not topic or len(text) > 320 or _COMPOUND_TOPIC.search(text) or _FACT_ACTION.search(text):
        return False
    question, mark, suffix = text[topic.end():].partition("?")
    return bool(mark and not suffix.strip() and _PAST_CHOICE.search(question)
                and re.fullmatch(r"(?:what|which|who|where|when|מה|מהו|מהי|איז[הו]|אילו|מי|מתי|היכן|איפה)\s+"
                                 r"[^.!?;:\r\n]{2,150}", question, re.I))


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
        if (_BUILD_DIRECTIVE.match(directive) or _SAME_ARTIFACT.match(directive)
                or likely_delivery_request(clause, current_artifact=current_artifact)
                or _EDIT.match(directive) and (current_artifact or _PROJECT_TARGET.search(directive))):
            return True
    return False
