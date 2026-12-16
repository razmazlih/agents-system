"""Screen decoded public search terms and link components before any provider sees them."""

import re


_PRIVATE_PARAMETER = re.compile(r"auth|token|secret|passw(?:or)?d|signature|credential|session|"
                               r"(?:^|[-_])(?:key|sig|code|sid|email|phone|mobile|otp|passcode)(?:$|[-_])|(?:api|access)key", re.I)
_PRIVATE_FIELD_END = re.compile(rf"(?:{_PRIVATE_PARAMETER.pattern})\Z", re.I)
_FIELD_INDEX = re.compile(r"""\[['"]?([\w.-]*)['"]?\]""")
_ASSIGNMENT = re.compile(
    r"""(?<![\w.-])([\w.-]+)\]?(?:(?P<binding>["']?\s*=(?!=)|["']\s*:|:(?=\S))|["']?\s*[:/](?=\s*\S))""")
_FIELD_WORDS = re.compile(r"[_-]+|(?<=[a-z])(?=[A-Z])")
_CONTACT_FIELD = re.compile(
    r"\b(?:address|passport|surname|forename|email|mobile|phone|birth|patient|passenger|residence|postcode)\b", re.I)
_EMAIL_ADDRESS = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
_KEY_VALUE = re.compile(r"(?:^|[^\w])(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{12,}|"
                        r"github_pat_[A-Za-z0-9_]{12,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)", re.I)
_OPAQUE_PARAMETER = re.compile(r"[a-fA-F0-9]{32,}|[A-Za-z0-9_+/=-]{48,}")

# A field carrying data is distinct from a question about account fees,
# authentication or cookie policies. Apply the same shapes to prose and URLs.
_REFERENCE_FIELD = (
    r"(?:(?:booking|reservation|appointment|ticket)[ ._-]?(?:ref(?:erence)?|code|id|number)|"
    r"record[ ._-]?locator|pnr|(?:קוד|מספר|מזהה|אסמכת[אה]) ה?(?:הזמנה|כרטיס))"
)
_PERSON_FIELD = (
    r"(?:(?:patient|contact|customer|client|first|last|given|family|full|sur)[ ._-]?name|"
    r"name[ ._-](?:first|last|given|family|full|sur)|"
    r"date[ ._-]?of[ ._-]?birth|birth[ ._-]?date|שם (?:פרטי|משפחה))"
)
_IDENTITY_FIELD = re.compile(rf"\b(?:{_PERSON_FIELD}|{_REFERENCE_FIELD})(?=\.|\Z)", re.I)
_ASSIGNED_DATA = re.compile(
    rf"(?:^|[\W_])(?:{_PERSON_FIELD}|{_REFERENCE_FIELD}|(?:pass[ _-]?code|otp)(?=\s*[:=])|"
    r"(?:set[-_ ])?cookies?|authorization|(?:access[-_ ])?token|access[-_ ]?key(?=\s*[:=])|session(?:id)?|sid|"
    r"(?:account|customer|member|user|client)[ _-]?(?:id|number|no)|"
    r"(?:patient|contact|(?:איש|אשת) ה?קשר)(?=\s*[:=])|"
    r"שם ה?(?:מטופל|לקוח|מנוי)(?:ה|ת)?|"
    r"(?:personal|private) (?:notes?|address|details)|home address|dob|"
    r"(?:מזהה|מספר) ה?(?:לקוח|מנוי|חשבון)|עוגיי?ה|(?:פתק|הערה|הודעה|הערות) אישי(?:ת|ות)?|כתובת מגורים|תאריך לידה)"
    r"""\]?["']?\s*[:=/]\s*\S""", re.I)
# Compact locator values may be dictated or pasted in lower case. Keep
# longer prose about a reference eligible unless there is a binding cue.
_REFERENCE_VALUE = re.compile(
    rf"(?<!\w){_REFERENCE_FIELD}(?:\s*#\s*\w|\s+[a-z]{{4,6}}\b(?!(?:\s+\w+){{2}})|"
    rf"\s+(?-i:[A-Z]{{4,24}}\b|[A-Z]{{2,3}}(?=\s*(?:$|[?.!,;&/])))|"
    rf"\s+(?:is|הוא|היא)\s+(?!(?:required|needed|mandatory|optional)\b)\w)|"
    rf"\b(?:using|with|under|via|לפי|עם|באמצעות)\s+(?:(?:this|the|a|flight)\s+){{0,2}}{_REFERENCE_FIELD}\s+[\w-]{{2,}}", re.I)
