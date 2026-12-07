"""Script-boundary checks for generated Hebrew prose."""

import re


# Inspect generated prose only. Preserve literal Markdown code and URL destinations.
_LITERAL = re.compile(r"(`+).*?\1|(?:https?://|www\.)[^\s<>]+|\]\([^)]*\)", re.DOTALL)
_WORD = re.compile(r"[A-Za-zא-ת\u0591-\u05bd\u05bf-\u05c7]+")
_LATIN = re.compile("[A-Za-z]")
_HEBREW = re.compile("[א-ת]")
_PREFIXED_LATIN = re.compile(r"(?:ו?[בלמכשה]|ו)[A-Za-z]{2,}")


def mixed_words(text: str, goal: str) -> list[str]:
    supplied = set(_WORD.findall(goal))
    found = []
    for word in _WORD.findall(_LITERAL.sub(" ", text)):
        # Hebrew conjunctions and prepositions can attach to Latin names.
        if word in supplied or _PREFIXED_LATIN.fullmatch(word) or not (_LATIN.search(word) and _HEBREW.search(word)):
            continue
        if word not in found:
            found.append(word)
    return found
