"""Script-boundary checks for generated Hebrew prose."""

import re


# Inspect generated prose only. Preserve literal Markdown code and URL destinations.
_LITERAL = re.compile(r"(`+).*?\1|(?:https?://|www\.)[^\s<>]+|\]\([^)]*\)", re.DOTALL)
_WORD = re.compile(r"(?:[^\W\d_]|[\u0591-\u05bd\u05bf-\u05c7])+")
_HEBREW = re.compile("[א-ת]")
_PREFIXED_LATIN = re.compile(r"(?:ו?[בלמכשה]|ו)[A-Za-z]{2,}")
_QUESTION_REQUEST = r"שאל(?:י|ו)? אותי בעברית שאלה (?:קצרה|אחת)\b"
_CLARIFICATION = re.compile(
    r"(?:^|(?<=[.!?\n]))\s*" + _QUESTION_REQUEST + r"[^.!?\n\"״]*[.!?]?\s*\Z"
)
_MISSING_DETAIL_REQUEST = re.compile(
    _QUESTION_REQUEST + r"(?: כדי להשלים את (?:הפרט החסר|הפרטים החסרים))?[.!?]?"
)
_MISSING_DATE_AND_TIME = re.compile(
    r"(?:^|(?<=[.!?\n]))\s*לא (?:נתתי|ציינתי) "
    r"(?:(?:זמן|שעה) (?:או |ו)תאריך|תאריך (?:או |ו)(?:זמן|שעה))\.\s*\Z"
)


def requests_hebrew_clarification(goal: str) -> bool:
    return bool(_CLARIFICATION.search(goal))


def date_and_time_question(goal: str) -> str | None:
    clarification = _CLARIFICATION.search(goal)
    if (clarification and _MISSING_DETAIL_REQUEST.fullmatch(clarification[0].strip())
            and _MISSING_DATE_AND_TIME.search(goal[:clarification.start()])):
        return "מה התאריך והשעה המתאימים?"
    return None


def mixed_words(text: str, goal: str, *, hebrew_prose: bool = False) -> list[str]:
    supplied = set(_WORD.findall(goal))
    found = []
    for word in _WORD.findall(_LITERAL.sub(" ", text)):
        # Hebrew conjunctions and prepositions can attach to Latin names.
        if word in supplied or (not hebrew_prose and _PREFIXED_LATIN.fullmatch(word)):
            continue
        foreign = any(char.isalpha() and not _HEBREW.fullmatch(char) for char in word)
        if foreign and (hebrew_prose or _HEBREW.search(word)) and word not in found:
            found.append(word)
    return found
