"""Recognize software deliverables in the user's instruction, without granting capabilities."""

from dataclasses import dataclass
import re

from execution.protocol import ExecutionError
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
    r"\b(?:(?:(?:in|inside) )?(?:this|the|my|our|a) (?:(?:multi-file|current) )?(?:repository|repo|codebase)|"
    r"ב(?:תוך )?(?:ה?מאגר(?: הקוד)?|ה?ריפו|ה?קוד)(?: (?:הזה|שלי|שלנו|הפרויקט))?)\b", re.I,
)
_REPO_DECLARATION = re.compile(
    r"^(?:יש ב[^.!?\n:]{2,75} (?:באג|תקלה|כשל)|there is (?:a bug|a defect|a regression) in [^.!?\n:]{2,75})\.\s+",
    re.I,
)
_LEADING_CONTEXT = re.compile(r"^(?:(?:for|in|inside)\s+|[בל](?=\w))[^,\n.!?;:\"" r"“”>`]{1,80},\s*", re.I)
_REPOSITORY_EDIT = re.compile(
    r"^(?:(?:find and |מצא ו)?(?:fix|repair|תקן|תקני|תתקן|תתקני)|refactor|update|implement|modify|extend|עדכן|שנה|ממש)\s+",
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
# Original tests are already immutable in the repository broker. A prohibition
# scoped to those tests is compatible with an independent edit directive. Only
# remove a complete, unambiguous constraint when checking for broader bans.
_TEST_CONSTRAINT = re.compile(
    r"\b(?:(?:(?:do not|don't|never) (?:modify|edit|change)|without (?:changing|editing|modifying)) "
    r"(?:(?:the|any|original|existing|current|protected) ){0,3}(?:tests|test suite)"
    r"|(?:השאר|השאירי|הותר) (?:את )?(?:(?P<default>[\w -]{1,80}) כברירת מחדל ואת )?"
    r"ה?בדיקות(?: ה?(?:קיימות|מקוריות))? (?:בלי|ללא) שינוי(?:ים)?)"
    r"\s*[.!?]?\s*\Z", re.I,
)
# Recognize an explicit partition of existing files. A literal target can
# narrow an inspected inventory. It must never become a creation permission.
_LITERAL_FILE = r"[\w/-][\w./-]{0,171}\.[a-z0-9]{1,7}"
_FILE_PARTITION = re.compile(
    rf"(?:^|(?<=[.!?;\n]))[ \t]*(?:(?:edit|change|modify|update) only |(?:שנה|עדכן|ערוך) רק (?:את )?)"
    rf"(?P<target>{_LITERAL_FILE})(?:,? and (?:keep|leave) | והשאר (?:את )?)"
    rf"(?P<keep>{_LITERAL_FILE}(?:(?:, | and | ואת ){_LITERAL_FILE}){{0,23}})"
    r" (?:unchanged|בלי שינוי|ללא שינוי)(?=[.!?;](?:\s|$)|\s*$)", re.I,
)
_OTHER_BAN = re.compile(
    r"\b(?:no|never|do not|don't|without|read[- ]only|discussion only|"
    r"אל|בלי|ללא|לא|לקריאה בלבד)\b", re.I,
)


def restricted_edit_path(prompt):
    """Only a distinct literal target in the user's own instruction is usable."""
    matches = list(_FILE_PARTITION.finditer(_QUOTES.sub("…", prompt.lstrip().replace("’", "'"))))
    if len(matches) != 1:
        return None
    match = matches[0]
    target = match["target"]
    if target.casefold() in re.split(r", | and | ואת ", match["keep"].casefold()):
        return None
    return target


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
_QUOTES = re.compile(QUOTED_EXAMPLE.pattern + r'|`[^`\n]+`', re.M)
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
    r"game\w*|tool\w*|automat\w*|files?|folder\w*|repo\w*|test\w*|bug\w*|"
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


def _directive(prompt):
    """Separate one bounded contextual phrase from the user's leading directive."""
    text = _REQUEST.sub("", prompt)
    preface = _LEADING_CONTEXT.match(text) or _REPO_DECLARATION.match(text)
    if preface:
        return _REQUEST.sub("", text[preface.end():]), bool(_REPO.search(preface[0]))
    return text, False


def delivery_intent(prompt, *, mode="auto"):
    text = prompt.lstrip().replace("’", "'")
    directive, repository = _directive(text)
    unquoted = _QUOTES.sub(lambda match: " " * len(match[0]), text)
    line = re.split(r"[.?!:;\n]", directive, maxsplit=1)[0]
    edit_directive = _REPOSITORY_EDIT.match(line)
    repository_edit = edit_directive and (repository or _REPO.search(_QUOTES.sub("", line)))
    future_note = _ACKNOWLEDGE_FUTURE.search(unquoted)
    acknowledge_later = future_note and (_EDIT.match(directive) is None
        and not any(_BUILD_DIRECTIVE.match(clause) or _EDIT.match(clause)
                    for sentence in re.split(r"[.!?;\n]+", unquoted[:future_note.start()])
                    if (clause := _REQUEST.sub("", sentence.strip()))))
    if (text.startswith(('>', '"', "'", '“', '‘', '```', '~~~')) or _DISCUSSION.match(directive)
            or _TEXT_ONLY.match(directive) or acknowledge_later or _ACKNOWLEDGE_ONLY.search(unquoted)
            or _SHORT_CREATIVE_REPLY.fullmatch(directive.strip().rstrip(".!?"))):
        return DeliveryIntent(discussion=True)
    scoped_edit = (mode in {"auto", "repository"} and (repository_edit or mode == "repository" and edit_directive)
                   and not (_MANAGED_EDIT.match(directive) or _BUILD_DIRECTIVE.match(directive)))
    if _FILE_PARTITION.search(unquoted):
        remaining = _FILE_PARTITION.sub(" ", unquoted)
        if (not scoped_edit or not restricted_edit_path(text) or _ADVICE.search(remaining)
                or _NO_MUTATION.search(remaining) or _OTHER_BAN.search(remaining)):
            return DeliveryIntent(discussion=True)
        return DeliveryIntent(mode="repository")
    if _ADVICE.search(unquoted) or _NO_MUTATION.search(unquoted):
        # Resolve the target before treating a test-only restriction as compatible.
        # Match the raw clause so a hidden quoted object cannot narrow a wider ban.
        constraint = _TEST_CONSTRAINT.search(text)
        if not scoped_edit or not constraint:
            return DeliveryIntent(discussion=True)
        remaining = unquoted[:constraint.start()].rstrip().rstrip(".!?;")
        if constraint["default"]:
            remaining += " " + constraint["default"]
        if (re.search(r"[.!?;](?:\s|$)|\n", remaining) or _ADVICE.search(remaining)
                or _OTHER_BAN.search(remaining)):
            return DeliveryIntent(discussion=True)
    if _MANAGED_EDIT.match(directive):
        return DeliveryIntent(mode="application", follows_project_work=True,
                              explicit_managed_edit=bool(_EXPLICIT_MANAGED_EDIT.search(directive)))
    if _BUILD_DIRECTIVE.match(directive):
        try:
            manifest, _ = standalone_manifest(directive)
        except (ExecutionError, InvalidReport):
            manifest = ()
        if manifest:
            return DeliveryIntent(mode="engineering")
    if _MANAGED.match(directive):
        return DeliveryIntent(mode="application")
    if (_WEBSITE.match(directive) or _SOURCE.match(directive) or _ENTRY_REQUEST.match(directive)
            or _DEMO_REQUEST.match(directive)):
        return DeliveryIntent(mode="engineering")
    if repository_edit:
        return DeliveryIntent(mode="repository")
    # A problem statement can identify the repository before a separate
    # instruction tells Relay to edit it.
    scope, separator, instruction = directive.partition(".")
    if (separator and _REPO.search(_QUOTES.sub("", scope))
            and _REPOSITORY_EDIT.match(_REQUEST.sub("", instruction.lstrip()))):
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


def capability_question(prompt: str) -> bool:
    text = prompt.strip().replace("’", "'")
    return bool(_CAPABILITY_QUESTION.fullmatch(text) or _EXPLICIT_CAPABILITY_ONLY.fullmatch(text))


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
