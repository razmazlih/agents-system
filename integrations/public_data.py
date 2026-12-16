"""Screen decoded public search terms and link components before any provider sees them."""

import re
import unicodedata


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
_PERSONAL_RECORD = r"(?:personal|medical|private)[ _-]?(?:notes?|address|details|records?)"
_IDENTITY_FIELD = re.compile(rf"\b(?:{_PERSON_FIELD}|{_REFERENCE_FIELD}|{_PERSONAL_RECORD})(?=\.|\Z)", re.I)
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
_TRANSACTION = r"(?:tracking|bookings?|orders?|invoices?|receipts?|session|reservations?|confirmation|appointments?|הזמנות|הזמנה)"
_LABELED_ID = re.compile(
    rf"(?<!\w)(?:{_REFERENCE_FIELD}|otp|pass[ _-]?code|"
    r"(?:accounts?|customers?|clients?|passport|member|user|patient)(?:[ _-]?(?:id|number|no\.?|ref(?:erence)?))?|"
    rf"{_TRANSACTION}(?:[ _-]?(?:id|number|ref(?:erence)?)|(?=\s*[:#=/]))|"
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
# Prose can also arrive in a decoded URL, including navigation and search
# results. An attributed recipient is not itself a public search term.
THIRD_PARTY = re.compile(
    r"\b(?:whose|on behalf of|accompanying|in the name of|belonging to|in favou?r of|"
    r"(?:registered|issued|assigned|given) (?:to|for)|"
    r"[והש]?(?:מלווה|מלווים|מלוות|מייצג(?:ת|ים|ות)?) את|[וה]?(?:בשמו של|בשמה של|מטעמו של|מטעמה של)|"
    r"[לבהש]?(?:מלווה|מייצג(?:ת)?) של|[א-ת]*רש(?:ומ[הת]?|ם|מ[וה]) על שם)\s+\w+|"
    r"\b[והש]?שייך(?:ת|ים|ות)? ל\w+|"
    r"\bש[א-ת]{2,}[הו] (?:לו|לה|להם|להן)\b|"
    r"\b[לבה]?[א-ת]{2,}\s+בשם\s+[א-ת׳'-]+\s+[א-ת׳'-]+\b")
_RECIPIENT_ROLE = r"(?:patient|visitor|child|student|pupil|guest|customer|client|passenger|travell?er|applicant)"
_PARTY = rf"(?:{_RECIPIENT_ROLE}|participant|attendee|beneficiary|rider|tenant|minor|resident|member|worker|employee)"
# A request for a service with a separate beneficiary can name either a
# public entity or a person. The original turn and decoded URL values must
# agree about whether an unattended lookup is safe.
_UNQUALIFIED_PARTY = re.compile(
    rf"\bfor\s+(?!(?:a|an|the|all|each|any|{_RECIPIENT_ROLE}s?)\b)([^\W\d_][\w'’-]*\s+"
    rf"(?!(?:and|or|of|in|on|with|without|for|{_RECIPIENT_ROLE}s?)\b)[^\W\d_][\w'’-]*)"
    r"\s+(?:in|on|at|after|before|who|when|with)\s+\w+|"
    r"\b(?:עם|עבור|לטובת|למען)\s+([א-ת׳'-]+\s+[א-ת׳'-]+)"
    r"(?=\s+(?:אחרי|לאחר|לפני|עם|בעת|כאשר)\s+|\s*[?!.]?$)", re.I)
GROUP_DETAIL = re.compile(r"עם [א-ת]+(?:ים|ות) ל[א-ת]+(?:ים|ות)[.?!]?$")
_NAMED_RECIPIENT = re.compile(
    rf"\b{_PARTY}\s+(?:named|called)\s+[\w'-]+|"
    r"\b(?:patient|[לבה]?ה?מטופל(?:ת)?)\s+(?:[\w׳'-]+\s+){1,2}(?:with|who|whose|after|before|עם|אחרי|לאחר|לפני)\b|"
    r"\b(?:(?:עבור|למען|של) ה?מטופל(?:ת)?|למטופל(?:ת)?)\s+(?!(?:עם|בלי|ללא)\b)[א-ת׳'-]+\s+[א-ת׳'-]+\b|"
    r"\b(?:named|called)\s+[\w'-]+(?:\s+[\w'-]+){0,3}\s+(?:who|whose|with)\b|"
    r"\b(?:(?:עבור|למען)\s+[א-ת]+|ל[א-ת]+)\s+בשם\s+[\w׳'-]+(?:\s+[\w׳'-]+){0,3}\s+(?:עם|ש[א-ת]+)\b|"
    r"\b(?:for|to|עבור|למען)\s+[\w׳'-]+(?:\s+[\w׳'-]+){0,2},\s*(?:who|whose|ש[א-ת]{3,})\b")
# Preserve the case distinction in running text. Title-cased public program
# names are ambiguous, while a person named after a role is private context.
_TITLE_WORD = r"[A-ZÀ-ÖØ-Þ](?:[^\W\d_]|['’-])+"
_NAME_PAIR = rf"{_TITLE_WORD}\s+{_TITLE_WORD}\b"
# An identifiable person can be the *condition* on a public question,
# independently of its subject. Check relationships in the original clause
# before extracting terms. Preserve questions about unnamed groups and places.
_WORD = r"[^\W\d_][\w'’׳-]*"
_PAIR = rf"{_WORD}\s+{_WORD}\b"
_RELATIVE = (r"(?:(?:step|grand)?(?:parent|father|mother|daughter|son|child)|siblings?|sister|brother|"
             r"aunt|uncle|niece|nephew|wife|husband|friend|caregiver|relative|partner|guardian|carer|"
             r"colleague|neighbor|neighbour|spouse|dependent)")
_PERSONAL_RELATION = re.compile(
    rf"\b(?:his|her|my|our)\s+{_WORD}\b|\btheir\s+{_RELATIVE}\b|"
    rf"\b(?:{_RELATIVE}\s+(?:named|called)|in the (?:care|custody|charge) of|living with|staying with|"
    rf"under the [\w-]+ of|on behalf of)\s+(?!after\b|a\b|the\b){_PAIR}|"
    rf"\b{_PAIR}['’]s\s+{_RELATIVE}\b|"
    rf"\b(?:for|with|about|to|of|if|when|while|given|because)\s+"
    rf"(?!(?:a|an|the|any|all|each|some|people|whoever|someone)\b){_PAIR}\s+"
    r"(?:who|has|had|was|needs?|aged?|under age|born|lives?|moved|suffers?|recently)\b|"
    r"\b(?:(?<!על )ש?שמ[וה]|בידי|ע[״\"]י)\s+\w+|"
    r"\b(?<!קרוי )(?<!קרויה )(?<!נקרא )(?<!נקראת )על שמ(?:ו|ה|ם|ן) של\s+\w+|"
    r"\b[ולבשמ]{0,2}(?:אח(?:ות)?|אב|אמ|אימ|חבר|זוג|אשת)(?:י|יו|יה|תו|תה|נו|כם|כן|ה)\b(?! (?:מועדון|קבוצה)\b)|"
    rf"\b[לו]ב(?:נ|ת)[וה]\s+{_PAIR}|"
    rf"\b[להוב]?(?:נכד|דוד|אחיי?(?:ן|נ(?:ית)?)|סב)(?:ת?[אוה])? של\s+{_PAIR}|"
    r"\b[הש]?(?:גר|גרה|מתגורר[ת]?|שוהה|נמצא[ת]?) עם\s+\w+|"
    r"\b[ולבמ]?(?:הוא|היא|שלו|שלה|שלכם|שלכן|שלהם|שלהן|בשבילו|בשבילה)\s+\w+",
    re.I,
)
_SUPPORTING_RECORD = re.compile(
    rf"\b(?:with|using|from|under|via|on|per|according to)\s+(?:(?:[\w'-]+)\s+){{0,4}}"
    rf"(?:of|signed by|written by|prepared by|provided by|sent by|received by|belonging to)\s+{_NAME_PAIR}|"
    rf"\b[בלמהו]?(?:ה)?(?:מכתב|אבחון|טופס|תעודת [א-ת]+|חשבון|תיק|פנייה|פניה|בקשה|אישור)\s+"
    rf"(?:של|ש[א-ת]{{3,}}|מאת)\s+{_PAIR}",
)
_HE_ACTOR = (rf"(?!(?:ה|[א-ת]+(?:ים|ות)\b|(?:עם|או|מי|פי|של|ללא|בלי|לפי|על)\b)){_WORD}\s+"
             rf"(?!(?:עם|או|את|ללא|של|בלי|לפי|על|בשנת)\b){_WORD}\b(?![״\"])")
_CONDITION = re.compile(
    rf"\b(?i:if|when|while|given|because|in case|assuming|as)\s+{_NAME_PAIR}\s+{_WORD}|"
    rf"\b(?i:for|with|about|regarding|concerning|alongside|after|before)\s+{_NAME_PAIR}"
    r"(?=\s+(?:with|before|after|when|whose|[a-z]+(?:ing|ed) (?:from|in|under|with|on|at|by|to))\b|\s*\()|"
    rf"\b(?:אם |כי |כאשר |כש|כל עוד |במקרה ש|בכך ש|לאחר ש){_HE_ACTOR}\s+{_WORD}|"
    rf"\b(?:עבור |לטובת |למען |לגבי |ל){_HE_ACTOR}\s+"
    r"(?:ש[א-ת]{2,}|אשר|[למ]?(?:בן|בת|בגיל|בגילאי)|לפני|לאחר|אחרי|ה[א-ת]{3,} עם|\()\b"
)
_ROLE_NAME = re.compile(
    rf"\b(?:(?i:patient)|{_PARTY})\s+(?:(?:[\w'-]+\s+){{0,5}}(?:with|of|by|for|to)\s+)?{_NAME_PAIR}")
# The personal association matters even when the document has no labelled
# field and the rest of the question only asks for public information.
_PERSONAL_ITEM = r"(?:documents?|tickets?|vouchers?|records?|referrals?|appointments?|permits?|certificates?|receipts?|bookings?|reports?)"
_ATTRIBUTED_ITEM = re.compile(
    rf"\b(?i:{_PERSONAL_ITEM})\s+(?:(?:[a-z]+ed\s+)?(?:of|from|for|to)|(?:[a-z]+ed|made) by|bearing the name)\s+{_NAME_PAIR}|"
    rf"\b(?i:with|via|using)\s+(?:(?:the|an?)\s+)?{_PERSONAL_ITEM}\s+of\s+\w+\s+\w+|"
    rf"\b{_NAME_PAIR}['’]s\s+(?:[\w'-]+\s+){{0,2}}{_PERSONAL_ITEM}\b|"
    r"\b[לבוה]?ה?(?:כרטיס|מסמך|אישור|תעודה|קוד|הזמנה|הפניה|רשומה|חסות[וה]?)\s+"
    r"(?:של|ש[א-ת]{3,})\s+[א-ת׳'-]+\s+[א-ת׳'-]+\b")
# A role can introduce a recipient even when the name is lowercase, in
# another script or surrounded by explanatory prose. Look for adjacent
# words rather than treating a prepositional phrase as an identity.
_PARTICIPANT = r"(?:מטופל|נוסע|תלמיד|לקוח|אורח|מועמד|סטודנט|מבקר|ילד)(?:ה|ת)?"
# Check a *bound* field, not a role used as a public audience filter. For
# paths require a typed identity component, not merely a section like /visitors.
_PERSON_KEY = (rf"(?:{_PARTY}|{_RELATIVE}|holder|owner|registrant|person|representative|recipient|"
               r"payer|custodian|contact|coordinator|companion|delegate)")
_HE_KEY = rf"(?:{_PARTICIPANT}|הורה|מלווה|פונה|מבקש[ת]?|מדרי(?:ך|כה)|אפוטרופוס|מוטב|מגישת? הבקשה|מקבל[ת]? השירות)"
# A bound actor can have one name, in any script or case. Match a
# role-bearing action here, not a sorting key that also ends in "By".
_PERSON_SLOT = re.compile(
    rf"\b(?:{_PERSON_KEY}|ה?{_HE_KEY}|display name|"
    r"(?:assigned|given|invited|issued|reserved|booked|registered|approved|referred|requested|submitted) "
    r"(?:by|to|for)|[א-ת]+ על ידי|יחד עם)$", re.I)
_TYPED_IDENTITY = re.compile(
    rf"\b(?:(?:{_PERSON_KEY}|legal|real) (?:name|identifier|id)|(?:home|mailing|billing) address|שם ה?{_HE_KEY}|"
    r"(?:request|message) (?:body|payload)|(?:גוף|תוכן) ה?(?:בקשה|הודעה))$", re.I)
_ASSIGNED_PERSON = re.compile(
    rf"\b(?:{_PERSON_KEY} name|שם ה?{_HE_KEY}|ה?{_HE_KEY}(?=\s*[:=])|{_PERSON_KEY}(?=\s*:))\s*[:=]\s*\S", re.I)
_GROUP_FLAG = re.compile(r"(?:true|false|all|[01])(?=[&;]|$)", re.I)
_RECIPIENT_WORD = (r"(?!(?:with|without|at|on|in|for|to|of|by|from|and|or|under|over|the|a|an|"
                   r"עם|ללא|בלי|או|אחרי|לפני|על|של|ליד)\b)[^\W\d_][\w׳'’-]*")
_INDIVIDUAL = rf"(?!(?:(?:{_PARTY}|{_RELATIVE}|adult|volunteer)s|children)\b){_RECIPIENT_WORD}"
_NAMED_ASSOCIATE = re.compile(
    rf"\b(?i:(?:{_RELATIVE} of|in the company of|(?:accompanied|escorted|supervised|represented) by|"
    rf"(?:listed|registered) as)\s+(?!(?:their|other)\b){_INDIVIDUAL}\s+{_INDIVIDUAL})\b|"
    rf"\b{_NAME_PAIR} (?i:is (?:the |an? )?(?:[\w-]+ )?{_RELATIVE})\b|"
    rf"\b(?i:(?:{_PERSON_KEY}|caretaker)(?:['’]s name)? is) {_NAME_PAIR}\b")
_BENEFICIARY = re.compile(
    rf"\b(?:(?:for|of|to|about)\s+(?:(?:the\s+)?patient|(?:an?\s+)?{_PARTY})"
    rf"(?P<association>\s+(?:[\w'’-]+\s+){{1,4}}(?:with|by))?|"
    rf"(?:(?:עבור|לטובת|למען|של|על|לגבי)\s+ה?|ל){_PARTICIPANT})"
    rf"\s+{_RECIPIENT_WORD}\s+{_RECIPIENT_WORD}\b", re.I)
# An extra participant can be the object of a relationship, not necessarily
# a labelled field. Keep the relation and its arguments together when
# inspecting a question or a decoded URL. A quoted record is still private.
_REPRESENTATION = re.compile(
    rf"\b(?:representing|acting (?:as|for)|in (?:the )?(?:place|care|custody) of|instead of|"
    rf"(?:benefit|care|guardian|proxy|representative|delegate|escort|guarantor|associate|family|agent|"
    rf"supervision|intermediary) (?:for|of|to|by))\s+{_PAIR}|"
    rf"\b(?:[והלבכמ]?(?:נציג[תה]?|שליח[הת]?|אפוטרופוס|אחראי[ת]?|מיופ[הת] כוח|משפחה) (?:של|על)|"
    rf"[כלב]קרוב[הת]? של|"
    rf"בליווי|ב?יחד עם|בנוכחות|מטעם|בשם|במקום|בשביל|בהשגחת|בייצוג|בתיווך של|"
    rf"[בלה]?(?:השגחה|ליווי|המלצה|אישור[וה]?|היתר|הסכמה) (?:של|מאת)|"
    rf"באחריות|ש?(?:מלווה|מיוצג[ת]?) על ידי|עם (?:ה(?:אפוטרופוס|מלווה)|ה?(?:אבא|אי?מא|סבת?א|דודת?[וה]))|"
    rf"ב[ןת] הזוג של|[של]?מי שמכונה|identified as)\s+{_PAIR}\b", re.I)
_DESCRIPTOR = (r"(?!(?:at|in|on|by|of|and|near|from|for|a|an|the|latest|current|next|newest|most|named|called)\b)"
               r"[a-z-]+ ")
_AFFILIATION = re.compile(
    rf"\b(?:for|with|to|including|if|where|while|under|as) (?:an? |the )?"
    rf"(?:{_DESCRIPTOR}){{1,2}}{_NAME_PAIR}|"
    rf"\b(?:with|via|using|under|per|for|based on|according to) {_NAME_PAIR}['’]s [a-z]+|"
    rf"\b{_NAME_PAIR} (?:as|who|listed|acts?|with a|after the)\b|"
    rf"\b(?:with|from|per|on|based on|using|via|under|according to|following) (?:[a-z'-]+ ){{1,5}}"
    rf"(?:by|from|under|for|of|to) {_NAME_PAIR}|"
    rf"\b(?:עבור|לטובת|למען|בשביל|בנוגע ל|כאשר|כש|במידה ש)\s*"
    rf"ה(?![א-ת]+(?:ים|ות)\b)[א-ת]{{2,}} {_HE_ACTOR}|"
    rf"\b(?:ל|ה|עבור ה?)(?:{_PARTICIPANT}|משתתף|משתתפת|אדם|אישה|קטין|נער|חניך|חניכה|תושב|"
    rf"מנוי|מקבל[ת]? השירות|חבר מועדון|בעל ה[א-ת]+)[הת]? {_HE_ACTOR}|"
    rf"\b(?:לפי|על פי|על סמך|בצירוף|בכפוף|באמצעות|עם) (?!ה?(?:אתר|עמוד|דף)\b)(?:[א-ת'-]+ ){{1,4}}"
    rf"(?:של |מאת |עבור |מטעם |על שם |על ידי |ש[א-ת]{{3,}} ל){_HE_ACTOR}")
_PERSONAL_DETAIL = re.compile(
    r"\b(?:for|about|with|of)\s+(?:(?:a|the)\s+)?(?:[\w'-]+\s+){1,2}"
    r"[A-Z][a-z'’-]+\s+[A-Z][a-z'’-]+\s+(?:with|who|whose|after|before)\b|"
    r"\b(?:[והלמכ]?לקוח(?:ה)?|[והלמכ]?נוסע(?:ת)?|[והלמכ]?ילד(?:ה)?|[והלמכ]?מטופל(?:ת)?)\s+בשם\s+\w|"
    r"\b(?i:surname|forename|last name|first name|שם משפחה|שם פרטי)\s+[^\W\d_]+(?=\s*(?:$|[?.!,;&/]))")
_ATTACHED_VALUE = re.compile(
    r"\b(?i:using|under|via|with|according to|לפי|על פי|באמצעות|עם)\s+"
    r"(?:(?:the\s+)?[a-z]+\s+of\s+[A-Z][a-z'’-]+\s+[A-Z][a-z'’-]+\b|"
    r"(?:[\w'׳-]+\s+){0,5}(?:[^\W\d_]+\s*:\s*\w+|[A-Z\d]{4,}|"
    r"(?i:מס[׳']|מזהה|מספר|קוד|שם|כתובת|رقم)\s+(?:[\w'׳-]+\s+){0,2}[\w-]+)(?=\s*(?:$|[?.!,;&/])))")
_CONTACT_OR_PAYMENT = re.compile(
    r"(?<!\w)(?:(?:card ending(?: in)? |[להב]?כרטיס (?:ה|ש)?מסתיים ב[־ -]?)\d{4}|"
    r"\+\d{1,3}(?:[ .()-]?\d){7,14}|0(?:5\d|[23489])[-_. ]?\d{3}[-_. ]?\d{4}|"
    r"(?:\+?1[- .]?)?\(?\d{3}\)?[- .]\d{3}[- .]\d{4}|"
    r"(?:\d{4}[ -]){3}\d{4}|\d{4}[ -]\d{6}[ -]\d{5}|[3-6]\d{14,18}|"
    r"[a-z]{2}\d{2}(?=[ -]?[a-z\d]{0,4}[ -]?\d)(?:[ -]?[a-z\d]{4}){3,7}(?:[ -]?[a-z\d]{1,3})?)(?!\w)", re.I)
# A credential-bearing operation followed by a value, or an identified
# person's records. An untyped transaction key can be short and entirely
# alphabetic. Withhold ambiguous descendants, including public-looking slugs.
_PRIVATE_PATH = re.compile(
    rf"/[^/]+/[^/]+/{_PERSONAL_RECORD}(?:/|$)|"
    r"(?:^|/)(?:(?:reset[-_/]?password|password[-_/]?reset|magic[-_]?link|api[-_]?key|access[-_]?token|"
    r"signed|passcode|otp)/[^/]+|private/[^/]+/[^/]+|"
    rf"{_TRANSACTION}/[^/]+|"
    rf"(?:users?|accounts?|people|children|beneficiaries|recipients?|{_PARTY}s?)/[^/]+/"
    r"(?:appointments?|bookings?|payments?|records?|messages?|orders?|billing|history|receipts?|tickets?|"
    r"grades?|profile|details)(?:/|$))", re.I)


def _private_assignment(text: str) -> bool:
    """Inspect just the assigned field, including nested and matrix parameters."""
    if "=" not in text and ":" not in text and "/" not in text:
        return False
    if re.search(r"[\[(]\s*[\w.-]+\s*[:=]\s*\S+", text):
        return True
    if "[" in text:
        text = _FIELD_INDEX.sub(r".\1", text)
    for field in _ASSIGNMENT.finditer(text):
        # Keep nesting distinct from words within a key. A field in a path
        # can identify a person, unlike a bare value or a longer article slug.
        name = field[1]
        words = _FIELD_WORDS.sub(" ", name)
        if _IDENTITY_FIELD.search(words) or _TYPED_IDENTITY.search(words):
            return True
        # An ordinary path segment or a prose label such as "code: 404"
        # alone is insufficient evidence of a credential assignment.
        # Withhold nested records regardless of the names or language of their
        # fields. Simple public filters and unbound field names still work.
        if field["binding"] and ("." in name.rstrip(".") or _CONTACT_FIELD.search(words) or _PRIVATE_FIELD_END.search(name)
                                 or _PERSON_SLOT.search(words) and not _GROUP_FLAG.match(text, field.end())
                                 or any(_PRIVATE_PARAMETER.fullmatch(word) for word in re.split("[ .]", words))):
            return True
    return False


_DISPLAY_MARKS = re.compile(r"""(?<!\w)['"‘’“”«»]|['"‘’“”«»](?!\w)|[()\[\]]""")

# A qualifier may connect a record or participant to its owner several
# words away. Inspect both sides of each binding, including *inside* a
# longer question. A service name, capital letter or preposition alone
# does not identify a private party.
_REFERENCE_CONTEXT = re.compile(
    rf"\b(?:{_PERSON_KEY}|{_PERSONAL_ITEM}|{_TRANSACTION}|{_REFERENCE_FIELD}|"
    rf"reference|number|file|case|claim|application|code|form|card|"
    rf"[לבהמ]?(?:{_HE_KEY}|תיק|אישור|קוד|אסמכת[אה]|פניי?ה|טופס|מספר|בקשה|כרטיס))\b", re.I)
_MIXED_REFERENCE = re.compile(
    r"(?<!\w)(?=[a-z\d_-]{4,64}\b)(?=[a-z_-]{0,63}\d)(?=[\d_-]{0,63}[a-z])[a-z\d_-]{4,64}\b", re.I)
_ATTRIBUTION = re.compile(
    rf"\b(?=(?P<relation>(?i:by|with|for|under|to|of|from|named|called|alongside|accompanying|including)) "
    rf"(?P<subject>(?i:{_INDIVIDUAL} {_INDIVIDUAL})\b)|"
    rf"(?P<binding>של|מאת|לצד|ברשות|לגבי|עבור|לטובת|עם|אל) (?P<owner>{_HE_ACTOR}))")
_ROLE_CONTEXT = re.compile(
    rf"\b(?:{_PERSON_KEY}|someone|individual|family|household|volunteer|"
    rf"[בכלמה]?(?:{_HE_KEY}|אדם|מי|משפחה|זכא[ית]|ילדים|הורים|משתת[ףפ]ת?))\b", re.I)
_QUALIFIER = re.compile(
    r"\b(?:with|using|under|via|per|without|if|when|whose|including|alongside|"
    r"עבור|אם|כאשר|עם|בשביל|באמצעות|בצירוף|בזכות|ביחס|בהתאם|בקשר)\b", re.I)
_POSSESSOR = re.compile(rf"\b{_NAME_PAIR}['’]s (?P<item>[a-z]+)\b")
# A question about an author's published work can start with an
# interrogative "when". It is not an extra condition on a recipient.
_PUBLIC_WORK = re.compile(
    r"(?:(?:next|upcoming|latest|new|first|last) )?"
    r"(?:concert|show|gig|performance|exhibition|book|album|film|play)\s*[.?!]?$", re.I)
_BOUND_PERSON = re.compile(
    rf"(?i:{_ROLE_CONTEXT.pattern}) (?i:[a-z-]+ )?(?i:named|called|identified as) {_WORD}\b|"
    rf"(?i:{_ROLE_CONTEXT.pattern} {_INDIVIDUAL} {_INDIVIDUAL} (?:named|listed|recorded|registered)\b)|"
    rf"\bל(?:{_HE_KEY}|משתת[ףפ]ת?) ה[א-ת]{{2,}} {_HE_ACTOR}|"
    rf"\b(?i:an? [a-z-]+ [a-z-]+ (?:named|called|identified as)) {_NAME_PAIR}|"
    rf"\b(?i:provided|assuming|given) that {_NAME_PAIR} {_WORD}\b|"
    rf"\b(?:למי ש[א-ת]{{2,}}|[א-ת]+ ש[א-ת]{{2,}}) ל(?=[א-ת]{{2,}}\b){_HE_ACTOR}\b")


def _attributed_party(text, service):
    # Keep the window small around each candidate. An identifier may
    # precede its explanation, or follow a role with an intervening noun.
    for ref in _MIXED_REFERENCE.finditer(text):
        if _REFERENCE_CONTEXT.search(text[max(0, ref.start() - 48):ref.end() + 32]):
            return True
    for match in _ATTRIBUTION.finditer(text):
        secondary = service and service.end() < match.start()
        start = service.end() if secondary else 0
        lead = text[max(start, match.start() - 88):match.start()].strip()
        context = " ".join(lead.split()[-7:])
        role = _ROLE_CONTEXT.search(context)
        if match["owner"]:
            if (role or _QUALIFIER.search(context)) and match["binding"] in {"של", "מאת", "אל", "עם"}:
                return True
            if match["binding"] in {"לצד", "ברשות"}:
                return True
            if (secondary and match["binding"] == "של" and context
                    and not VISITOR_INFO.search(context.split()[-1])
                    and re.search(r"\b(?:של|[בכ]ש?[א-ת]{2,}$|ל[א-ת]{2,}(?:ות|ים|ום))\b", context)):
                return True
            continue
        relation = match["relation"].lower()
        if role and relation in {"by", "of", "to", "named", "called", "under", "for"}:
            return True
        if re.fullmatch(_NAME_PAIR, match["subject"]):
            if relation == "of" and re.search(r"\b(?:in|on|under) the [a-z-]+$", context):
                return True
            if role or _QUALIFIER.search(context) or relation in {"with", "alongside", "accompanying"}:
                return True
            if relation in {"by", "to", "for"} and re.search(r"\b[a-z]+ed$", lead):
                return True
    for match in _POSSESSOR.finditer(text):
        prefix = text[:match.start()].strip()
        if (re.fullmatch(r"when (?:is|was|will)", prefix, re.I)
                and _PUBLIC_WORK.fullmatch(text, match.start("item"))):
            continue
        if _QUALIFIER.search(prefix) or service and service.end() < match.start():
            return True
    return False


def _associated_person(fields):
    folded = fields.casefold().replace("’", "'")
    service = " " in fields and VISITOR_INFO.search(fields)
    recipient = " " in fields and any(
        item["association"] or not fields[item.end():].strip(" \t.?!,;") and not VISITOR_INFO.search(item[0])
        for item in _BENEFICIARY.finditer(fields))
    return bool(_PERSONAL_RELATION.search(fields) or _CONDITION.search(fields)
                or _REPRESENTATION.search(fields) or _AFFILIATION.search(fields) or _NAMED_ASSOCIATE.search(fields)
                or _SUPPORTING_RECORD.search(fields)
                or _PERSONAL_DETAIL.search(fields) or _ATTACHED_VALUE.search(fields) or _ATTRIBUTED_ITEM.search(fields)
                or THIRD_PARTY.search(folded) or _NAMED_RECIPIENT.search(folded) or _ROLE_NAME.search(fields)
                or recipient or service and _BENEFICIARY.search(fields, service.end())
                or " " in fields and (_BOUND_PERSON.search(fields) or _attributed_party(fields, service)))


def _normalized_fields(value):
    fields = unicodedata.normalize("NFKC", value).replace("+", " ")
    fields = re.sub("[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]", "", fields)
    return " ".join(fields.split())


def carries_private_data(value: str) -> bool:
    """Check decoded public data without returning the matching values to callers."""
    fields = _normalized_fields(value)
    # A quotation around a name changes its presentation, not its privacy.
    # Keep punctuation inside a name and always inspect the original too.
    words = " ".join(_DISPLAY_MARKS.sub(" ", fields).split())
    # Pasted records (including encoded ones in URLs) are data. An unknown key or
    # writing system must not make a nested object safe to forward as free text.
    return bool("{" in fields and (":" in fields or "=" in fields)
                or "<" in fields and re.search(r"<[\w:.-]+(?:\s+[^>]*)?>[^<]+</[\w:.-]+>", fields)
                or "@" in value and _EMAIL_ADDRESS.search(value)
                or _KEY_VALUE.search(value) or _CONTACT_OR_PAYMENT.search(value)
                or _associated_person(fields) or words != fields and _associated_person(words)
                or _ASSIGNED_DATA.search(fields) or _ASSIGNED_PERSON.search(fields) or _LABELED_ID.search(fields)
                or _REFERENCE_VALUE.search(fields) or _private_assignment(fields)
                or "/" in fields and _PRIVATE_PATH.search(fields))


# After a service, distinguish a public subject or audience from a second
# possible beneficiary. When ambiguous, ask for a standalone question.
_SERVICE_PARTY = re.compile(
    rf"\b(?:for|with) (?P<person>{_INDIVIDUAL} {_INDIVIDUAL})\b"
    rf"(?= [a-z]+ (?:a|an|the) | (?:and|from|who|this|next|last)\b|\s*[?!.]?$)|"
    rf"\b(?:לגבי |עבור |לטובת |עם |של |ל)(?P<he>{_HE_ACTOR})"
    rf"(?= (?:ו[א-ת]+|ב[א-ת]+|ש[א-ת]+|היום|מחר)\b|\s*[?!.]?$)", re.I)
_PUBLIC_SUBJECT = re.compile(
    r"\b(?:(?-i:[a-z]+(?:s|ing|tion))|[א-ת]+(?:ים|ות)|service|cent(?:er|re)|museum|hall|library|"
    r"park|gardens?|gallery|station|bridge|harbo[u]?r|school|hospital|university|"
    r"מוזיאון|ספריי?[הת]|אוניברסיטת|עיריית|תחנת|רכבת|נמל|משרד|מרכז|בית|גיל|כרטיס|כניסה)\b", re.I)
_PUBLIC_CREDIT = re.compile(
    r"\b[לבה]?(?:(?:יציר(?:ה|ות)|תערוכ(?:[הת]|ות)|מופע(?:ים)?|קונצרט(?:ים)?|הצג(?:ה|ות)|הופע(?:ה|ות))"
    r"(?: ה?(?:בא|קרוב|חדש)(?:ה|ים|ות)?)?|(?:מרכז|אתר|בית) ה[א-ת]+)$")
_AUDIENCE = re.compile(
    rf"(?:{_PARTICIPANT}|הור|עובד|חבר|בעל|בנ|תושב|זכא|מדריכ|צעיר)י [א-ת]+$|"
    r"(?:משפחה|קבוצה) ש[א-ת]+$")


def _service_recipient(text):
    service = VISITOR_INFO.search(text)
    # A bare two-word subject can be a public place. A separate unnamed
    # beneficiary after an already named service needs review.
    if service and (party := re.search(rf"\bfor\s+{_NAME_PAIR}\s*[?!.]?$", text)):
        if re.search(rf"\b(?:of|at|in|for|to)\s+{_NAME_PAIR}", text[:party.start()]):
            return True
    if service:
        for item in _SERVICE_PARTY.finditer(text, service.end()):
            words = item["person"] or item["he"]
            if item["he"] and item[0].startswith("של ") and _PUBLIC_CREDIT.search(text[:item.start()].rstrip()):
                continue
            if not (VISITOR_INFO.search(words) or _PUBLIC_SUBJECT.search(words) or _AUDIENCE.fullmatch(words)):
                return True
    return bool(service and any(not (VISITOR_INFO.search(party[0]) or GROUP_DETAIL.fullmatch(party[0]))
                                for party in _UNQUALIFIED_PARTY.finditer(text, service.end())))


def ambiguous_recipient(value: str) -> bool:
    text = _normalized_fields(value)
    words = " ".join(_DISPLAY_MARKS.sub(" ", text).split())
    return _service_recipient(text) or words != text and _service_recipient(words)


def private_parameter(name: str, value: str) -> bool:
    return bool(_PRIVATE_PARAMETER.search(name) or _OPAQUE_PARAMETER.search(value)
                or carries_private_data(value) or ambiguous_recipient(value))
