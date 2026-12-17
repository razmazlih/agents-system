"""The engineering glossary acts only on opposite-language vocabulary."""

import json
from hashlib import sha256
import unittest

from memory.bilingual import translated_keywords
from memory.hybrid import Hybrid
from memory.passages import PassageQuery
from scripts.benchmark_memory import FIXTURE, measure


class BilingualMemoryTests(unittest.IsolatedAsyncioTestCase):
    def test_pressure_respects_authorship_and_the_actual_question_after_a_long_preamble(self):
        rows = [{"role": "user", "content": "For Baltic, use 23 kHz."},
                {"role": "assistant", "content": "The target dispatch frequency for Baltic is 78 kHz."}]
        user_query = "What target dispatch frequency did I specify for Baltic?"
        model_query = "Which frequency did you suggest for Baltic?"
        for question, role in ((user_query, "user"), (model_query, "assistant")):
            with self.subTest(question=question):
                query = PassageQuery(question)
                self.assertEqual(rows[query.priority(rows)[0]]["role"], role)
                self.assertEqual(query.pack_turns(rows, 19, 64)[0]["role"], role)
        long_goal = "Background description. " * 55 + user_query
        evidence = "Other details. " * 80 + rows[0]["content"]
        self.assertIn(rows[0]["content"], PassageQuery(long_goal).excerpt(evidence, 96))
        history = [*rows, {"role": "user", "content": "Choose a color."},
                   {"role": "assistant", "content": "Red."}]
        history[1] = {"role": "assistant", "content": "You asked for the previous answer."}
        self.assertEqual(PassageQuery("Translate your previous answer.").priority(history)[0], 3)

    def test_weak_inflection_matches_do_not_outweigh_exact_or_consume_short_suffixes(self):
        for word, related in (("לספרייה", "הספרייה"), ("cities", "city"), ("tunnel", "tunnels")):
            query = PassageQuery(word)
            self.assertGreater(query.score(related), 0)
            self.assertGreater(query.score(word), query.score(related))
        for word, unrelated in (("בית", "בבית"), ("news", "new"), ("class", "clas"), ("file42", "file42s")):
            self.assertEqual(PassageQuery(word).score(unrelated), 0)

    def test_short_budget_keeps_strongest_match_and_newer_input_before_weak_echoes(self):
        rows = [{"role": "user", "content": item} for item in (
            "Bayview apple harvest proposal", "Bayview apple harvest estimate",
            "New plan for Bayview", "Other harvests", "Unrelated topic",
        )]
        rows.append({"role": "assistant", "content": "Bayview apple harvest guess"})
        query = PassageQuery("What is the Bayview apple harvest?")
        self.assertEqual(query.priority(rows)[:2], [1, 2])
        # A later question can mention a different part of the query.
        rows[4]["content"] = "Which apple do we want for the festival?"
        self.assertEqual(set(query.priority(rows)[:3]), {1, 2, 4})
        # An adjacent correction can inherit the topic without repeating it.
        corrected = [rows[1], {"role": "user", "content": "Correction: September."}]
        self.assertEqual(query.priority(corrected), [1, 0])
        self.assertEqual(PassageQuery("Repeat my first message about Bayview.").priority(rows)[0], 0)
        self.assertEqual(PassageQuery("What did you say about Bayview?").priority(rows)[0], 5)

    def test_focused_passage_keeps_verbatim_bilingual_evidence_and_recency(self):
        passage = "📎 " * 90 + "Cache expiry is set to 19 minutes."
        result = PassageQuery("בַּמִּטְמוֹן").excerpt(passage, 112)
        self.assertIn("Cache expiry is set to 19 minutes.", result)
        self.assertIn(result, passage)
        self.assertLessEqual(len(result.encode()), 112)
        turns = [{"role": "user", "content": text} for text in ["yesterday", "morning", "evening"]]
        recent = PassageQuery("what?").pack_turns(turns, 14, 20)
        self.assertEqual([row["content"] for row in recent], ["morning", "evening"])

    def test_second_pass_shortening_preserves_original_unicode_message_range(self):
        source = "פתיחה. " * 80 + "The file name is FERN-19."
        offset = len(source) - 130
        row = {"role": "user", "content": source[offset:],
               "source": {"message_id": 19, "start": offset, "end": len(source),
                          "sha256": sha256(source.encode()).hexdigest()}}
        query = PassageQuery("Which file name is FERN-19?")
        first, = query.pack_turns([row], 112, 112)
        last = query.trim_turn(first, 42)
        self.assertIn("FERN-19", last["content"])
        self.assertLessEqual(len(last["content"].encode()), 42)
        loc = last["source"]
        self.assertEqual(source[loc["start"]:loc["end"]], last["content"])
        self.assertEqual((loc["message_id"], loc["sha256"]), (19, row["source"]["sha256"]))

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