_LABELED_ID = re.compile(
    rf"(?<!\w)(?:{_REFERENCE_FIELD}|otp|pass[ _-]?code|"
    r"(?:accounts?|customers?|clients?|passport|member|user|patient)(?:[ _-]?(?:id|number|no\.?|ref(?:erence)?))?|"
    r"(?:tracking|bookings?|orders?|invoices?|receipts?|session)(?:[ _-]?(?:id|number|ref(?:erence)?)|(?=\s*[:#=/]))|"
    r"[והלבכמ]?(?:חשבון|לקוח|דרכון|תעודת זהות|מנוי|הזמנה|ת[.״\"]?ז)(?: (?:מספר|מזהה))?|"
    r"date of birth|dob|תאריך לידה)"
    r"(?:\s*[:#=/]\s*|\s+)(?=[\w./-]{3})(?=[\w.-]{0,30}\d)", re.I)
# The same request can arrive as prose or inside a URL query. Hold an
# ambiguous beneficiary after a service or at the end of a lookup. A service
# name inside the phrase itself can instead be the topic of the question.
VISITOR_INFO = re.compile(
    r"\b(?:opens?|closes?|hours|times?|schedule|admission|prices?|costs?|tickets?|fee|availability|"
    r"ימים|בימי|שעות|שעה|שעת|תאריך|כרטיסים|לוח|זמני|[הבמ]?(?:כניסה|פתיחה|סגירה|מחיר|קבלה)|"
    r"נפתח(?:ת|ים|ות)?|נסגר(?:ת|ים|ות)?|פתוח(?:ה|ים|ות)?|סגור(?:ה|ים|ות)?)\b", re.I,
)
_NAMED_RECIPIENT = re.compile(
    r"\b(?:patient|visitor|child|student|guest|customer|client)\s+(?:named|called)\s+[\w'-]+|"
    r"\b(?:patient|[לבה]?ה?מטופל(?:ת)?)\s+(?:[\w׳'-]+\s+){1,2}(?:with|who|whose|after|before|עם|אחרי|לאחר|לפני)\b|"
    r"\b(?:(?:עבור|למען|של) ה?מטופל(?:ת)?|למטופל(?:ת)?)\s+(?!(?:עם|בלי|ללא)\b)[א-ת׳'-]+\s+[א-ת׳'-]+\b|"
    r"\b(?:named|called)\s+[\w'-]+(?:\s+[\w'-]+){0,3}\s+(?:who|whose|with)\b|"
    r"\b(?:(?:עבור|למען)\s+[א-ת]+|ל[א-ת]+)\s+בשם\s+[\w׳'-]+(?:\s+[\w׳'-]+){0,3}\s+(?:עם|ש[א-ת]+)\b|"
    r"\b(?:for|to|עבור|למען)\s+[\w׳'-]+(?:\s+[\w׳'-]+){0,2},\s*(?:who|whose|ש[א-ת]{3,})\b")
_PATIENT_NAME = re.compile(r"\b(?i:patient)\s+(?:[A-Z][a-z'’-]+\s+)[A-Z][a-z'’-]+\b")
_BENEFICIARY = re.compile(
    r"\b(?:(?:for|of|to|about)\s+(?:the\s+)?patient|(?:עבור|של|על|לגבי)\s+ה?מטופל(?:ת)?)\s+"
    r"(?!(?:with|without|עם|ללא|בלי)\b)[^\W\d_][\w׳'’-]*\s+[^\W\d_][\w׳'’-]*\b", re.I)
_PERSONAL_DETAIL = re.compile(
    r"\b(?:for|about|with|of)\s+(?:(?:a|the)\s+)?(?:[\w'-]+\s+){1,2}"
    r"[A-Z][a-z'’-]+\s+[A-Z][a-z'’-]+\s+(?:with|who|whose|after|before)\b|"
    r"\b(?:[והלמכ]?לקוח(?:ה)?|[והלמכ]?נוסע(?:ת)?|[והלמכ]?ילד(?:ה)?|[והלמכ]?מטופל(?:ת)?)\s+בשם\s+\w|"
    r"\b(?i:surname|forename|last name|first name|שם משפחה|שם פרטי)\s+[^\W\d_]+(?=\s*(?:$|[?.!,;&/]))")
