"""The engineering glossary acts only on opposite-language vocabulary."""

import json
import unittest

from memory.bilingual import translated_keywords
from memory.hybrid import Hybrid
from memory.passages import PassageQuery
from scripts.benchmark_memory import FIXTURE, measure


class BilingualMemoryTests(unittest.IsolatedAsyncioTestCase):
    def test_focused_passage_keeps_verbatim_bilingual_evidence_and_recency(self):
        passage = "📎 " * 90 + "Cache expiry is set to 19 minutes."
        result = PassageQuery("בַּמִּטְמוֹן").excerpt(passage, 112)
        self.assertIn("Cache expiry is set to 19 minutes.", result)
        self.assertIn(result, passage)
        self.assertLessEqual(len(result.encode()), 112)
        turns = [{"role": "user", "content": text} for text in ["yesterday", "morning", "evening"]]
        recent = PassageQuery("what?").pack_turns(turns, 14, 20)
        self.assertEqual([row["content"] for row in recent], ["morning", "evening"])

    async def test_preserve_baseline_and_improve_legacy_cohort(self):
        data = json.loads(FIXTURE.read_text())
        for rerank in (False, True):
            base = await measure(Hybrid(), data, rerank=rerank)
            result = await measure(Hybrid(bilingual=True), data, rerank=rerank)
            for language in ("en", "he"):
                self.assertEqual(base["groups"][language]["top1"], 6)
                self.assertEqual(result["groups"][language]["top1"], 6)
            self.assertEqual(base["groups"]["cross"]["recall_at_3"], 0)
            self.assertGreaterEqual(result["groups"]["cross"]["recall_at_3"], 3)

    async def test_opposite_language_signal_with_vowel_points_and_context_only(self):
        lookup = Hybrid(bilingual=True)
        rows = [{"id": 1, "title": "Cache expiry", "excerpt": "Refresh stale entries."},
                {"id": 2, "title": "Message queue", "excerpt": "Collect jobs."}]
        result = await lookup.search("בַּמִּטְמוֹן", rows, rerank=True)
        self.assertEqual([hit["id"] for hit in result["items"]], [1])
        self.assertGreater(result["items"][0]["bilingual_score"], 0)
        self.assertIsNone(result["items"][0]["semantic_score"])
        same = await lookup.search("cache", rows)
        self.assertEqual(same["items"][0]["bilingual_score"], 0)
        self.assertFalse((await lookup.search("פלמינגו", rows))["items"])
        self.assertIn("cache", translated_keywords(["במטמון"]))
