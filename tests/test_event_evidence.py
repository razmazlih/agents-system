"""Synthetic public listings; no network access or named schedules."""

from datetime import datetime, timezone
import json
import unittest

from integrations.event_evidence import artist, inspect_listing


NOW = datetime(2033, 4, 19, 18, 0, tzinfo=timezone.utc)
SUBJECT = "ענבר שלהבת"
START = "2033-04-19T21:30:00+03:00"
HALL = "אולם הפרפרים"


def event(**fields):
    return {"@context": "https://schema.org", "@type": "MusicEvent", "name": SUBJECT,
            "startDate": START, "eventStatus": "https://schema.org/EventScheduled",
            "location": {"@type": "Place", "name": HALL, "address": {"addressLocality": "נחל דרור"}},
            **fields}


def markup(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def listing(text):
    return inspect_listing(text, SUBJECT, now=NOW)


class ConcertQueryTests(unittest.TestCase):
    def test_named_performance_variants(self):
        for text in ("מתי ההופעה הבאה של {}?", "מתי ההופעה הקרובה של {}?", "מתי יש ל{} הופעה?",
                     "מתי תתקיים ההופעה הבאה של {}?", "מתי {} תופיע שוב?", "מתי מופיעה {} שוב?",
                     "מתי יש הופעות של {}?", "לוח ההופעות של {}", "באיזה תאריך המופע הבא של {}?"):
            with self.subTest(text=text):
                self.assertEqual(artist(text.format(SUBJECT)), SUBJECT)
        for text in ("When is Blue Harbor's next concert?", "When is Blue Harbor’s next show?",
                     "When will Blue Harbor perform next?", "When is Blue Harbor performing next?",
                     "When is the next Blue Harbor gig?"):
            with self.subTest(text=text):
                self.assertEqual(artist(text), "Blue Harbor")

    def test_no_lookup_for_unhandled_constraints_private_or_unrelated_context(self):
        for text in ("מתי ההופעה האחרונה של ענבר שלהבת?", "מתי ההופעה הבאה של נבחרת ישראל?",
                     "מתי ההופעה הבאה של הירח?", "מתי ההופעה שלי?", "מתי ההופעה הבאה של חבר שלי?",
                     "מתי ההופעה הבאה של ענבר שלהבת בבאר שבע?", "מתי תופיע ענבר שלהבת מחר?",
                     "מתי ההופעה הבאה של ענבר שלהבת? תשלח לעידו", "מתי ההופעה הקרובה של ענבר/שלהבת?",
                     "מתי ההופעה הבאה של ענבר\nשלהבת?", "מתי ההופעה הבאה של ענבר שלהבת או אורן?",
                     "When is Blue Harbor's next concert in Brighton?", "When is my band's next concert?",
                     "When is the next Blue Harbor concert near me?", "When is Blue/Harbor's next concert?",
                     "When is the next court appearance?", "When will Blue Harbor perform next month?"):
            with self.subTest(text=text):
                self.assertIsNone(artist(text))


class ConcertListingTests(unittest.TestCase):
    def test_first_future_instant_across_offsets_past_and_other_performers(self):
        page = markup([event(startDate="2033-04-19T22:00:00+04:00"),  # exactly now
                       event(startDate="2033-04-19T19:20:00+01:00", name=SUBJECT + " הצעירה"),
                       event(startDate="2033-04-19T19:25:00+01:00", performer={"name": "שם אחר"}),
                       event(startDate="2033-04-19T19:00:00Z"), event()])
        self.assertEqual(listing(page), {"status": "scheduled", "start": START,
                                         "venue": HALL + ", נחל דרור", "name": SUBJECT})

    def test_performer_must_match_record_not_a_nearby_headline(self):
        item = event(**{"@type": "Event"}, name="ערב כינורות", performer=[{"name": SUBJECT}])
        result = listing(markup({"@context": "https://schema.org", "@graph": [item]}))
        self.assertEqual(result["name"], "ערב כינורות")
        self.assertIsNone(listing(f"<h1>{SUBJECT}</h1>" + markup(event(name="ערב כינורות"))))
        self.assertIsNone(listing(markup(event(performer={"name": SUBJECT + " אורחת"}))))

    def test_fail_closed_on_invalid_expired_postponed_or_conflicting_information(self):
        for item in (event(startDate="2033-04-19"), event(startDate="2033-04-19T20:20:00"),
                     event(startDate="2033-04-19T20:20:00+03:00"), event(startDate="2033-04-31T22:00:00Z"),
                     event(startDate="2033-04-19T21:20:00+01:61"), event(eventStatus="EventCancelled"),
                     event(startDate="2033-04-19T21:20:00-00:00"), event(endDate="2033-04-18T11:00:00Z"),
                     event(eventStatus="https://schema.org/EventPostponed"), event(location="<b>Hall</b>"),
                     event(location="Hall\u202e"), event(location="A" * 2_000), event(eventStatus=[]),
                     event(**{"@type": "NewsArticle"}), event(name="האירוע בוטל", performer={"name": SUBJECT}),
                     [event(), event(eventStatus="EventCancelled")], [event(), event(location="אולם אחר")]):
            with self.subTest(item=str(item)[:100]):
                self.assertIsNone(listing(markup(item)))
        self.assertIsNone(inspect_listing(markup(event()), SUBJECT, now=NOW.replace(tzinfo=None)))

    def test_scripts_templates_nested_recommendations_and_malformed_records(self):
        payload = markup(event())
        for text in (f"<template>{payload}</template>", f"<div hidden>{payload}</div>",
                     f"<pre>{payload}</pre>", f"<del>{payload}</del>",
                     payload.replace("application/ld+json", "text/javascript"),
                     markup({"@type": "Article", "about": event()}),
                     markup(event(**{"@context": "https://untrusted.example"})),
                     payload.replace("<script ", '<script aria-hidden="true" '),
                     payload.replace('"startDate":', '"startDate": "old", "startDate":'),
                     payload[:-18], markup([event()] * 193), " " * 525_000 + payload):
            with self.subTest(text=text[:35]):
                self.assertIsNone(listing(text))

    def test_stale_missing_or_contradictory_fields_do_not_invent_a_show(self):
        self.assertIsNone(listing(markup(event(performer=[]))))
        self.assertIsNone(listing(markup(event(name=None, performer=SUBJECT))))
        self.assertIsNone(listing(markup(event(startDate=None, datePublished=START))))
        self.assertIsNone(listing(markup(event()) + f"<p>אין הופעות קרובות של {SUBJECT}</p>"))
        self.assertEqual(listing(markup([event(eventStatus="EventCancelled"),
                                         event(startDate="2033-04-22T20:00:00Z")]))["start"],
                         "2033-04-22T20:00:00+00:00")

    def test_only_an_explicit_subject_bound_absence_is_a_result(self):
        phrase = f"אין תאריכים קרובים כרגע - הופעות קרובות של {SUBJECT}"
        heading = f"<h2>אין תאריכים קרובים כרגע<span> - הופעות קרובות של {SUBJECT}</span></h2>"
        self.assertEqual(listing(heading), {"status": "unlisted", "quote": phrase})
        dated = f"נכון ל-19 באפריל 2033: אין כרגע הופעה מוכרזת של {SUBJECT} בחנויות הכרטיסים שאנחנו סורקים"
        paragraph = "<p>" + dated.replace(SUBJECT, f"<b>{SUBJECT}</b>") + ", ואין הטבה פעילה.</p>"
        self.assertEqual(listing(paragraph), {"status": "unlisted", "quote": dated})
        for page in (paragraph.replace("2033", "2032"), phrase + " הצעירה", heading + markup(event()),
                     f"<script>{phrase}</script>", f"<title>{phrase}</title>", f"<div hidden>{phrase}</div>",
                     f"<textarea>{phrase}</textarea>", f"<del>{phrase}</del>", f"<blockquote>{phrase}</blockquote>",
                     f"<p style='display: none'>{phrase}</p>", f"<p>אין כרגע הנחה להופעה של {SUBJECT}.</p>",
                     "<p>אין תאריכים קרובים כרגע</p>", "<p>no results</p>", markup([])):
            with self.subTest(page=page[:64]):
                self.assertIsNone(listing(page))


class InternationalListingTests(unittest.IsolatedAsyncioTestCase):
    def test_full_date_without_time_requires_resolved_calendar_and_unambiguous_future_day(self):
        def check(day, **fields):
            return inspect_listing(markup(event(startDate=day, **fields)), SUBJECT, now=NOW, calendar=True)

        self.assertIsNone(check("2033-04-20"))  # Already today in some time zones
        self.assertIsNone(check("2033-04-31"))
        self.assertIsNone(check("2033-04-28", endDate="2033-04-27"))
        self.assertIsNone(check("2033-04-28", eventStatus="EventCancelled"))
        self.assertIsNone(listing(markup(event(startDate="2033-04-28"))))
        answer = check("2033-04-28")
        self.assertEqual(answer["date"], "2033-04-28")
        self.assertNotIn("start", answer)

    def test_calendar_notice_requires_performer_year_and_visible_text(self):
        notice = f"<p>Unfortunately there are no concert dates for {SUBJECT} scheduled in 2033.</p>"
        for bad in (notice.replace("2033", "2032"), notice.replace(SUBJECT, "Another Act"),
                    "<div hidden>" + notice + "</div>", notice + markup(event())):
            self.assertIsNone(inspect_listing(bad, SUBJECT, now=NOW, calendar=True))
        self.assertIsNone(listing(notice))
        self.assertEqual(inspect_listing(notice, SUBJECT, now=NOW, calendar=True)["year"], NOW.year)

    async def test_missing_scope_malformed_or_ambiguous_directory_never_selects_a_host(self):
        from unittest.mock import AsyncMock
        from integrations import artist_directory as directory
        from integrations.net import HTTPResponse
        from integrations.public_sources import WebProvider

        reader = AsyncMock()
        cap = WebProvider({"search_provider": "duckduckgo", "allowed_hosts": [],
                           "discover_sources": True}).capabilities["fetch"]
        scope = directory.scope(SUBJECT)
        for grant in ((), scope[:-1], scope[1:], directory.scope("Another Name")):
            self.assertIsNone(await directory.resolve(SUBJECT, grant, cap, reader))
        reader.request.assert_not_awaited()
        url = directory.article_url(SUBJECT)
        item = {"title": SUBJECT, "ns": 0, "pageprops": {"wikibase_item": "Q15"},
                "langlinks": [{"lang": "en", "title": "Summer Fields"}]}
        for pages in ([item, item], [dict(item, title=SUBJECT + " ועוד")], [dict(item, redirect=True)],
                      [dict(item, pageprops={"wikibase_item": "Q15&redirect=https://evil.invalid"})],
                      [dict(item, langlinks=[{"lang": "en", "title": "https://evil.invalid"}])], [{}]):
            reader.request.reset_mock()
            response = json.dumps({"query": {"pages": pages}}).encode()
            reader.request.return_value = HTTPResponse(200, {"content-type": "application/json"}, response, url)
            self.assertIsNone(await directory.resolve(SUBJECT, scope, cap, reader))
            reader.request.assert_awaited_once()
            self.assertEqual(reader.request.call_args.args, ("GET", url))

    def test_unicode_artist_names_retain_accents(self):
        from integrations import artist_directory as directory

        page = {"title": SUBJECT, "ns": 0, "pageprops": {"wikibase_item": "Q391"},
                "langlinks": [{"lang": "en", "title": "Été Doré"}]}
        self.assertEqual(directory.identity({"query": {"pages": [page]}}, SUBJECT), ("Q391", "Été Doré"))

    def test_mismatched_ids_deprecated_records_and_unsafe_slugs_fail_closed(self):
        from integrations import artist_directory as directory

        snak = {"property": "P3478", "snaktype": "value", "datatype": "external-id",
                "datavalue": {"type": "string", "value": "7214"}}
        record = {"id": "Q123$fixture", "type": "statement", "rank": "normal", "mainsnak": snak}
        for rows in ([record, record], [dict(record, rank="deprecated")], [dict(record, id="Q456$other")],
                     [dict(record, mainsnak=dict(snak, datavalue={"type": "string", "value": "12/../34"}))]):
            self.assertIsNone(directory.identifier({"claims": {"P3478": rows}}, "Q123"))
        url = "https://www.songkick.com/artists/7214/calendar"
        for other in (url + "?q=next", url.replace("7214", "72145"), url.replace("7214", "7214/redirect"),
                      url.replace("www.", "other.")):
            self.assertFalse(directory.matches_calendar(url, other))
