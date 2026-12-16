"""Deterministic evidence checks; every source and statement in this file is synthetic."""

from datetime import date
import unittest

from integrations.research_evidence import assess, cache_age, needs_search, render_answer


DAY = date(2025, 2, 14)


def source(i, excerpt, **fields):
    return {"id": f"S{i}", "title": "Catalogue", "url": f"https://catalogue{i}.example.org/items",
            "excerpt": excerpt, "retrieved_at": DAY.isoformat() + "T11:58:00Z", "relevance": 3, **fields}


def model_claim(source, text, quote):
    return {"text": text, "source": source["id"], "quote": quote}


class ResearchEvidenceTests(unittest.TestCase):
    def test_a_valid_time_cannot_be_reassigned_to_a_different_operating_state(self):
        query = "What are the Tuesday opening hours of Apex?"
        page = source(1, "As of 2025-02-14, Apex opens Tuesday at 8am and closes at 5pm.")
        opening = model_claim(page, "Apex opens Tuesday at 8am.", "Apex opens Tuesday at 8am")
        closing = model_claim(page, "Apex closes Tuesday at 5pm.", page["excerpt"])
        for claims in ([opening], [closing]):
            self.assertEqual(assess(query, [page], claims, as_of=DAY)["status"], "partial")
        self.assertEqual(assess(query, [page], [opening, closing], as_of=DAY)["status"], "supported")
        endpoint = "When does Apex close on Tuesday?"
        self.assertEqual(assess(endpoint, [page], [opening], as_of=DAY)["status"], "partial")
        self.assertEqual(assess(endpoint, [page], [closing], as_of=DAY)["status"], "supported")
        for schedule in ("Apex opens Tuesday at 8am and closes at 5pm.", "Apex is open 8am–5pm Tuesday."):
            page = source(1, "As of 2025-02-14, " + schedule)
            for answer, ok in (
                ("Apex opens Tuesday at 08:00 and closes at 17:00.", True),
                ("Apex closes at 5pm and opens at 8am Tuesday.", True),
                ("Apex ביום שלישי נפתח בשעה 08:00 ונסגר בשעה 17:00.", True),
                ("Apex opens Tuesday at 5pm and closes at 8am.", False),
                ("Apex is open 17:00–08:00 Tuesday.", False),
                ("Apex is closed Tuesday at 8am.", False),
                ("Apex does not open at 8am Tuesday.", False),
            ):
                with self.subTest(schedule=schedule, answer=answer):
                    row = model_claim(page, answer, page["excerpt"])
                    result = assess(query, [page], [row], as_of=DAY)
                    self.assertEqual(result["status"] == "supported", ok)
                    if not ok:
                        self.assertFalse(any(f.get("text") == answer for f in result["findings"]))

    def test_compact_clocks_preserve_meridiem_day_and_observation_scope(self):
        from integrations.research_evidence import figures

        self.assertEqual(figures("12am, 12 PM, 3:25p.m., 8 AM"), {"00:00", "12:00", "15:25", "08:00"})
        self.assertEqual(figures("A 12 amp fuse and 10 items"), {"12", "10"})
        query = "What are the visiting hours of Apex on Tuesday?"
        sentence = "Apex closes Tuesday at 8pm."
        page = source(1, "As of 2025-02-14, " + sentence)
        for clock, supported in (("8 PM", True), ("20:00", True), ("8am", False), ("8", False), ("08:00", False)):
            with self.subTest(clock=clock):
                row = model_claim(page, sentence.replace("8pm", clock), page["excerpt"])
                verdict = assess(query, [page], [row], as_of=DAY)
                self.assertEqual(verdict["status"] == "supported", supported)
        schedule = "Open daily 11am–5pm, Wednesday until 8pm (closed on public holidays)."
        page = source(1, schedule)
        query = f"לפי {page['url']} מהן שעות הפעילות ביום רביעי?"
        ledger = assess(query, [page], [], as_of=DAY)
        self.assertEqual(ledger["status"], "partial")
        self.assertEqual([item["quote"] for item in ledger["findings"]], [schedule])
        self.assertEqual(ledger["findings"][0]["kind"], "excerpt")
        self.assertIn("current_observation_missing", {g["reason"] for g in ledger["gaps"]})
        for other in (query.replace("רביעי", "חמישי"), query.replace(page["url"], "https://other.example/"),
                      query.replace(page["url"], page["url"] + "/different")):
            self.assertFalse(assess(other, [page], [], as_of=DAY)["findings"])
        unrelated = source(1, "The Wednesday talk begins at 4pm.")
        self.assertFalse(assess(query, [unrelated], [], as_of=DAY)["findings"])

    def test_plain_quantities_keep_units_and_scales_in_claim_and_peer(self):
        from integrations.research import _anchored_claim
        from integrations.research_evidence import peer_anchor

        question = "What did the report find?"
        for original, stated, supported in (
            ("11 kilometres", "11 km", True), ("11 kilometres", "11 מטרים", False),
            ("11 metres", "11 מטרים", True), ("11 metres", "11 קילומטרים", False),
            ("11 million", "11 מיליון", True), ("11 million", "11 billion", False),
            ("11 million", "11", False), ("11", "11 m", False),
            ("11 Mb/s", "11 MB/s", False), ("11 km/h", "11 km", False),
            ("11 m and 12 km", "11 km and 12 m", False),
            ("11 days", "11 ימים", True), ("11 days", "11 hours", False),
        ):
            with self.subTest(original=original, stated=stated):
                quote = f"The report states {original}."
                text = f"The result is {stated}."
                page, peer = source(1, text), source(2, quote, url="https://independent.example/news")
                claim = model_claim(peer, text, quote)
                self.assertEqual(bool(_anchored_claim(claim, question, {"S2": quote})), supported)
                self.assertEqual(bool(peer_anchor(page, peer, text, text, quote, question=question)), supported)
                ledger = assess(question, [peer], [claim], as_of=DAY)
                self.assertEqual(ledger["status"] == "supported", supported)
        page = source(1, "The report states 11 million.")
        for cut in ("The report states 11", "The report states 11 m"):
            self.assertIsNone(_anchored_claim(model_claim(page, cut, cut), question, {"S1": page["excerpt"]}))

    def test_conflicting_quantities_require_matching_context_and_units(self):
        question = "What is the current output from Iris?"
        base = "As of 2025-02-14, the output from Iris is 14 MW."
        first = source(1, base)
        for modified, conflict in (
            ("17 MW", True), ("14.0 MW", False), ("17 mW", False),
            ("17 MW during testing", False), ("17 MW at night", False),
        ):
            with self.subTest(modified=modified):
                second = source(2, base.replace("14 MW", modified))
                ledger = assess(question, [first, second], [model_claim(first, base, base)], as_of=DAY)
                self.assertEqual(bool(ledger["conflicts"]), conflict)
                self.assertEqual(ledger["status"] == "partial", conflict)
                if conflict:
                    self.assertTrue(all(item["kind"] == "excerpt" for item in ledger["findings"]))
        old = source(2, base.replace("14 MW", "17 MW").replace("02-14", "02-10"))
        self.assertFalse(assess(question, [first, old], [], as_of=DAY)["conflicts"])

    def test_current_lookup_recovers_matching_observation_beyond_lexical_window(self):
        from datetime import datetime, timezone
        from integrations.research import extract_excerpt

        today = datetime.now(timezone.utc).date().isoformat()
        query = "What is the current flow of the north channel?"
        old = "As of 2019-03-03, north channel flow was 14 liters."
        fresh = f"As of {today}, north channel flow was 27 liters."
        intro = "The current flow of the north channel. " + old + "\n" + "Introduction. " * 90
        for sentence, expected in (
            (fresh, fresh),
            (fresh.replace("north", "south"), old),
            (fresh.replace("flow", "capacity"), old),
            (fresh.replace("As of", "Page updated"), old),
            (fresh.replace("27", "27 or 31"), old),
            (fresh.replace(today, "2018-01-04"), old),
            (fresh + " " + fresh.replace("27", "31"), old),
        ):
            with self.subTest(sentence=sentence):
                source_text = intro + "\n" + sentence
                result, _ = extract_excerpt({"text": source_text}, query, 170)
                self.assertIn(expected, result)
                self.assertIn(result, source_text)
                self.assertLessEqual(len(result), 170)
        unrelated = intro.replace(old, old.replace("north", "east")) + fresh.replace("north", "east")
        result, _ = extract_excerpt({"text": unrelated}, query, 170)
        self.assertNotIn(today, result)
        result, _ = extract_excerpt({"text": intro + "\n" + fresh}, query + " Compare with March 2019.", 170)
        self.assertIn(old, result)

    def test_named_weekdays_remain_bound_to_their_claim_and_coverage(self):
        tue = "As of 2025-02-14, Luma opens on Tuesday at 08:15."
        fri = "As of 2025-02-14, Luma opens on Friday at 12:30."
        page = source(1, tue + "\n" + fri)
        correct = [model_claim(page, quote, quote) for quote in (tue, fri)]
        unscoped = "מה שעות הפתיחה ביום שלישי וביום שישי?"
        self.assertEqual(assess(unscoped, [page], correct, as_of=DAY)["status"], "partial")
        for language, question in (
            ("en", "What are the opening hours of Luma on Tuesday and Friday?"),
            ("he", "מה שעות הפתיחה של Luma ביום שלישי וביום שישי?"),
        ):
            with self.subTest(question=question):
                both = assess(question, [page], correct, as_of=DAY)
                self.assertEqual(both["status"], "supported")
                partial = assess(question, [page], correct[:1], as_of=DAY)
                self.assertEqual(partial["status"], "partial")
                self.assertIn("Friday" if language == "en" else "שישי", render_answer(question, [page], partial))
                wrong = model_claim(page, tue.replace("Tuesday", "Friday"), tue)
                swapped = assess(question, [page], [wrong, correct[0]], as_of=DAY)
                self.assertEqual(swapped["status"], "partial")
                self.assertNotIn(wrong["text"], [r.get("text") for r in swapped["findings"]])
        combined = "As of 2025-02-14, Luma opens Tuesday at 08:15 and Friday at 12:30."
        page = source(1, combined)
        query = "What are the opening hours of Luma on Tuesday and Friday?"
        for text, success in (
            ("Luma opens at 12:30 Friday and 08:15 Tuesday.", True),
            ("Luma opens Tuesday at 12:30 and Friday at 08:15.", False),
            ("Luma opens Tuesday and Friday at 08:15.", False),
        ):
            row = model_claim(page, text, combined)
            self.assertEqual(assess(query, [page], [row], as_of=DAY)["status"] == "supported", success)
        page = source(1, tue)
        single = "What are the opening hours of Luma on Tuesday?"
        implicit = model_claim(page, "Luma opens at 08:15.", tue)
        self.assertEqual(assess(single, [page], [implicit], as_of=DAY)["status"], "supported")

    def test_named_dates_and_versions_conflict_only_with_the_same_observation_and_scope(self):
        for field, query, report, different in (
            ("deadline", "What is the current deadline for Harbor permits?",
             "The deadline for Harbor permits is 2026-05-13.", "2026-05-20"),
            ("effective", "What is the current effective date of the Harbor rules?",
             "The effective date of the Harbor rules is 2026-05-13.", "2026-05-20"),
            ("release", "What is the latest stable release of Harbor?",
             "The latest stable release of Harbor is 3.10.1.", "3.1.1"),
            ("release", "What is the latest stable release of Harbor?",
             "The latest stable release of Harbor is 3.10.1.", "3.10.2"),
        ):
            with self.subTest(question=query, different=different):
                statement = "As of 2025-02-14, " + report
                other = statement.rsplit(" ", 1)[0] + " " + different + "."
                page = source(1, statement)
                claim = model_claim(page, statement, statement)
                for text, conflict in ((other, True), (statement, False),
                                       (other.replace("2025-02-14", "2025-01-21"), False),
                                       (other.replace("Harbor", "Forest"), False)):
                    ledger = assess(query, [page, source(2, text)], [claim], as_of=DAY)
                    self.assertEqual([c["field"] for c in ledger["conflicts"]], [field] if conflict else [])
                    self.assertEqual(ledger["status"] == "partial", conflict)
                    if conflict:
                        self.assertFalse(any(row.get("text") for row in ledger["findings"]))

    def test_measurement_qualifiers_bind_to_the_value_and_its_original_clause(self):
        from integrations.research import _anchored_claim
        from integrations.research_evidence import peer_anchor

        question = "According to https://rates.example/peak/2027 what is the average transfer rate?"
        claim = "The average transfer rate is 13 MB/s."
        origin = source(1, "A trial recorded a mean transfer rate of 13 MB/s.", url="https://rates.example/peak/2027")
        for passage, supported in (
            ("Transfer rate\n13 MB/s", False),
            ("The peak transfer rate is 13 MB/s. The average transfer rate is 9 MB/s.", False),
            ("The peak transfer rate was 13 MB/s, and the average rate was 9 MB/s.", False),
            ("The median transfer rate is 13 MB/s.", False),
            ("The average transfer rate is 13 Mb/s.", False),
            ("The projected average transfer rate is 13 MB/s.", False),
            ("The average transfer rate will be 13 MB/s if the upgrade succeeds.", False),
            ("The average transfer rate is 13–21 MB/s.", False),
            ("The average transfer rate is estimated at 13 MB/s.", False),
            ("The average transfer rate of 13 MB/s is not confirmed.", False),
            ("The average transfer rate was 14 MB/s and the setup rate was 13 MB/s.", False),
            ("The average transfer rate was 18 MB/s (13 MB/s after throttling).", False),
            ("Average transfer rate\n13 MB/s", True),
            ("The mean transfer rate was 13 MB/s.", True),
            ("The peak transfer rate is 20 MB/s; the average transfer rate is 13 MB/s.", True),
        ):
            with self.subTest(passage=passage):
                peer = source(2, passage)
                row = model_claim(peer, claim, passage)
                self.assertEqual(bool(_anchored_claim(row, question, {"S2": passage})), supported)
                anchor = peer_anchor(origin, peer, claim, origin["excerpt"], passage, question=question)
                self.assertEqual(bool(anchor), supported)
                result = assess(question, [peer], [row], as_of=DAY)
                self.assertEqual(result["status"] == "supported", supported)
                if not supported:
                    self.assertFalse(any("text" in item for item in result["findings"]))
        # Cropping off the projection or deleting the qualifier in the proposed
        # answer cannot turn a conditional or unlabelled number into a fact.
        for passage, answer, excerpt in (
            ("Projected average transfer rate: 13 MB/s.", claim, "average transfer rate: 13 MB/s."),
            ("Transfer rate: 13 MB/s.", "13 MB/s.", "Transfer rate: 13 MB/s."),
        ):
            page = source(1, passage)
            result = assess(question, [page], [model_claim(page, answer, excerpt)], as_of=DAY)
            self.assertEqual(result["status"], "partial")
        page = source(1, "Transfer rate: 13 MB/s. The average is not available.")
        result = assess(question, [page], [], as_of=DAY)
        self.assertFalse(result["findings"])
        self.assertIn("average", render_answer(question, [page], result).casefold())

    def test_measurements_preserve_precision_scale_period_and_subject(self):
        for question, passage, answer, supported in (
            ("What was the average volume?", "Average volume was approximately 12 million liters.",
             "Average volume was exactly 12 million liters.", False),
            ("What was the average volume?", "Average volume was 12 million liters using exactly three tanks.",
             "Average volume was exactly 12 million liters.", False),
            ("What was the average volume?", "Average volume was exactly 12 million liters.",
             "Average volume was exactly 12 million liters.", True),
            ("What was the average volume?", "Average volume was 12 million liters.",
             "Average volume was 12 liters.", False),
            ("What is the median delay?", "The median delay is 18 seconds.", "Median delay is 18 hours.", False),
            ("What is the mean thickness?", "Mean thickness: 3 mm.", "Mean thickness: 3 cm.", False),
            ("What is the mean thickness in mm?", "Mean thickness: 3 cm.", "Mean thickness: 3 cm.", False),
            ("What is the mean thickness in mm?", "Mean thickness: 3 mm.", "Mean thickness: 3 mm.", True),
            ("What is the peak power?", "Peak power: 90 kW.", "Peak power: 90 W.", False),
            ("What is the current median delay?", "As of 2024-02-14, the median delay is 16 minutes.",
             "The median delay is 16 minutes.", False),
            ("What is the current median delay?", "As of 2025-02-14, the median delay is 16 minutes.",
             "The median delay is 16 minutes.", True),
            ("What is the median delay?", "The median delay was not recorded in 2019.", "Median delay is 2019.", False),
            ("What is the median delay?", "Projected median delay is 8 hours.", "Projected median delay is 8 hours.", False),
            ("What is the projected median delay?", "Projected median delay is 8 hours.",
             "Projected median delay is 8 hours.", True),
            ("What does peak mean?", "A peak is a high point.", "A peak is a high point.", True),
            ("What is the mean depth?", "Mean depth: 15 meters.", "Mean depth is 15 m.", True),
            ("What is the median annual income?", "Median monthly income is EUR 4200.",
             "Median annual income is EUR 4200.", False),
            ("What was the median annual income in 2022?", "Median annual income in 2020 was EUR 4200.",
             "Median annual income was EUR 4200.", False),
            ("What was the median annual income in 2022?", "Median annual income in 2022 was EUR 4200.",
             "Median annual income was EUR 4200.", True),
            ("What is the average depth at Blue Pool?", "The average depth at East Lake is 16 meters.",
             "The average depth at Blue Pool is 16 meters.", False),
            ("מהו זמן ההמתנה הממוצע?", "זמן ההמתנה המרבי הוא 25 דקות.", "זמן ההמתנה הממוצע הוא 25 דקות.", False),
            ("מהו זמן ההמתנה הממוצע?", "זמן ההמתנה הממוצע הוא 25 דקות.", "זמן ההמתנה הממוצע הוא 25 דקות.", True),
        ):
            with self.subTest(passage=passage):
                page = source(1, passage)
                result = assess(question, [page], [model_claim(page, answer, passage)], as_of=DAY)
                self.assertEqual(result["status"] == "supported", supported)
        # A heading can identify the measured subject if it is implicit, but
        # cannot replace the other subject or erase a year in the actual value.
        question = "What is the average depth at Blue Pool?"
        answer = "The average depth at Blue Pool is 15 meters."
        for passage, supported in (
            ("The average depth is 15 meters.", True),
            ("The average depth at East Lake is 15 meters.", False),
            ("The average depth in 2022 was 15 meters.", False),
        ):
            with self.subTest(passage=passage):
                page = source(1, passage, title="Blue Pool")
                result = assess(question, [page], [model_claim(page, answer, passage)], as_of=DAY)
                self.assertEqual(result["status"] == "supported", supported)
        quote = "average depth is 15 meters"
        for passage, supported in (
            (f"At Blue Pool, the {quote}.", True),
            (f"At East Lake, the {quote}. Blue Pool is nearby.", False),
            (f"At Blue Pool, the projected {quote}.", False),
        ):
            with self.subTest(passage=passage):
                page = source(1, passage)
                result = assess(question, [page], [model_claim(page, answer, quote)], as_of=DAY)
                self.assertEqual(result["status"] == "supported", supported)

    def test_qualified_window_preserves_the_requested_measurement_on_a_long_page(self):
        from integrations.research import extract_excerpt
        from integrations.research_evidence import qualified_passage

        query = "According to https://water.example/median/2090 what is the average depth at Pine Lake?"
        wrong = "Pine Lake depth: 441 m. The average depth at Salt Pond is 3 m. Pine Lake's average width is 900 m. "
        target = "The mean depth at Pine Lake is 53 m during the dry season."
        text = wrong * 30 + target + " Water levels are monitored monthly." * 20
        excerpt, relevance = qualified_passage(text, query, 120)
        self.assertIn(target, excerpt)
        self.assertIn(excerpt, text)
        self.assertLessEqual(len(excerpt), 120)
        self.assertGreater(relevance, 0)
        self.assertEqual(extract_excerpt({"text": text}, query, limit=120), (excerpt, relevance))
        self.assertIsNone(qualified_passage(wrong * 30, query, 120))
        self.assertIsNone(qualified_passage(text, query, 30))
        self.assertIsNone(qualified_passage(text, "What is the depth at Pine Lake?", 120))
        # Terms inside product identifiers belong to the product, not the metric.
        for name in ("Peak-47", "High Peak"):
            query = f'What is the price of "{name}" today?'
            page = source(1, f"As of 2025-02-14, {name} costs EUR 35.")
            claim = model_claim(page, f"{name} costs EUR 35.", page["excerpt"])
            self.assertEqual(assess(query, [page], [claim], as_of=DAY)["status"], "supported")

    def test_explicit_page_price_rows_keep_their_heading_and_all_conditions(self):
        url = "https://portal.example/facilities/2031"
        question = f"According to {url}, what are student ticket prices?"
        heading = "Entry fees"
        row = "Students: £8 (from 2032: £10.50)"
        text = f"Overview\n{heading}\n{row}\nGroups: £36\nVisitor information"
        page = source(1, text, url=url)
        ledger = assess(question, [page], [], as_of=DAY)
        finding, = ledger["findings"]
        self.assertEqual(ledger["status"], "partial")
        self.assertEqual(finding["kind"], "excerpt")
        self.assertEqual(finding["quote"], heading + "\n" + row)
        self.assertEqual(text[finding["start"]:finding["end"]], finding["quote"])
        self.assertEqual(finding["observation_scope"], "undated")
        self.assertFalse(ledger["observation_dates"])
        self.assertIn({"reason": "current_observation_missing", "date": DAY.isoformat()}, ledger["gaps"])
        self.assertEqual(ledger["constraints"][0]["mentions"], ["S1"])
        for wrong in (
            text.replace(heading, "Locker fees"),
            text.replace("Students", "Members"),
            text.replace("Students", "Non-students"),
            text.replace("Students", "Student lockers"),
            text.replace(heading, heading + "\nEquipment hire"),
            text.replace(row, "Students: not available\nMembers: £8"),
            text.replace(row, "Students: not available; storage costs £8"),
        ):
            with self.subTest(text=wrong):
                self.assertFalse(assess(question, [dict(page, excerpt=wrong)], [], as_of=DAY)["findings"])
        self.assertFalse(assess(question.replace(url, url + "0"), [page], [], as_of=DAY)["findings"])
        self.assertFalse(assess(question.replace("student", '"evening" student'), [page], [], as_of=DAY)["findings"])
        clipped = dict(page, excerpt=text.split(" (from")[0], complete_excerpt=False)
        self.assertFalse(assess(question, [clipped], [], as_of=DAY)["findings"])
        he = "מחירי כניסה\nסטודנט: ₪22 (החל ב־2030: ₪24)"
        result = assess(f"לפי {url} מה מחיר כרטיס לסטודנט?", [dict(page, excerpt=he)], [], as_of=DAY)
        self.assertEqual([item["quote"] for item in result["findings"]], [he])
        self.assertEqual(result["status"], "partial")

    def test_partial_prices_need_the_requested_subject_and_value_in_one_clause(self):
        query = "What is the current adult ticket price at Juniper Center?"
        for text in (
            "The Juniper Center restoration cost EUR 820000 in 2016.",
            "Juniper Center child tickets cost EUR 8.",
            "Juniper Center sells adult tickets. The new roof cost EUR 24000.",
            "Adult tickets at Juniper Center are pending review; parking costs EUR 8.",
            "At Cypress Center an adult ticket costs EUR 16.",
            "Au Juniper Center, les travaux ont coûté 40000 €.",
        ):
            with self.subTest(text=text):
                page = source(1, text)
                ledger = assess(query, [page], [], as_of=DAY)
                self.assertEqual(ledger["status"], "partial")
                self.assertFalse(ledger["findings"])
                self.assertEqual(ledger["constraints"][0]["mentions"], [])
                answer = render_answer(query, [page], ledger)
                self.assertIn("price and currency", answer)
                self.assertNotIn("Source excerpts", answer)
                self.assertIn("[S1]", answer)
                self.assertIn(page["url"], answer)
        quote = "Juniper Center adult tickets cost EUR 16, excluding special exhibits."
        page = source(1, "As of 2025-02-14, parking is closed. " + quote + " A roof cost EUR 24000.")
        ledger = assess(query, [page], [], as_of=DAY)
        finding, = ledger["findings"]
        self.assertEqual((ledger["status"], finding["kind"], finding["quote"]), ("partial", "excerpt", quote))
        self.assertEqual(page["excerpt"][finding["start"]:finding["end"]], quote)
        self.assertIn({"reason": "current_observation_missing", "date": DAY.isoformat()}, ledger["gaps"])
        answer = render_answer(query, [page], ledger)
        self.assertIn(quote, answer)
        self.assertNotIn("24000", answer)
        self.assertIn("undated", answer.casefold())
        self.assertEqual(ledger["observation_dates"], {})

        for text, retain in (
            ("Cypress Center adult tickets cost EUR 16.", False),
            ("Juniper Center offers adult tickets, parking costs EUR 16.", False),
            ("Adult tickets cost EUR 16.", True),
        ):
            with self.subTest(text=text):
                page = source(1, text, title="Juniper Center prices")
                self.assertEqual(bool(assess(query, [page], [], as_of=DAY)["findings"]), retain)

        query = "Search for the published admission price at Quartz Hall"
        page = source(1, "Quartz Hall admission price was GBP 4 in 1994.")
        ledger = assess(query, [page], [], as_of=DAY)
        self.assertEqual(ledger["constraints"][0]["mentions"], ["S1"])
        self.assertIn("Historical", render_answer(query, [page], ledger))
        self.assertNotEqual(ledger["status"], "supported")

    def test_partial_lookup_preserves_scope_across_languages_dates_and_conflicts(self):
        query = 'מה המחיר של "River-04" היום?'
        quote = "River-04 costs CHF 19."  # Currency alone must not establish the date.
        page = source(1, "As of 2025-02-14, River-40 costs EUR 20. " + quote)
        ledger = assess(query, [page], [], as_of=DAY)
        self.assertEqual(ledger["status"], "partial")
        self.assertEqual([row["quote"] for row in ledger["findings"]], [quote])
        answer = render_answer(query, [page], ledger)
        self.assertNotIn("River-40", answer)
        self.assertIn("תאריך", answer)
        for role, retain in (("לילד", False), ("למבוגר", True)):
            page = source(1, f"גן הפרחים מציע כרטיס {role} ב־20 ש״ח.")
            result = assess("מה מחיר כרטיס למבוגר בגן הפרחים?", [page], [], as_of=DAY)
            self.assertEqual(bool(result["findings"]), retain)
            self.assertEqual(result["status"], "partial")
        for day in ("2020-02-01", DAY.isoformat()):
            rows = [source(i, f"As of {day}, River-04 costs EUR {amount}.")
                    for i, amount in enumerate((13, 15), 1)]
            assessment = assess(query, rows, [], as_of=DAY)
            self.assertTrue(assessment["conflicts"])
            self.assertEqual([r["quote"] for r in assessment["findings"]], [s["excerpt"] for s in rows])
            self.assertEqual(assessment["status"], "partial")
            answer = render_answer(query, rows, assessment)
            self.assertIn("ערכים סותרים", answer)
            self.assertEqual("היסטורי" in answer, day != DAY.isoformat())

    def test_partial_time_and_unscoped_fallback_do_not_fill_missing_facts_with_navigation(self):
        query = "What are the current opening hours of Marlin Workshop?"
        rows = [source(1, "Marlin Workshop press briefing as of 2025-02-14T13:15:00Z."),
                source(2, "A concert at Marlin Workshop begins at 20:30.")]
        ledger = assess(query, rows, [], as_of=DAY)
        self.assertEqual(ledger["status"], "partial")
        self.assertFalse(ledger["findings"])
        self.assertIn("opening hours", render_answer(query, rows, ledger))
        self.assertIn("שעות", render_answer("מהן שעות הפתיחה של המקום?", [], assess("מהן שעות הפתיחה של המקום?", [], [])))
        quote = "Marlin Workshop opens at 11:00 and closes at 16:30."
        rows.append(source(3, quote))
        ledger = assess(query, rows, [], as_of=DAY)
        self.assertEqual([r["quote"] for r in ledger["findings"]], [quote])
        self.assertEqual(ledger["status"], "partial")
        for weekday, retain in (("Wednesday", False), ("Thursday", True)):
            page = source(1, f"Marlin Workshop opens every {weekday} at 11:00.")
            result = assess("מהן שעות הפעילות של Marlin Workshop ביום חמישי?", [page], [], as_of=DAY)
            self.assertEqual(bool(result["findings"]), retain)

        query = "How far is it from Stone Beach to King Island starting from https://harbor.example/guide?"
        rows = [source(1, "Publisher headline: Stone Beach. Navigation and privacy. Stone Beach is 300 years old."),
                source(2, "The distance from Stone Beach to King Island is 32 km.")]
        ledger = assess(query, rows, [], as_of=DAY)
        self.assertEqual([r["quote"] for r in ledger["findings"]], [rows[1]["excerpt"]])
        self.assertNotIn("Navigation", render_answer(query, rows, ledger))
        query = "Find the tariff for the lower district."
        for heading in ("Columns", "First record"):
            prefix = f'[{heading}: "District" | "Tariff"]\n'
            expected = prefix + '"Lower" | "8 EUR"'
            page = source(1, prefix + '"Upper" | "12 EUR"\n' + expected)
            ledger = assess(query, [page], [], as_of=DAY)
            self.assertEqual([r["quote"] for r in ledger["findings"]], [expected])
        first = "Marlin Workshop fees are EUR 24."
        second = "Marlin Workshop registration deadline is 14 June."
        page = source(1, first + " An unrelated newsletter. " + second)
        query = "What is the price and deadline at Marlin Workshop?"
        ledger = assess(query, [page], [], as_of=DAY)
        self.assertCountEqual([r["quote"] for r in ledger["findings"]], [first, second])

    def test_a_neighbouring_clause_cannot_lend_a_price_or_observation_to_a_claim(self):
        query = 'What is the price of "Cloud-47" today?'
        claim = "Cloud-47 costs EUR 35."
        for passage, supported in (
            ("As of 2025-02-14, Cloud-47 is being tested; Cloud-70 costs EUR 35.", False),
            ("As of 2025-02-14, Cloud-70 is available; Cloud-47 costs EUR 35.", False),
            ("As of 2025-02-14, Cloud-47 costs EUR 35; delivery is extra.", True),
        ):
            with self.subTest(passage=passage):
                page = source(1, passage)
                ledger = assess(query, [page], [model_claim(page, claim, passage)], as_of=DAY)
                self.assertEqual(ledger["status"] == "supported", supported)
                if not supported:
                    self.assertFalse(any(r["kind"] != "excerpt" for r in ledger["findings"]))
        for question, claim, good, bad in (
            ("What is the current adult ticket price at Juniper Center?", "Juniper Center adult tickets cost EUR 180.",
             "Admission at Juniper Center is EUR 180 per adult.", "The Juniper Center renovation cost EUR 180."),
            ("What is the current student pass price at Briar House?", "Student passes cost EUR 22 at Briar House.",
             "At Briar House the student pass costs EUR 22.", "At Briar House the family pass costs EUR 22."),
            ("What is the current student pass price at Briar House?", "A student pass costs EUR 22 at Briar House.",
             "At Briar House the student pass costs EUR 22.", "At Briar House the family pass costs EUR 22."),
            ("What are the opening hours of Quartz Hall?", "Quartz Hall opens at 14:30.",
             "Quartz Hall opens at 14:30.", "The concert at Quartz Hall begins at 14:30."),
            ("מהן שעות הפעילות של Marlin Workshop ביום חמישי?", "Marlin Workshop נפתח ביום חמישי בשעה 14:30.",
             "Marlin Workshop opens on Thursdays at 14:30.", "Marlin Workshop opens on Wednesdays at 14:30."),
        ):
            for text, expected in ((good, "supported"), (bad, "partial")):
                with self.subTest(question=question, text=text):
                    page = source(1, "As of 2025-02-14, " + text)
                    ledger = assess(question, [page], [model_claim(page, claim, page["excerpt"])], as_of=DAY)
                    self.assertEqual(ledger["status"], expected)

    def test_compound_values_cannot_be_reassembled_from_digits_in_a_quote(self):
        from integrations.research import _anchored_claim
        from integrations.research_evidence import peer_anchor

        for passage, wrong, right in (
            ("Doors open at 09:45, last admission at 17:30.", "09:30", "09:45"),
            ("Doors open at 9:45, last admission at 17:30.", "09:30", "09:45"),
            ("הנסיעה תתקיים ב־2025-11-03.", "2025-03-11", "2025-11-03"),
            ("The opening date was 2014-03-19.", "2015", "2014"),
            ("The appointment was 29/06/2018 in hall 21.", "21/06/2018", "29/06/2018"),
            ("Retention was 2.6% after 7 months.", "2.7%", "2.6 percent"),
            ("Of 60 sites, 30 replied.", "30%", "30"),
            ("The change was −3 per day.", "3", "-3"),
        ):
            origin = source(1, "Details from the original report.", url="https://first.example/table")
            peer = source(2, passage)
            for value, accepted in ((wrong, False), (right, True)):
                with self.subTest(value=value):
                    claim = model_claim(peer, value, passage)
                    self.assertEqual(bool(_anchored_claim(claim, "What was reported?", {"S2": passage})), accepted)
                    self.assertEqual(bool(peer_anchor(origin, peer, value, origin["excerpt"], passage)), accepted)

    def test_each_publisher_must_date_its_own_current_observation(self):
        origin = source(1, "As of 2025-02-14, Meadow costs USD 13.", url="https://first.example/admission")
        question = 'What is the price of "Meadow" today?'
        for day, expected in (("2019-01-02", "partial"), ("2025-02-14", "supported")):
            quote = "Records confirm that Meadow costs USD 13 as of " + day + "."
            peer = source(2, quote, updated_at=DAY.isoformat())
            claim = model_claim(origin, "Meadow costs USD 13.", origin["excerpt"])
            claim["corroboration"] = {"source": "S2", "quote": quote}
            ledger = assess(question, [origin, peer], [claim], as_of=DAY, require_corroboration=True)
            self.assertEqual(ledger["status"], expected)
            self.assertEqual("corroboration" in ledger["findings"][0], expected == "supported")

        query = "What is the current release of the Transit client?"
        old = source(1, "As of 2019-01-02, Transit runs version 7.1.", updated_at=DAY.isoformat())
        claim = model_claim(old, "The current Transit release is 7.1.", old["excerpt"])
        ledger = assess(query, [old], [claim], as_of=DAY)
        self.assertEqual(ledger["status"], "partial")
        self.assertNotIn(claim["text"], render_answer(query, [old], ledger))

    def test_a_detail_in_the_quote_does_not_complete_an_omitted_answer(self):
        question = "What was the price and deadline for the meeting?"
        page = source(1, "The price was USD 70 and the deadline was May 1.")
        claim = model_claim(page, "The price was USD 70.", page["excerpt"])
        ledger = assess(question, [page], [claim], as_of=DAY)
        self.assertEqual(ledger["status"], "partial")
        self.assertIn({"reason": "unconfirmed", "field": "deadline"}, ledger["gaps"])
        claim["text"] = page["excerpt"]
        self.assertEqual(assess(question, [page], [claim], as_of=DAY)["status"], "supported")
        question = 'Compare the historical prices of "Birch" and "Pine".'
        page = source(1, "Birch cost EUR 20 and Pine cost EUR 42.")
        claim = model_claim(page, "Birch cost EUR 20.", page["excerpt"])
        ledger = assess(question, [page], [claim], as_of=DAY)
        self.assertIn({"reason": "unconfirmed", "literal": "Pine"}, ledger["gaps"])
        claim["text"] = page["excerpt"]
        self.assertEqual(assess(question, [page], [claim], as_of=DAY)["status"], "supported")

    def test_disagreement_in_one_time_or_rate_keeps_qualifiers_and_scope(self):
        for first, second, other in (
            ("East garden gates open Monday at 09:45.", "East garden gates open Monday at 09:15.",
             "East garden gates open Tuesday at 09:15."),
            ("East garden hours Monday 09:45–17:30.", "East garden hours Monday 09:45–16:30.",
             "East garden hours Monday 9:45–17:30."),
            ("Transit delays at 2025-01-01T09:30:00Z reached 12%.", "Transit delays at 2025-01-01T09:30:00Z reached 15%.",
             "Transit delays at 2025-01-01T09:31:00Z reached 12%."),
            ("בסקר האחרון נמדדה עלייה של 12%.", "בסקר האחרון נמדדה עלייה של 16%.",
             "בסקר הקודם נמדדה עלייה של 16%."),
        ):
            question = "What was reported?"
            origin = source(1, first)
            claim = model_claim(origin, first, first)
            result = assess(question, [origin, source(2, second)], [claim], as_of=DAY)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["conflicts"])
            self.assertTrue(all(row["kind"] == "excerpt" for row in result["findings"]))
            control = assess(question, [origin, source(2, other)], [claim], as_of=DAY)
            self.assertEqual(control["status"], "supported")

    def test_equivalent_rates_and_distinct_subjects_do_not_conflict(self):
        for question, first, second in (
            ("What was reported?", source(1, "Annual membership discount is 12%."),
             source(2, "Annual membership discount is 12.0%.")),
            ("What was reported?", source(1, "Attendance at 2025-01-01T09:30:00+02:00 reached 12%."),
             source(2, "Attendance at 2025-01-01T09:30:00+05:00 reached 12%.")),
            ("Compare Redwood and Prairie.", source(1, "The venue opens at 08:00 every weekday.", title="Redwood"),
             source(2, "The venue opens at 09:00 every weekday.", title="Prairie")),
        ):
            with self.subTest(question=question):
                result = assess(question, [first, second], [], as_of=DAY)
                self.assertFalse(result["conflicts"])
        hours = [source(1, "Redwood opens at 08:00 each Monday.", title="Redwood hours"),
                 source(2, "Redwood opens at 09:00 each Monday.", title="Redwood update")]
        self.assertTrue(assess("Compare the hours at Redwood and Prairie.", hours, [], as_of=DAY)["conflicts"])

    def test_clock_meridiem_and_monetary_units_are_part_of_the_value(self):
        from integrations.research import _anchored_claim

        for text, wrong in [("The guided walk begins at 09:00 AM.", "The guided walk begins at 09:00 PM."),
                            ("Basic admission costs USD 25.", "Basic admission costs EUR 25."),
                            ("Children pay EUR 8, adults pay GBP 15.", "Children pay GBP 8, adults pay EUR 15.")]:
            with self.subTest(text=text):
                record = source(1, text)
                claim = model_claim(record, wrong, text)
                self.assertIsNone(_anchored_claim(claim, "What was reported?", {"S1": text}))
                result = assess("What was reported?", [record], [claim], as_of=DAY)
                self.assertNotEqual(result["status"], "supported")
                valid = assess("What was reported?", [record], [model_claim(record, text, text)], as_of=DAY)
                self.assertEqual(valid["status"], "supported")
        walk = source(1, "The guided walk begins at 09:00 AM.")
        for time, conflict in (("09:00 PM", True), ("9:00 am", False), ("09:00", False)):
            peer = source(2, f"The guided walk begins at {time}.")
            self.assertEqual(bool(assess("What was reported?", [walk, peer], [], as_of=DAY)["conflicts"]), conflict)

    def test_naming_a_required_measure_does_not_establish_its_value(self):
        page = source(1, "As of 2025-02-14, Teal costs USD 17.")
        question = "What is the current price of Teal?"
        claim = model_claim(page, "The price is unverified.", page["excerpt"])
        ledger = assess(question, [page], [claim], as_of=DAY)
        self.assertNotEqual(ledger["status"], "supported")
        self.assertIn({"reason": "unconfirmed", "field": "price"}, ledger["gaps"])

    def test_an_accepted_claim_does_not_erase_a_missing_detail(self):
        price = "Copper Theater tickets cost €17."
        schedule = "Copper Theater opens at 10:00."
        address = "Copper Theater is in Denver."
        hebrew = "מה מחיר הכרטיס ושעות הפתיחה של Copper Theater?"
        he_price = "מחיר הכרטיס של Copper Theater הוא €17"
        hours = "What are the opening hours at Copper Theater?"
        for question, text, missing in (
            (hebrew, he_price + ".", "opening_hours_missing"),
            (hebrew, he_price + " ושעות הפתיחה הן 10:00 עד 17:00.", None),
            (hours, address, "opening_hours_missing"),
            (hours, "Copper Theater publishes opening hours on page 13.", "opening_hours_missing"),
            (hours, "Copper Theater opens at 9 am.", None),
            (hours, "Copper Theater is closed.", None),
            (hours, "Copper Theater is open 24/7.", None),
            ("What are the opening hours on Sunday?", "Copper Theater is closed Saturday.", "opening_hours_missing"),
            ("What is the current ticket price, preferably including opening hours?", price, None),
        ):
            with self.subTest(question=question, text=text):
                page = source(1, "As of 2025-02-14, " + text)
                verdict = assess(question, [page], [model_claim(page, text, page["excerpt"])], as_of=DAY)
                self.assertEqual(verdict["status"], "partial" if missing else "supported")
                if missing:
                    self.assertIn(missing, {gap["reason"] for gap in verdict["gaps"]})

        question = "What are the ticket price and opening hours at Copper Theater?"
        pages = [source(i, "As of 2025-02-14, " + text) for i, text in enumerate((price, schedule), 1)]
        answers = [model_claim(page, text, page["excerpt"]) for page, text in zip(pages, (price, schedule))]
        self.assertEqual(assess(question, pages, answers[:1], as_of=DAY)["status"], "partial")
        self.assertEqual(assess(question, pages, answers, as_of=DAY)["status"], "supported")

        for question, text, expected in (
            ("What is the median waiting time at Copper Theater?", address, "partial"),
            ("What is the average wait in minutes?", address, "partial"),
            ("Which mountain is highest in Norway?", "Galdhøpiggen is Norway's tallest mountain.", "supported"),
            ("What does bandwidth mean in computing?", "Bandwidth is channel capacity.", "supported"),
        ):
            with self.subTest(question=question):
                page = source(1, text)
                result = assess(question, [page], [model_claim(page, text, text)], as_of=DAY)
                self.assertEqual(result["status"], expected)

    def test_old_schedule_does_not_establish_present_hours(self):
        first = source(1, "As of 2021-01-05, Redwood opens at 09:00.", url="https://redwood.example/visit")
        second = source(2, "Redwood opens weekdays at 09:00 as of 2020-04-07.", url="https://local.example/calendar")
        claim = model_claim(first, "Redwood opens at 09:00.", first["excerpt"])
        claim["corroboration"] = {"source": second["id"], "quote": second["excerpt"]}
        for question in ("What are the opening hours of Redwood?", "מהן שעות הפעילות של Redwood?"):
            with self.subTest(question=question):
                ledger = assess(question, [first, second], [claim], as_of=DAY, require_corroboration=True)
                self.assertNotEqual(ledger["status"], "supported")
                self.assertIn({"reason": "current_observation_missing", "date": DAY.isoformat()}, ledger["gaps"])
        old = assess("What were the historical opening hours of Redwood?", [first], [claim], as_of=DAY)
        self.assertNotIn("current_observation_missing", {gap["reason"] for gap in old["gaps"]})

    def test_corroboration_keeps_exact_peer_span_and_rejects_wrong_or_copied_evidence(self):
        question = "When did the Northport bridge open?"
        a = source(1, "Northport Bridge opened in 1984.", url="https://local.example/bridge")
        quote = "Traffic began crossing Northport Bridge in 1984."
        b = source(2, "Transport history. " + quote, url="https://journal.example/transport")
        claim = model_claim(a, a["excerpt"], a["excerpt"])
        claim["corroboration"] = {"source": "S2", "quote": quote}
        result = assess(question, [a, b], [claim], require_corroboration=True)
        self.assertEqual(result["status"], "supported")
        anchor = result["findings"][0]["corroboration"]
        self.assertEqual(b["excerpt"][anchor["start"]:anchor["end"]], quote)
        self.assertIn("[S1] [S2]", render_answer(question, [a, b], result))
        for blocked in (
            dict(b, url="https://news.local.example/bridge"), dict(b, url="https://web.archive.org/web/page"),
            dict(b, url="https://web.archive.org/web/20071202030405/https://press.local.example/report"),
            dict(b, excerpt="Traffic began crossing Northport Bridge in 1985."), dict(b, excerpt=a["excerpt"]),
            dict(b, excerpt="False claim: " + quote),
        ):
            with self.subTest(peer=blocked):
                self.assertEqual(assess(question, [a, blocked], [claim], require_corroboration=True)["status"], "partial")
        del claim["corroboration"]
        self.assertEqual(assess(question, [a, b], [claim], require_corroboration=True)["status"], "partial")

    def test_news_and_weather_check_subject_day_and_kind_before_using_a_passage(self):
        from integrations.research_relevance import live_passage, live_topic

        for documentary in ("Find sources on the history of BBC News", "Search for how rain forms",
                            "Look up the film Rain", "Read https://example.org/news/today"):
            self.assertIsNone(live_topic(documentary))
        today = DAY.isoformat()
        report = source(1, "Northport opened its ferry terminal.", published_at=today)
        self.assertEqual(live_passage("Latest news about Northport", report, DAY), report["excerpt"])
        for wrong in (dict(report, updated_at=today, published_at="2017-01-01"),
                      dict(report, excerpt="Southport opened its ferry terminal."),
                      dict(report, excerpt="Northport opened the terminal in 1982."),
                      dict(report, url="https://en.wikipedia.org/wiki/Northport"),
                      dict(report, title="Northport (television series)")):
            self.assertIsNone(live_passage("Latest news about Northport", wrong, DAY))

        for query, passage, acceptable in (
            ("Weather in Ashdod today?", "Ashdod should reach 20 °C tomorrow.", False),
            ("Weather in Ashdod tomorrow?", "Ashdod should reach 20 °C tomorrow.", True),
            ("Weather in Ashdod tomorrow?", "Ashdod should reach 20 °C on 2025-02-15.", True),
            ("Weather in Ashdod today?", "Ashdod is usually around 20 °C.", False),
            ("Weather in Ashdod today?", "Ashdod is currently 20 °C.", True),
            ("מה המזג אוויר באשדוד היום?", "באשדוד היום צפויות 20 מעלות.", True),
            ("Did it rain in Ashdod today?", "Today in Ashdod it reached 20 °C.", False),
        ):
            with self.subTest(query=query, passage=passage):
                row = dict(report, excerpt=passage)
                self.assertEqual(live_passage(query, row, DAY), passage if acceptable else None)

    def test_current_lookup_matches_the_requested_subject_on_the_read_page(self):
        from integrations.research_relevance import discovery_match

        query = "What are the current opening hours of Cedar Observatory?"
        self.assertFalse(discovery_match(query, source(1, "Cedar Cafe opening hours are ten to six.")))
        self.assertTrue(discovery_match(query, source(1, "Cedar Observatory opens at ten.")))
        query = "What is the latest count in the brown bird census?"
        self.assertTrue(discovery_match(query, source(1, "The bird census counted 17 brown thrushes.")))
        self.assertFalse(discovery_match(query, source(1, "The pottery exhibition counted 17 teapots.")))
        query = "Who is the prime minister of New Zealand?"
        self.assertFalse(discovery_match(query, source(1, "Meet the prime minister of the United Kingdom.")))
        self.assertTrue(discovery_match(query, source(1, "The prime minister of New Zealand addresses parliament.")))

    def test_excerpt_ranks_a_conjugated_predicate_in_context_but_quotes_the_original(self):
        from integrations.research import extract_excerpt

        query = "Does Juniper permit tarps? Does Pelican accept bicycles?"
        statement = "Pelican accepts covered bicycles on both routes."
        noise = " General information about the timetable. " * 35
        body = "To accept the permit, return the slip. Pelican." + noise + statement + noise
        passage, relevance = extract_excerpt({"text": body}, query, limit=145)
        self.assertIn(statement, passage)
        self.assertIn(passage, body)
        self.assertEqual(2, relevance)  # only the two literal terms count

    def test_bilingual_navigation_preserves_literals_and_never_creates_evidence(self):
        from integrations.research import extract_excerpt
        from integrations.research_plan import rank_results

        for query, statement, exact in (
            ("מהי מגבלת האחסון של Atlas בתיעוד?", "The Atlas storage limit is 26 GB per project.", 1),
            ("What is the storage limit in Atlas documentation?", "Atlas מאפשרת אחסון של עד 26 GB.", 1),
            ("מה נדרש עבור הגירת מסד נתונים וגיבוי?", "Database migration requires a backup.", 0),
        ):
            body = "Atlas. " + "Navigation. " * 80 + statement + " Footer." * 90
            passage, relevance = extract_excerpt({"text": body}, query, limit=145)
            self.assertIn(statement, passage)
            self.assertIn(passage, body)
            self.assertEqual(relevance, exact)
            pages = [{"title": "Atlas index", "url": "https://a.example/index"},
                     {"title": statement, "url": "https://b.example/manual"}]
            self.assertEqual(rank_results(pages, query)[0], pages[1]["url"])

    def test_excerpt_does_not_infer_relevance_from_a_suffix_or_expand_identifiers(self):
        from integrations.research import extract_excerpt

        for query, text in (("accept", "accepts"), ("__slots", "__slotss"), ("port500", "port500s"),
                            ("was", "wass"), ("sundial", "sundials")):
            with self.subTest(query=query):
                body = "First paragraph. " * 30 + text
                excerpt, relevance = extract_excerpt({"text": body}, query, limit=85)
                self.assertEqual(0, relevance)
                self.assertEqual(body[:85].strip(), excerpt)

    def test_event_date_excerpt_retains_action_and_day_beyond_matching_title(self):
        from integrations.research import extract_excerpt

        query = "On what date did North Grove Hall open?"
        context = "North Grove Hall has a spacious hall and exhibition gallery. " * 20
        statement = "The building was inaugurated on 12 June 1982."
        body = context + "The 1957 design remains in the archive. " + statement + " Interior maps. " * 40
        excerpt, _ = extract_excerpt({"text": body}, query, limit=240)
        self.assertIn(statement, excerpt)
        self.assertIn(excerpt, body)

    def test_requested_edition_prefers_its_result_over_an_earlier_winner(self):
        from integrations.research import extract_excerpt

        query = "Who won the 1997 Red Valley Cup final?"
        old = "The lower valley team won the 1982 Red Valley Cup final. "
        actual = "Bears beat Badgers on penalties - 1997"
        page = "A catalogue of Red Valley Cup finals" + (old * 30) + "\n" + actual + "\n" + ("Gallery. " * 40)
        excerpt, _ = extract_excerpt({"text": page}, query, limit=240)
        self.assertIn(actual, excerpt)
        story = "The 1997 edition featured the defending champions. " + ("Program details. " * 90)
        result = "Badgers won the Red Valley Cup after a close final."
        excerpt, _ = extract_excerpt({"text": story + result, "title": "1997 Red Valley Cup final"}, query, limit=240)
        self.assertIn(result, excerpt)

    def test_omitted_text_requires_unique_literal_span_and_preserves_negation(self):
        from integrations.research import _anchored_claim

        claim = {"source": "S1", "text": "The games took place in Glenwood in 1994.",
                 "quote": "The 1994 games…took place in Glenwood."}
        question = "When did the games take place in Glenwood?"
        passage = "The 1994 games, held in June, took place in Glenwood."
        self.assertEqual(_anchored_claim(dict(claim), question, {"S1": passage})["quote"], passage)
        for invalid in (passage + " " + passage, passage.replace(", held in June,", " never"),
                        passage.replace(", held in June,", "x" * 455)):
            self.assertIsNone(_anchored_claim(dict(claim), question, {"S1": invalid}))

    def test_only_a_requested_edition_can_be_scoped_by_its_own_article_title(self):
        from integrations.research import _anchored_claim

        quote = "Alder won against Cedar in the final."
        claim = {"text": "Alder won the 1981 Valley Cup against Cedar.", "source": "S2", "quote": quote}
        docs = {"S2": quote}
        title = {"S2": "1981 Valley Cup final"}
        self.assertIsNotNone(_anchored_claim(dict(claim), "Who won the 1981 Valley Cup final?", docs, title))
        self.assertIsNone(_anchored_claim(dict(claim), "Who won the 1981 Valley Cup final?", docs, {"S2": "1982 Valley Cup final"}))
        self.assertIsNone(_anchored_claim(dict(claim), "In which year was the Valley Cup inaugurated, 1981 or 1982?", docs, title))
        self.assertIsNone(_anchored_claim(dict(claim), "Who won the 1981 Valley Cup final?", docs, {"S2": "1981 weather archive"}))

    def test_authorship_excerpt_preserves_byline_instead_of_a_reviewers_name(self):
        from integrations.research import extract_excerpt

        byline = "Hidden Vale is a historical novel by the writer C. M. North."
        text = byline + " The port town. " * 100 + "Many critics wrote about the novel Hidden Vale."
        excerpt, _ = extract_excerpt({"text": text}, "Who wrote the novel Hidden Vale?", limit=160)
        self.assertIn(byline, excerpt)
        self.assertIn(excerpt, text)

    def test_bounded_verifier_keeps_source_context_and_can_drop_irrelevant_navigation(self):
        import json
        from models import RunBudget
        from integrations.research import _fit_verification

        roots = [source(1, "Cedar elected Vale. The decision is subject to review."),
                 source(2, "Vale received the Cedar appointment."),
                 source(3, "An earlier Cedar election was disputed and overturned."),
                 source(4, "Navigation only. " * 180)]
        claims = [model_claim(roots[0], "Cedar elected Vale.", "Cedar elected Vale.")]
        peer = {"source": "S2", "start": 0, "end": len(roots[1]["excerpt"]), "quote": roots[1]["excerpt"]}
        options = [[peer]]
        old = {"claims": [{**claims[0], "other_publisher_passages": [{"candidate": 0, **peer}]}],
               "source_context": roots, "as_of_utc": "2026-12-02"}
        budget = RunBudget(max_tokens=1800)
        _, _, system, fitted = _fit_verification("Who did Cedar elect?", claims, options, roots, budget,
                                                  False, "X" * 3000, old)
        encoded = json.dumps(fitted, ensure_ascii=False, separators=(",", ":"))
        self.assertLessEqual(64 + len(system.encode()) + len(encoded.encode()) + 120, budget.max_tokens)
        self.assertIn("subject to review", encoded)
        self.assertIn("disputed and overturned", encoded)
        self.assertNotIn("Navigation only", encoded)

    def test_result_and_event_year_must_fit_one_literal_quote(self):
        from integrations.research import _anchored_claim
        query = "Who won the 1981 Valley Cup?"
        quote = "Cedar won against Alder."
        passage = "In the 1981 Valley Cup final, the score was tied. " + quote
        row = {"text": "Cedar won the 1981 Valley Cup against Alder.", "source": "S1", "quote": quote}
        self.assertEqual(_anchored_claim(dict(row), query, {"S1": passage})["quote"], passage)
        self.assertIsNone(_anchored_claim(dict(row), query, {"S1": "Last updated 1981. " + quote}))

    def test_current_dated_value_beats_stale_table_without_model(self):
        first = source(1, "As of 2021-04-15, Lake-81 costs USD 18.")
        fresh = source(2, "As of 2025-02-14, Lake-81 costs USD 26.")
        query = 'What is the price of "Lake-81" today?'
        result = assess(query, [first, fresh], [], as_of=DAY)
        self.assertEqual(result["status"], "supported")
        row, = result["findings"]
        self.assertEqual((row["source"], row["kind"]), ("S2", "explicit"))
        self.assertEqual(fresh["excerpt"][row["start"]:row["end"]], row["quote"])
        self.assertIn("USD 26. [S2]", render_answer(query, [first, fresh], result))

    def test_stale_stock_and_undated_price_are_partial_even_if_model_agrees(self):
        old = source(1, "As of 2018-01-12, Lake-81 costs USD 18.")
        other = source(2, "Lake-81 may be pre-ordered.", updated_at=DAY.isoformat())
        query = "Can I order Lake-81 today and what is the price?"
        row = model_claim(old, "You can order Lake-81 for USD 18.", "Lake-81 costs USD 18.")
        result = assess(query, [old, other], [row], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(any(g["reason"] == "current_observation_missing" for g in result["gaps"]))
        answer = render_answer(query, [old, other], result)
        self.assertIn("USD 18", answer)
        self.assertNotIn(row["text"], answer)

    def test_conflicting_prices_and_copied_pages_are_distinct_checks(self):
        first = source(1, "As of 2025-02-14, Lake-81 costs USD 26.")
        other = source(2, "As of 2025-02-14, Lake-81 costs USD 92.")
        mirror = source(3, first["excerpt"].replace(" ", "  "))
        for query in ('What is the price of "Lake-81"?', 'מה המחיר של "Lake-81"?'):
            result = assess(query, [first, other, mirror], [], as_of=DAY)
            self.assertEqual(result["status"], "partial")
            self.assertIn({"field": "price", "sources": ["S1", "S2"]}, result["conflicts"])
            self.assertEqual(result["duplicates"], [{"source": "S3", "same_as": "S1"}])
            self.assertNotIn("S3", [f["source"] for f in result["findings"]])
            self.assertIn("[S1] [S2]", render_answer(query, [first, other, mirror], result))

    def test_stock_and_eligibility_require_the_polarity_of_the_complete_source_sentence(self):
        for query, passage, claim, quote in (
            ("Is Alder Paper in stock today?", "As of 2025-02-14, Alder Paper is not currently in stock.",
             "Alder Paper is in stock.", "in stock."),
            ("Are graduates eligible?", "Graduates are not yet eligible.", "Graduates are eligible.", "eligible."),
            ("האם בוגרים זכאים?", "בוגרים אינם זכאים.", "בוגרים זכאים.", "זכאים."),
            ("Are members eligible?", "Members are eligible only if the annual review is complete.",
             "Members are eligible.", "Members are eligible"),
            ("Are members eligible?", "It is unclear whether members are eligible.",
             "Members are eligible.", "members are eligible."),
            ("Are graduates eligible?", "Graduates are not ineligible.", "Graduates are ineligible.", "ineligible."),
        ):
            with self.subTest(claim=claim):
                row = source(1, passage)
                result = assess(query, [row], [model_claim(row, claim, quote)], as_of=DAY)
                self.assertEqual(result["status"], "partial")
                self.assertTrue(all(x["kind"] == "excerpt" for x in result["findings"]))
                correct = model_claim(row, passage, passage)
                self.assertEqual(assess(query, [row], [correct], as_of=DAY)["status"], "supported")

    def test_agreeing_and_conflicting_negations_are_distinct_with_matching_scope(self):
        one = source(1, "Alder graduates are not currently eligible.")
        two = source(2, "Alder graduates are ineligible.")
        self.assertEqual(assess("Are graduates eligible?", [one, two], [], as_of=DAY)["conflicts"], [])
        three = source(3, "Alder graduates are eligible.")
        check = assess("Are graduates eligible?", [one, two, three], [], as_of=DAY)
        self.assertIn({"field": "eligibility", "sources": ["S1", "S3"]}, check["conflicts"])
        other = source(4, "Oak graduates are eligible.")
        self.assertEqual(assess("Are graduates eligible?", [one, other], [], as_of=DAY)["conflicts"], [])

        dated = source(1, "As of 2025-02-14, Cedar is in stock. As of 2025-02-14, Alder is not in stock.")
        quote = dated["excerpt"].split(". ")[0]
        result = assess('Is "Cedar" in stock today?', [dated], [model_claim(dated, quote, quote)], as_of=DAY)
        self.assertEqual(result["status"], "supported")

    def test_partial_scope_and_unverifiable_condition_are_visible_in_hebrew(self):
        first = source(1, "מדריך הדגם Lake-81 זמין לציבור.")
        second = source(2, "נכון ל־2025-02-14, Lake-18 קיים במלאי.")
        query = 'האם "Lake-81" קיים במלאי וניתן להזמין היום?'
        claim = model_claim(second, "הדגם קיים במלאי.", "Lake-18 קיים במלאי.")
        result = assess(query, [first, second], [claim], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertIn("אפשרות להזמין", render_answer(query, [first, second], result))
        self.assertTrue(needs_search(query, [first, second]))

    def test_adjacent_offer_date_does_not_date_the_claim(self):
        row = source(1, "As of 2025-02-14, Lake-81 costs USD 27. Lake-18 costs USD 16.")
        query = "What is the price of Lake-18 today?"
        claim = model_claim(row, "Lake-18 costs USD 16.", "Lake-18 costs USD 16.")
        for proposal in (claim, dict(claim, quote=row["excerpt"])):
            self.assertEqual(assess(query, [row], [proposal], as_of=DAY)["status"], "partial")

    def test_preorder_does_not_verify_orderability_even_with_fresh_date(self):
        row = source(1, "As of 2025-02-14, Lake-81 can be pre-ordered. General release date is unknown.")
        query = "Can I order Lake-81 today?"
        claim = model_claim(row, "You can order Lake-81.", row["excerpt"])
        self.assertEqual(assess(query, [row], [claim], as_of=DAY)["status"], "partial")

    def test_preference_does_not_become_a_required_technical_constraint(self):
        row = source(1, "The protocol is documented in appendix G.")
        query = "Which appendix documents the protocol? Preferably include the release version."
        claim = model_claim(row, "Appendix G.", row["excerpt"])
        self.assertEqual(assess(query, [row], [claim], as_of=DAY)["status"], "supported")

    def test_ttl_for_stable_and_mixed_topic(self):
        self.assertEqual(cache_age("Show the historical geology manual"), 900)
        for query in ("Check the manual for the latest figures", "Compare prices in the manual",
                      "Find the fees in the documentation", "Check the manual for service charges",
                      "מה התעריף לפי המפרט?", "מחיר ושעות מלאי", "unclassified request"):
            self.assertEqual(cache_age(query), 0)

    def test_reference_instant_is_not_an_entity_and_mixed_time_keeps_today(self):
        archived = source(1, "As of 2021-01-12, Lake-81 costs USD 18.")
        query = "As at 2025-02-14T09:00:03+00:00, what was its original price, and what is the price today?"
        result = assess(query, [archived], [model_claim(archived, "It costs USD 18.", archived["excerpt"])], as_of=DAY)
        self.assertFalse(any("literal" in c for c in result["constraints"]))
        self.assertIn({"reason": "current_observation_missing", "date": "2025-02-14"}, result["gaps"])
        self.assertEqual(result["status"], "partial")

    def test_an_older_comparison_date_cannot_validate_todays_price(self):
        old = source(1, "As of 2018-04-12, Lake-81 costs USD 17.")
        query = "Compare the price of Lake-81 today with the price as of 2018-04-12."
        invented = model_claim(old, "Today Lake-81 costs USD 17.", old["excerpt"])
        result = assess(query, [old], [invented], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertNotIn(invented["text"], render_answer(query, [old], result))
        history = model_claim(old, old["excerpt"], old["excerpt"])
        result = assess(query, [old], [history], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["findings"][0]["kind"], "interpretation")

    def test_anchored_price_remains_useful_when_stock_is_unknown(self):
        current = source(1, "As of 2025-02-14, Lake-81 costs USD 26.")
        query = 'What is the price of "Lake-81" and is it in stock?'
        price = model_claim(current, "Lake-81 costs USD 26.", current["excerpt"])
        result = assess(query, [current], [price], as_of=DAY)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([r["kind"] for r in result["findings"]], ["interpretation"])
        answer = render_answer(query, [current], result)
        self.assertIn("Lake-81 costs USD 26. [S1]", answer)
        self.assertIn("Still unverified — stock", answer)

    def test_mark_partial_if_any_checked_claim_was_dropped(self):
        src = source(1, "Lake-81 is an experimental sample.")
        rows = [model_claim(src, src["excerpt"], src["excerpt"]), model_claim(src, "It is a certified release.", "Certified release.")]
        result = assess("How is Lake-81 described?", [src], rows, as_of=DAY)
        self.assertEqual((result["status"], len(result["findings"])), ("partial", 1))
        self.assertIn({"reason": "incomplete_support"}, result["gaps"])

    def test_two_compared_models_keep_their_own_context_and_cost(self):
        rows = [source(1, "As of 2025-02-14, Lake-81 costs USD 26."), source(2, "As of 2025-02-14, Lake-18 costs USD 31.")]
        query = 'Compare the prices for "Lake-81" and "Lake-18" today.'
        proposals = [model_claim(r, r["excerpt"], r["excerpt"]) for r in rows]
        result = assess(query, rows, proposals, as_of=DAY)
        self.assertEqual(result["status"], "supported")
        proposals[0]["text"] = proposals[0]["text"].replace("Lake-81", "Lake-18")
        changed = assess(query, rows, proposals, as_of=DAY)
        self.assertEqual(changed["status"], "partial")
        self.assertNotIn(proposals[0]["text"], render_answer(query, rows, changed))

    def test_unrelated_sports_summary_cannot_complete_multipart_question(self):
        summary = "The Ibis scored three goals."
        row = source(1, summary)
        query = "How many goals were scored, and what is the ticket price today?"
        self.assertEqual(assess(query, [row], [], as_of=DAY, score_summary=summary)["status"], "partial")


class PartialVerifierTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_verdict_can_verify_only_an_explicit_subset(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from integrations.research import _supported_claims

        rows = [{"text": "It is available now.", "source": "S1", "quote": "Price to be announced."},
                {"text": "Price pending.", "source": "S2", "quote": "Price confirmation is pending."}]
        gateway = SimpleNamespace(generate=AsyncMock())
        for indexes, accepted in (([1], True), ([True], False), ([1, 1], False), ([2], False), ("1", False)):
            with self.subTest(indexes=indexes):
                verdict = json.dumps({"supported": False, "supported_parts": indexes})
                gateway.generate.return_value = SimpleNamespace(text=verdict, simulated=False)
                result = await _supported_claims(gateway, "What is on offer?", rows, None)
                expected = [dict(rows[1], partial=True)] if accepted else []
                self.assertEqual(result, expected)
                self.assertIs(gateway.generate.call_args.kwargs["allow_external"], False)


class RateCalculationTests(unittest.TestCase):
    def test_dated_unit_rate_multiplies_only_requested_units_and_retains_quote(self):
        from integrations.research_cost import rate_component
        item = source(1, "Schedules\nAs of 2025-02-14, Wind Studio costs USD 0.125 per request.")
        query = 'What is the total cost of 1,200 requests on the "Wind Studio" plan in USD?'
        result = rate_component(query, [item], DAY)
        self.assertEqual((result["kind"], result["quantity"], result["amount"], result["currency"]),
                         ("calculated", 1200, "150.000", "USD"))
        self.assertEqual(item["excerpt"][result["start"]:result["end"]], result["quote"])
        self.assertIn("1200 × USD 0.125 = USD 150.000", result["text"])
        hebrew = rate_component('כמה יעלו 15 שעות במסלול "River"?',
                                [source(1, "נכון ל־2025-02-14, River עולה ILS 1.45 לשעה.")], DAY)
        self.assertEqual(hebrew["amount"], "21.75")
        self.assertIn("רכיב שימוש", hebrew["text"])

    def test_unbound_operands_and_ambiguous_rates_do_not_generate_totals(self):
        from integrations.research_cost import rate_component
        question = 'How much would 30 GB cost on the "River" plan?'
        rate = "As of 2025-02-14, River costs EUR 0.09 per GB."
        item = source(1, rate)
        for change in ("How much would 30 GiB cost on the River plan?",
                       question.replace("30 GB", "30 GB and 60 requests"),
                       question.replace("River", "Bay"),
                       question.replace("the \"River\" plan", "the River plan in the Osaka region"),
                       question.replace("cost", "cost in CAD"),
                       question.replace("30 GB", "1.5 GB")):
            with self.subTest(change=change):
                self.assertIsNone(rate_component(change, [item], DAY))
        for evidence in ([source(1, rate.replace("2025", "2021"))],
                         [source(1, rate.replace("per GB.", "per GB after the minimum."))],
                         [source(1, rate.replace("EUR", "$"))],
                         [item, source(2, rate.replace("0.09", "0.07"))]):
            with self.subTest(evidence=evidence):
                self.assertIsNone(rate_component(question, evidence, DAY))
