"""Select verbatim passages from already authorized conversation or memory records."""

import re

from .bilingual import translated_keywords
from .retrieval import QUESTION_WORDS, search_words, term_variant


# References describe the speaker of a passage, never its truth or authority.
_FIRST_TURN = re.compile(
    r"\b(?:(?P<reply>(?:your |the )?first (?:answer|reply|response)|התשובה הראשונה)"
    r"|(?:my |the )?first (?:message|question|prompt)|ה(?:הודעה|שאלה) הראשונה)\b", re.I)
_PREVIOUS_TURN = re.compile(
    r"\b(?:your (?:last|previous) (?:answer|reply|response)|my (?:last|previous) (?:message|question)|"
    r"ה(?:תשובה|הודעה|שאלה) הקודמת)\b", re.I)
_USER = re.compile(
    r"\b(?:did I (?:say|tell|write|specify|give|provide|decide)|I (?:said|wrote|told|gave)|"
    r"my (?:previous |last )?(?:message|question)|"
    r"ש?(?:אמרתי|כתבתי|ציינתי|נתתי)|ההודעה שלי|ה(?:הודעה|שאלה) הקודמת)\b", re.I)
_ASSISTANT = re.compile(
    r"\b(?:you (?:said|wrote|suggested)|did you (?:say|tell|write|suggest|recommend)|"
    r"your (?:last |previous |earlier )?(?:answer|reply|response|proposal)|"
    r"התשובה (?:הקודמת|שלך)|ש?(?:כתבת|הצעת|אמרת))\b", re.I)
_UPDATE = re.compile(r"^\s*(?:correction|update|תיקון|עדכון)\s*[:–—-]", re.I)


def turn_reference(text):
    """Return a speaker and first-turn flag, leaving ambiguous comparisons open."""
    if first := _FIRST_TURN.search(text):
        return ("assistant" if first["reply"] else "user"), True
    user, assistant = bool(_USER.search(text)), bool(_ASSISTANT.search(text))
    if user == assistant:
        return None, False
    return ("assistant" if assistant else "user"), False


class PassageQuery:
    def __init__(self, query):
        # A long pasted document often precedes the actual question. Bound both
        # ends and count unique terms so repeated background cannot drown it out.
        sample = query if len(query) <= 500 else query[:250] + "\n" + query[-250:]
        words = list(dict.fromkeys(word for word in search_words(sample) if word not in QUESTION_WORDS))
        if len(words) > 40:
            words = words[:20] + words[-20:]
        self.direct = frozenset(words)
        self.variants = {word: term_variant(word) for word in words}
        self.translations = frozenset(translated_keywords(words)) - self.direct
        self.role, self.first = turn_reference(sample)
        self.previous = bool(_PREVIOUS_TURN.search(sample))

    def score(self, text):
        return self._match(text)[0]

    def _match(self, text):
        if not self.direct:
            return 0, self.direct
        found = set(search_words(text))
        exact = self.direct & found
        matches = 2 * len(exact) + len(self.translations & found)
        missing = self.direct - found
        if not missing:
            return matches, exact
        variants = {alternate for word in found if (alternate := term_variant(word))}
        matches += sum(word in variants or self.variants[word] in found or self.variants[word] in variants
                       for word in missing)
        return matches, exact

    def turn_scores(self, rows):
        return [score for score, _ in self._turn_matches(rows)]

    def _turn_matches(self, rows):
        """A terse update or reply may omit the topic from the preceding user message.

        Propagate topical relevance only. Never merge speakers or treat a link as evidence.
        """
        user_score = 0
        for index, row in enumerate(rows):
            score, exact = self._match(row["content"])
            if row["role"] == "user":
                if _UPDATE.match(row["content"]):
                    score = max(score, user_score)
                user_score = score
            elif self.role == "assistant" and index and rows[index - 1]["role"] == "user":
                score = max(score, user_score)
            yield score, exact

    def relevance(self, role, score):
        """Among topical matches prefer user inputs unless asked for a model response."""
        return bool(score), role == (self.role or "user"), score

    def retention(self, rows):
        """Keep a recent user input per match pattern before repeating that pattern."""
        matches = list(self._turn_matches(rows))
        keep = set()
        if not (self.first or self.previous or self.role == "assistant"):
            # A short correction may repeat only the subject or inherit its score.
            # A single weak word variant does not justify reserving a slot.
            newest = {(score, exact): i for i, (score, exact) in enumerate(matches)
                      if score >= 2 and rows[i]["role"] == "user"}
            keep.update(newest.values())
        return [(i in keep, score) for i, (score, _) in enumerate(matches)]

    def priority(self, rows):
        """Use the same speaker and recency signal before and after budget reductions."""
        target = None
        if self.first or self.previous:
            indices = range(len(rows))
            target = next((i for i in (indices if self.first else reversed(indices))
                           if rows[i]["role"] == self.role), None)
        ranks = self.retention(rows)

        def rank(index):
            row = rows[index]
            keep, score = ranks[index]
            # For an elliptical follow-up with no topical match keep recency,
            # including the immediately preceding answer.
            return index == target, keep, self.relevance(row["role"] if score or self.role else None, score), index

        return sorted(range(len(rows)), key=rank, reverse=True)

    def excerpt(self, text, limit, *, utf8=True):
        """Use overlapping windows so matches near a boundary retain surrounding text."""
        data = text.encode() if utf8 else text
        if len(data) <= limit:
            return text

        def window(start):
            part = data[start:start + limit]
            return part.decode("utf-8", "ignore") if utf8 else part

        best = window(0)
        if limit < 16 or not self.direct:
            return best

        def middle_score(passage):
            margin = len(passage) // 4
            return self.score(passage[margin:len(passage) - margin])

        best_score = (self.score(best), middle_score(best))
        stride = limit // 2
        last_start = len(data) - limit
        for offset in range(stride, last_start + stride, stride):
            candidate = window(min(offset, last_start))
            score = self.score(candidate)
            if score and score >= best_score[0]:
                # Prefer matches away from a cut, leaving room for the accompanying facts.
                ranked = (score, middle_score(candidate))
                if ranked > best_score:
                    best, best_score = candidate, ranked
        return best

    def trim_turn(self, row, limit, *, utf8=True):
        full = row["content"]
        excerpt = self.excerpt(full, limit, utf8=utf8)
        result = {"role": row["role"], "content": excerpt}
        if "source" in row:
            start = row["source"]["start"] + full.index(excerpt)
            result["source"] = dict(row["source"], start=start, end=start + len(excerpt))
        return result

    def pack_turns(self, rows, limit, per_turn, *, utf8=True):
        """Fit the most relevant turns, then return them in their original order."""
        candidates = [self.trim_turn(row, per_turn, utf8=utf8) for row in rows]

        def size(row):
            text = row["content"]
            return len(text.encode()) if utf8 else len(text)

        if sum(map(size, candidates)) <= limit:
            return candidates
        selected = set()
        for index in self.priority(candidates):
            if limit <= 0:
                break
            row = candidates[index] = self.trim_turn(candidates[index], limit, utf8=utf8)
            if row["content"]:
                selected.add(index)
                limit -= size(row)
        return [row for i, row in enumerate(candidates) if i in selected]
