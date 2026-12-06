"""Select verbatim passages from already authorized conversation or memory records."""

from .bilingual import translated_keywords
from .retrieval import QUESTION_WORDS, search_words


class PassageQuery:
    def __init__(self, query):
        words = [word for word in search_words(query[:500]) if word not in QUESTION_WORDS][:40]
        self.direct = frozenset(words)
        self.translations = frozenset(translated_keywords(words)) - self.direct

    def score(self, text):
        found = set(search_words(text))
        return 2 * len(self.direct & found) + len(self.translations & found)

    def priority(self, rows):
        """Prefer matching turns, breaking ties in favor of the most recent turn."""
        return sorted(range(len(rows)), key=lambda i: (self.score(rows[i]["content"]), i), reverse=True)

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

    def pack_turns(self, rows, limit, per_turn, *, utf8=True):
        """Fit the most relevant turns, then return them in their original order."""
        candidates = [{"role": row["role"], "content": self.excerpt(row["content"], per_turn, utf8=utf8)}
                      for row in rows]

        def size(row):
            text = row["content"]
            return len(text.encode()) if utf8 else len(text)

        if sum(map(size, candidates)) <= limit:
            return candidates
        selected = set()
        for index in self.priority(candidates):
            if limit <= 0:
                break
            row = candidates[index]
            row["content"] = self.excerpt(row["content"], limit, utf8=utf8)
            if row["content"]:
                selected.add(index)
                limit -= size(row)
        return [row for i, row in enumerate(candidates) if i in selected]