_ATTACHED_VALUE = re.compile(
    r"\b(?i:using|under|via|with|according to|לפי|על פי|באמצעות|עם)\s+"
    r"(?:[\w'׳-]+\s+){0,5}(?:[^\W\d_]+\s*:\s*\w+|[A-Z\d]{4,}|"
    r"(?i:מס[׳']|מזהה|מספר|קוד|שם|כתובת|رقم)\s+(?:[\w'׳-]+\s+){0,2}[\w-]+)(?=\s*(?:$|[?.!,;&/]))")
_CONTACT_OR_PAYMENT = re.compile(
    r"(?<!\w)(?:(?:card ending(?: in)? |[להב]?כרטיס (?:ה|ש)?מסתיים ב[־ -]?)\d{4}|"
    r"\+\d{1,3}(?:[ .()-]?\d){7,14}|0(?:5\d|[23489])[-_. ]?\d{3}[-_. ]?\d{4}|"
    r"(?:\+?1[- .]?)?\(?\d{3}\)?[- .]\d{3}[- .]\d{4}|"
    r"(?:\d{4}[ -]){3}\d{4}|\d{4}[ -]\d{6}[ -]\d{5}|[3-6]\d{14,18}|"
    r"[a-z]{2}\d{2}(?=[ -]?[a-z\d]{0,4}[ -]?\d)(?:[ -]?[a-z\d]{4}){3,7}(?:[ -]?[a-z\d]{1,3})?)(?!\w)", re.I)
# A credential-bearing operation followed by a value, or an identified
# person's records. Public landing pages and ordinary article slugs stay valid.
_PRIVATE_PATH = re.compile(
    r"(?:^|/)(?:(?:reset[-_/]?password|password[-_/]?reset|magic[-_]?link|api[-_]?key|access[-_]?token|"
    r"signed|passcode|otp)/[^/]+|private/[^/]+/[^/]+|"
    r"(?:users?|patients?|customers?|members?)/[^/]+/(?:appointments?|bookings?|payments?|records?|messages?|"
    r"orders?|billing|history)(?:/|$))", re.I)


def _private_assignment(text: str) -> bool:
    """Inspect just the assigned field, including nested and matrix parameters."""
    if "=" not in text and ":" not in text and "/" not in text:
        return False
    if "[" in text:
        text = _FIELD_INDEX.sub(r".\1", text)
    for field in _ASSIGNMENT.finditer(text):
        # Keep nesting distinct from words within a key. A field in a path
        # can identify a person, unlike a bare value or a longer article slug.
        name = field[1]
        words = _FIELD_WORDS.sub(" ", name)
        if _IDENTITY_FIELD.search(words):
            return True
        # An ordinary path segment or a prose label such as "code: 404"
        # alone is insufficient evidence of a credential assignment.
        # Withhold nested records regardless of the names or language of their
        # fields. Simple public filters and unbound field names still work.
        if field["binding"] and ("." in name.rstrip(".") or _CONTACT_FIELD.search(words) or _PRIVATE_FIELD_END.search(name)
                                 or any(_PRIVATE_PARAMETER.fullmatch(word) for word in re.split("[ .]", words))):
            return True
    return False


def carries_private_data(value: str) -> bool:
    """Check decoded public data without returning the matching values to callers."""
    fields = value.replace("+", " ")
    service = " " in fields and VISITOR_INFO.search(fields)
    recipient = " " in fields and any(
        not fields[item.end():].strip(" \t.?!,;") and not VISITOR_INFO.search(item[0])
        for item in _BENEFICIARY.finditer(fields))
    # Pasted records (including encoded ones in URLs) are data. An unknown key or
    # writing system must not make a nested object safe to forward as free text.
    return bool("{" in fields and (":" in fields or "=" in fields)
                or "@" in value and _EMAIL_ADDRESS.search(value)
                or _KEY_VALUE.search(value) or _CONTACT_OR_PAYMENT.search(value)
                or _PERSONAL_DETAIL.search(fields) or _ATTACHED_VALUE.search(fields)
                or _NAMED_RECIPIENT.search(fields.casefold().replace("’", "'")) or _PATIENT_NAME.search(fields)
                or recipient or service and _BENEFICIARY.search(fields, service.end())
                or _ASSIGNED_DATA.search(fields) or _LABELED_ID.search(fields)
                or _REFERENCE_VALUE.search(fields) or _private_assignment(fields)
                or "/" in fields and _PRIVATE_PATH.search(fields))


def private_parameter(name: str, value: str) -> bool:
    return bool(_PRIVATE_PARAMETER.search(name) or _OPAQUE_PARAMETER.search(value) or carries_private_data(value))
