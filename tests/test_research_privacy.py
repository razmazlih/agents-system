"""Keep mixed and private turns out of direct public searches and check custom provider review."""

from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlsplit
from unittest import TestCase
from unittest.mock import patch

from integrations.net import HTTPResponse
from integrations.research_plan import refinement, refinement_scope
from tests import test_research_traversal as fixture


class ChatResearchPrivacyTests(TestCase):
    call = fixture.ResearchTraversalTests.call
    send = fixture.ResearchTraversalTests.send
    direct = fixture.ResearchTraversalTests.direct

    def setUp(self):
        fixture.ResearchTraversalTests.setUp(self)
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True, "follow_links": True,
                   "adaptive_research": True, "secondary_search": True})
        self.reads = []
        self.source = "https://museum.example.org/opening-hours"

        async def read(method, url, *, allowed_hosts, headers, body, **options):
            self.reads.append(url)
            host = urlsplit(url).hostname
            self.assertEqual((method, tuple(allowed_hosts), set(headers), body), ("GET", (host,), {"Accept"}, None))
            if host == "mwmbl.org" and urlsplit(url).path == "/api/v1/search/":
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            if host == "html.duckduckgo.com":
                response = f'<a class="result__a" href="{self.source}">Published opening hours</a>'
            else:
                self.assertEqual(url, self.source)
                response = "<p>The museum opens at 10:00 on Tuesday.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, response.encode(), url)

        self.transport.request = read

    def fresh_run(self, prompt):
        conversation = self.call("POST", "/conversations", {"title": "Scoped public inquiry"}, status=201)
        self.chat = "/conversations/" + conversation["id"]
        return self.call("GET", self.send(prompt))

    def test_direct_search_rechecks_the_user_turn_before_sending_even_public_looking_text(self):
        query = "Search online for the museum opening hours on Tuesday"
        self.assertTrue(self.direct(query)["result"]["sources"])
        self.reads.clear()
        followup = self.call("GET", self.send("What about Sunday?"))
        self.assertEqual(followup["plan"]["web_search"]["arguments"]["query"], query + " What about Sunday?")
        self.assertTrue(self.reads)
        state = self.app.state.integrations.state
        dispatch = state.start_chat_search

        def replace_query(profile, capability, arguments, *args, **kwargs):
            # Simulate a planner copying a topic from an unrelated message or tool result.
            changed = dict(arguments, query=query + " and the Old Observatory")
            return dispatch(profile, capability, changed, *args, **kwargs)

        for prompt in ("Search online for the sunrise time at Firth Bay", "What about Sunday?"):
            with self.subTest(prompt=prompt):
                self.direct(query)
                self.reads.clear()
                with patch.object(state, "start_chat_search", side_effect=replace_query):
                    run = self.call("GET", self.send(prompt))
                self.assertEqual((run["status"], self.reads), ("failed", []))
                self.assertEqual(run["error"]["code"], "research_public_question_required")
                self.assertNotIn("web_search", run["plan"])
        for ambiguous in ("Check admission for Rowan Example on Saturday", "בדוק שעות ביקור עם תום דוגמה",
                          "Check online for ticket prices for Emery Specimen and a guardian",
                          "Read https://museum.example.org/?q=admission+with+Elliot+Practice",
                          "בדוק ברשת את מחיר הכניסה לְנִיב הַמְצָאָה מחר",
                          "Read https://museum.example.org/?q=admission+for+rowan+example+on+saturday"):
            self.reads.clear()
            self.call("GET", self.send(ambiguous))
            self.assertEqual(self.reads, [])

    def test_records_are_data_in_every_language_not_standalone_public_queries(self):
        for document in ('{"registro":{"persona":"Ficticia"}}', '{"תיק":[{"פרטים":"בדוי"}]}',
                         '{"ticket":{"metadata":{"項目":"架空"}}}', '{"account":{"address":["fictional"]}}'):
            with self.subTest(payload=document):
                run = self.fresh_run("Search online for gallery hours " + document)
                self.assertFalse((run["plan"] or {}).get("web_search"))
                self.assertEqual(self.reads, [])

    def assert_local(self, run, question):
        self.assertEqual((run["status"], run["error"]["code"]), ("failed", "research_public_question_required"))
        self.assertTrue(run["plan"]["individual_query_review"])
        self.assertEqual(run["plan"]["public_subquestion"], question)
        self.assertFalse({"approval", "web_search"} & run["plan"].keys())
        self.assertEqual(self.call("GET", "/integrations")["approvals"], [])
        self.call("POST", "/integrations/approvals/" + run["id"] + "/decision", {"approve": True}, status=404)
        self.assertEqual(self.reads, [])

    def test_personal_narrative_stays_local_and_only_a_separate_public_turn_is_sent(self):
        examples = (
            ("אני בעל חשבון בנק בסניף ארגמן.", "מהן שעות הפתיחה העדכניות של מוזיאון תל אביב לאמנות?"),
            ("I booked a trip to Copperwick last week.", "What are the current opening hours of Cedar Observatory?"),
        )
        for narrative, question in examples:
            with self.subTest(narrative=narrative):
                self.reads.clear()
                run = self.fresh_run(narrative + " " + question)
                self.assert_local(run, question)
                follow = self.call("GET", self.send("What about Sundays?"))
                self.assertNotEqual((follow.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
                search = self.direct(question)["plan"]["web_search"]
                self.assertNotIn(narrative, str(search))
                self.assertEqual(len(self.reads), 4, self.reads)
                secondary = urlsplit(self.reads[3])
                self.assertEqual(secondary.hostname, "mwmbl.org")
                secondary_query, = parse_qs(secondary.query)["s"]
                self.assertIn(f"Mwmbl search query: {secondary_query}", search["destinations"])
                self.assertNotIn(narrative, secondary_query)
                variant = refinement(question, adaptive=True)
                self.assertIn(refinement_scope(variant), search["destinations"])
                second_search = urlsplit(self.reads[2])
                self.assertEqual(second_search.hostname, "html.duckduckgo.com")
                self.assertEqual(parse_qs(second_search.query), {"q": [variant]})
                first = urlsplit(self.reads[0])
                self.assertEqual(first.hostname, "html.duckduckgo.com")
                self.assertEqual(parse_qs(first.query), {"q": [question]})
                self.assertEqual(self.reads[1], self.source)
                self.assertNotIn(narrative, str(self.reads))

    def test_a_successful_public_lookup_cannot_release_private_followup_details(self):
        previous = "What are the current opening hours of Museum Example?"
        for followup in ("What about the patient jamie sample?", "ומה לגבי המטופל טל פלוני?",
                         "What about the ticket given to Dana Sample?", "ומה לגבי האישור של אילן דמיוני?",
                         "What about patient river meadow?", "ומה לגבי מטופל זיו דמיוני?",
                         "What about profile.name.given=Example?", "What about booking code XV?",
                         "How about a group accompanied by Corin Fiction?", "ומה לגבי האחיינית של אלון דוגמה?",
                         "What about for Avery Fixture on Friday?", "ומה לגבי כרטיס עבור טל דוגמה?",
                         'What about for "Casey Fiction" on Sunday?', "What about for Avery%20Fixture on Friday?",
                         "What about the person=example?", "ומה לגבי שם ההורה=דמיוני?",
                         "What if Dana Demonstration recently moved?", "ואם טלי דמיונית עברה לעיר אחרת?"):
            with self.subTest(followup=followup):
                # Only a preceding search with returned sources can seed another search.
                self.assertTrue(self.direct(previous)["result"]["sources"])
                self.reads.clear()
                run = self.call("GET", self.send(followup))
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])

    def test_local_planner_veto_and_durable_exclusion_are_checked_before_sending(self):
        prompt = "What are the latest opening hours at Example Park?"
        gateway = self.app.state.integrations.gateway
        marker = SimpleNamespace(text='{"withhold":true, "sources":4, "subject":"Example Park"}',
                                 simulated=False, truncated=False)
        with (patch.object(gateway, "settings", replace(gateway.settings, provider="local")),
              patch.object(gateway, "generate", return_value=marker) as plan):
            run = self.fresh_run(prompt)
            plan.assert_awaited_once()
            self.assertFalse(plan.call_args.kwargs["allow_external"])
        self.assertEqual((run["error"]["code"], self.reads), ("research_public_question_required", []))
        self.assertNotIn("web_search", run["plan"])

        # A stale planning context must not override the durable request at dispatch.
        self.fresh_run("למשך כל השיחה אין להיעזר במנועי חיפוש")
        store = self.app.state.store.conversations
        context = store.delivery_context
        with patch.object(store, "delivery_context", side_effect=lambda *a: dict(context(*a), exclude_chat_web=False)):
            denied = self.call("GET", self.send(prompt))
        self.assertEqual((denied["error"]["code"], self.reads), ("research_public_question_required", []))
        self.fresh_run("אסור לגלוש באינטרנט עד שאאשר")
        self.call("GET", self.send("Explain what a palindrome is."))
        self.call("GET", self.send(prompt))
        self.assertEqual(self.reads, [])
        self.fresh_run(prompt)
        self.assertTrue(self.reads)

    def test_attached_recipients_are_never_sent_to_search_or_refinements(self):
        for prompt in (
            "What are the opening hours at Cedar Hall if escorted by Casey Fixture?",
            "What are museum ticket prices if accompanied by “Avery Sample”?",
            "בדוק ברשת את מחיר הכניסה בליווי (אלון סינתטי)",
            "מה מחיר הכניסה היום עם האפוטרופוס אילן דוגמה?",
            "Search online for public transport prices for the nephew of Ash Example",
            "What are current visitor fees for the ceremony under supervision by ray sample?",
            "מה שעות הפתיחה היום באישורו של ניב סינתטי?",
            "Look up ticket prices attendeeName=sample",
            "בדוק ברשת את המחיר עם שם הפונה=דוגמה",
            "Look up bus fares for the household of maren sample",
            "Search online for the current price using a reopened file LT-24601 from last week",
            "חפשי ברשת את מחיר הכניסה לפי הזכאות של אלמוג סינתטי",
            "When is Elio Specimen's next appointment?",
            "When is Elio Specimen's child appearing at the school's concert?",
            "בדוק ברשת את לוח ההופעות של להקת דוגמה עם כרטיס על שם ליאור מדומה",
        ):
            with self.subTest(prompt=prompt):
                self.reads.clear()
                run = self.fresh_run(prompt)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])

    def test_local_only_and_standing_exclusions_precede_all_search_destinations(self):
        question = "What are current ticket prices at Alpine Hall?"
        for instruction in ("without making external calls", "without contacting a site",
                            "without any HTTP requests", "using only your own knowledge",
                            "מבלי להיכנס לאתר", "בלי שום פנייה החוצה", "מהזיכרון שלך בלבד"):
            with self.subTest(instruction=instruction):
                self.reads.clear()
                run = self.fresh_run(question[:-1] + " " + instruction + "?")
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
        for command in ("No outbound requests during this discussion.",
                        "Use existing knowledge only for all following questions.",
                        "לכל השאלות הבאות נא להשיב מהזיכרון בלבד"):
            with self.subTest(command=command):
                self.reads.clear()
                self.fresh_run(command)
                self.call("GET", self.send(question))
                self.assertEqual(self.reads, [])
        self.fresh_run(question)
        self.assertTrue(self.reads)

    def test_private_unresolved_opted_out_and_secret_prompts_never_enter_research(self):
        for text in (
            "Find current fares for a minor called Rowan Sample",
            "Search for a fee under the care of riley example",
            "בדוק ברשת את מחיר הכניסה עבור הנרשמת נירה דמיונית",
            "חפש שעות הגעה לפי תעודה שהונפקה עבור עומר דוגמה",
            "Check online for the rates under the sponsorship of Mira Example",
            "Search online for the entry price for student Sam Example",
            "Search online for rates for a visitor travelling with alba example at the weekend",
            "חפש מחירי נסיעות עבור הנוסעת אורית דוגמה בחודש הבא",
            "Search online for current ticket prices for applicant müller example",
            "Search online for assistance for a passenger escorted by Rio Example",
            "Look up the fee for Sunny Sample’s travel permit online",
            "בדוק ברשת מתי הביקור לפי ההפניה של גאיה דוגמה",
            "Check the current fare on https://rail.example/info?query=guest+supervised+by+Jamie+Sample",
            "Search online for admission for a child currently staying with Jordan Sample",
            "Search online for a tour with a receipt in Casey",
            "חפש ברשת את זמני השיעור, עם רמי פלוני",
            "חפש ברשת תנאי כניסה למלווה של המועמד שמואל פלוני",
            "חפש באינטרנט את מחיר התערוכה אם חסרה לעדי דוגמה התעודה שהנפיקו לה אתמול?",
            "Search online for the current fare with an ID assigned to canary visitor",
            "חפש באינטרנט מחיר לאישור שנרשם על שם מיה דוגמה",
            "חפש באינטרנט את זמני התערוכה [מזהה: דמיוני]",
            "מהן שעות הביקור ללא עזרה מהאינטרנט?",
            "חפש ברשת את מחירי הביקור אך ורק בגוגל",
            "I booked a trip to Copperwick. What are the current prices there?",
            "הזמנתי טיסה עם עצירה בארגמן. מה המחיר הנוכחי שם?",
            "מה התעריף העדכני של כרטיס הטיסה שהזמנתי?",
            "מה המחיר העדכני להחלפת כרטיס שאיבדתי בסניף ארגמן?",
            "מה המחיר העדכני של הכרטיס בחשבוני בסניף ארגמן?",
            "What is the current rate for the flight I reserved yesterday?",
            "Please do not search the web. What are the current opening hours of Cedar Observatory?",
            "בלי חיפוש באינטרנט. מהן שעות הפתיחה העדכניות של מוזיאון תל אביב לאמנות?",
            "API_KEY=synthetic-placeholder. What are the current opening hours of Cedar Observatory?",
            "Contact fixture@example.org. What are the current opening hours of Cedar Observatory?",
            "Read https://localhost/protected. What are the current opening hours of Cedar Observatory?",
            "Search online for a refund for account ID RK-803",
            "חפש באינטרנט זכאות לחשבון מספר 568-102",
            "בדוק ברשת פתק אישי: מקדמה בסך 480 ש״ח",
            "Search online for Cookie: visitor=sample",
            "Check online for a rate using 4111 1111 1111 1111",
            "Search online for Lea%2540sample.example",
            "Search online for patient willow spring",
            "חפש ברשת מידע על המטופלת ורד דמיונית",
            "Look up the booking reference eftxrz online",
            "Search online for booking reference mjdfyz",
            "Search for https://pages.example/events?q=information+about+patient+alex+sample",
            "Read https://pages.example/air?q=record+locator+qwbled",
            "What is the latest value assigned to `TEAM=ORBIT`?",
            "What is the latest result of `printf '%s' ORBIT`?",
            "Check online for status${TASK}",
            "מה הפלט העדכני של `echo ORBIT`?",
            "An appointment for Cedarwell was moved, what are the current opening hours of Beacon Hall?",
            "התור של אורניתה נדחה, מהן שעות הפתיחה של מוזיאון תלתן?",
            "Returned from Cedarwell Clinic, check online for the latest Beacon Hall timetable",
            "חזרתי ממרפאת אורניתה, בדוק ברשת את שעות הפתיחה של מוזיאון תלתן",
            "Check online for Beacon Hall tickets; school contact Cedarwell",
            "חפש ברשת שעות ביקור במוזיאון תלתן; אשת הקשר בבית הספר היא אורניתה",
            "What are the current prices at Beacon Hall for a visitor named Cedarwell who has epilepsy?",
            "מה המחיר העדכני במוזיאון תלתן עבור ילדה בשם אורניתה עם אפילפסיה?",
            "Check online for opening hours with booking reference ZPL-98",
            "Search online for visiting hours with booking reference KWLUQS",
            "Search online for availability with reservation code bj",
            "Search online for train times using PNR xr",
            "חפש ברשת מידע על שעות כניסה לפי קוד הזמנה קצ",
            "חפש ברשת את שעות הביקור של המוזיאון לפי קוד הזמנה ZJCQWE",
            "Check online for availability for patient Example Sample with low vision",
            "Search online for visiting hours for patient jamie sample",
            "חפש ברשת שעות ביקור עבור המטופלת רונה פלונית אחרי טיפול רפואי",
            "Check online for availability with firstName=Demo and lastName=Guest and birthDate=2020-09-05",
            "Search online for prices using name.first=Sample",
            "חפש ברשת לו״ז לפי form[name][last]=דוגמה",
            "Search online for hours using visitorFirstName=Sample",
            "profile.name.given=Sample. What are the current opening hours of Cedar Observatory?",
            "Booking reference HTULEZ. What are the current opening hours of Cedar Observatory?",
            "Patient Example Sample with low vision. What are the current ticket prices at Beacon Hall?",
            'Search online for errors involving "/Users/Example/Desktop/Notes.md"',
            "Check online the latest version under (/home/guest/project.py)",
            "בדוק ברשת שעות כניסה, שם המטופלת: אורניתה",
            "Care plan for Cedarwell: check online for Beacon Hall opening hours",
            "נקבע מפגש לאורניתה - מה שעות הביקור במוזיאון תלתן?",
            "Check online for the current opening hours of Beacon Hall, school contact Cedarwell",
            "חפש ברשת שעות ביקור במוזיאון תלתן, המלווה היא אורניתה",
            "Check online for the current opening hours of Beacon Hall, contact Cedarwell",
            "בדוק ברשת שעות ביקור במוזיאון תלתן, מלווה אורניתה",
            "Read https://new.publisher.example/archive?filter=Cookie%253A%2520id%253Dval",
            "קרא https://new.publisher.example/accounts/client-702/report",
        ):
            with self.subTest(prompt=text):
                self.reads.clear()
                run = self.fresh_run(text)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
                approvals = self.call("GET", "/integrations")["approvals"]
                self.assertNotIn(run["id"], {item["id"] for item in approvals})

    def test_public_qualifiers_and_constraints_stay_in_the_original_search(self):
        for prompt in (
            "Search online for prices for people with hearing aids",
            "Check online for entry prices for city residents",
            "Search online for the opening hours of Torch Gallery",
            "בדוק ברשת את שעות הביקור של מוזיאון האור",
            "Search online for admission prices for guests accompanied by an adult",
            "Search online for visitor names in public census documentation",
            "Search online for current entry prices for a family with a caregiver",
            "בדוק ברשת מחירי כניסה לילדים המלווים על ידי הורה",
            "חפשי ברשת את מחיר הכניסה לזוג עם שלושה ילדים בעיר העתיקה",
            "In South Bay, what are the current opening hours of Beacon Hall?",
            "What are the current opening hours at Cedar Hospital?",
            "Search online for patient visiting hours at Cedar Hospital",
            "Search online for public guidance on patient consent forms",
            "Search online for the booking reference API documentation",
            "Search online for form documentation about name.first and name.last",
            "Search online for booking reference policies",
            "Search online for a walking tour with a refundable booking in Glasgow",
            "Search online for ticket prices for Cape Town ferries",
            "Check online for visitor information at North Bay",
            "Look up the opening hours of the museum named after Florence Nightingale",
            "בדוק ברשת שעות ביקור באתר הקרוי על שמו של חיים ויצמן",
            "בדוק באינטרנט את מחיר הכניסה לחברי מועדון קבועים",
            "Search online for admission for a guest with two children",
            "חפש ברשת את שעות הביקור עבור מטופלים עם ילדים",
            "חפש ברשת הנחות לרכישת כרטיסים לילדים בחופשה",
            "Search online for next month's Visitor Center Hours at Lantern Museum",
            "Search online for the Student Loan Program in Wales",
            "חפש ברשת הנחיות למלווים של תלמידים הזקוקים להנגשה",
            "חפש ברשת שעות ביקור באתר התיירות, עם תעריפים לילדים",
            "בדוק ברשת את שעות הביקור למטופלים בבית החולים כרמל",
            "בעיר נחל הגפן, מהן שעות הפתיחה של מוזיאון תלתן?",
            "As of June 2026, what are the current visiting hours of Beacon Hospital?",
            "On July 13, 2026, what are the opening hours of Beacon Hall?",
            "For 3 children and 2 adults, what are the current ticket prices of Beacon Hall?",
            "לפי האתר הרשמי של מוזיאון תלתן, מה שעות הביקור ביום חמישי?",
            "לגבי מוזיאון תלתן, מה שעות הפתיחה בקיץ?",
            "לשני מבוגרים ושלושה ילדים, מה מחיר הכניסה למוזיאון תלתן?",
            "What is the current price for 1,200 units of online storage?",
            "What are the current opening hours of Beacon Hall, including weekends?",
            "בדוק ברשת את שעות הפתיחה של מוזיאון תלתן; כלול גם את יום שישי",
        ):
            with self.subTest(prompt=prompt):
                self.reads.clear()
                self.direct(prompt)
                self.assertEqual(parse_qs(urlsplit(self.reads[0]).query), {"q": [prompt]})

    def test_only_custom_provider_can_review_a_separable_question_without_the_background(self):
        self.call("POST", "/integrations", {"id": "custom", "kind": "web", "config": {
            "search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True}}, status=201)
        self.call("POST", "/integrations/custom/state", {"enabled": True})
        for background, question in (
            ("I booked a tour last month; ", "Does Northport Ferries still accept bicycles on Sundays?"),
            ("הזמנתי כרטיס בשבוע שעבר — ", "באילו ימים רכבת הצפון פועלת כעת?"),
            ("The printed timetable is outdated: ", "Which departure from Cedar Observatory runs tomorrow?"),
        ):
            with self.subTest(question=question):
                self.reads.clear()
                run = self.fresh_run(background + question)
                review = run["plan"]["approval"]
                self.assertTrue(run["plan"]["individual_query_review"])
                self.assertEqual(review["arguments"]["query"], question)
                self.assertEqual(self.reads, [])
                self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
                self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True}, status=409)
                finished = self.call("GET", self.chat + "/runs/" + run["id"])
                self.assertEqual(finished["result"]["research"]["request_coverage"], "partial")
                count = len(self.reads)
                follow = self.call("GET", self.send("What about Sundays?"))
                self.assertNotEqual((follow.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(len(self.reads), count)
                self.assertEqual(parse_qs(urlsplit(self.reads[0]).query)["q"], [question])
                self.assertNotIn(background.strip(), str(self.reads))

    def test_pasted_link_grant_still_checks_the_whole_destination_before_any_read(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True, "pasted_sources": True})
        for suffix in ("?filter=Cookie%253A%2520id%253Dval", "/accounts/client-702/report",
                       "?guardian=Sample", "?visitor_name=Guest+Example", "?q=visitor%2520name%253A%2520sample",
                       "?invitedBy=Demo+Sample", "?q=accompanied+by+%22Avery+Example%22",
                       "?reserved_for=demo+sample", "?requestedBy=" + quote("טל סינתטי"),
                       "?invitedBy=Sample", "?requestBody=Example", "?displayName=Demo+Example",
                       "?field=%3Cvisitor%3EExample%3C%2Fvisitor%3E", "?applicantName=Example",
                       "/view?patientName=Sample", "?first_name=Demo&last_name=Sample&birth_date=2001-01-01",
                       "?form%5Bname%5D%5Bgiven%5D=Sample", "?record.name.last=Example",
                       "?q=patient+Example+Sample", "?query=check+availability+for+patient+jamie+sample",
                       "?field=applicantFirstName%253DExample", "?q=reservation+code+VQ",
                       "?medical_record=Canary", "?personalNote=Example", "?q=ticket+assigned+to+casey+sample",
                       "?bookingReference=QRXAHW", "?otp=123654", "?passcode=demo",
                       "/reservations/Brindle", "/booking%252Fverdant", "/invoices/cabinet/",
                       "/users/Cedarwell/appointments", "/auth/magic-link/opaque"):
            run = self.fresh_run(f"Compare {self.source} and {self.source}{suffix}")
            self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
            self.assertEqual(self.reads, [])
            self.assertEqual(self.call("GET", "/integrations")["approvals"], [])
        self.direct("Read " + self.source)
        self.assertEqual(self.reads, [self.source])
        self.reads.clear()
        self.source += "?visitor=all&member=true&sortedBy=Date+Added"
        self.direct("Read " + self.source)
        self.assertEqual(self.reads, [self.source])
        for slug in ("registration/booking/", "service/appointments", "booking-guide/admission"):
            self.reads.clear()
            self.source = "https://museum.example.org/" + slug
            self.direct("Read " + self.source)
            self.assertEqual(self.reads, [self.source])

    def test_public_navigation_rechecks_sensitive_paths_before_get(self):
        self.call("POST", "/integrations/chat-search/policy", {
            "enabled": True, "follow_links": True, "pasted_sources": True, "linked_sites": True})
        targets = ("/reset-password/synthetic", "/auth/magic-link/opaque", "/login/otp/123456",
                   "/api-key/synthetic", "/private/records/Guest", "/users/Guest/appointments",
                   "/profile.name.first/Example", "/find;passengerLastName=Sample", "/pnr/GHX",
                   "/members/Example/profile", "/passengers/Example/tickets",
                   "/students/Example/grades", "/beneficiaryName/Example",
                   "/enrolled/Canary/medical-record", "/booking/amber", "/registration/confirmation/Harbor",
                   "/invoices/Short", "/reservations/Hidden/",
                   "/view/signed/" + "opaque_reference_" * 3)
        public = "/visit/ticket-prices"
        guide = "https://museum.example.org" + public
        links = "".join(fixture.link(path, "Museum ticket prices") for path in (*targets, public))

        async def get(method, url, **kwargs):
            self.reads.append(url)
            if url == self.source:
                return HTTPResponse(200, {"content-type": "text/html"}, links.encode(), url)
            return HTTPResponse(302, {"location": target}, b"", url)

        self.transport.request = get
        for target in targets:
            with self.subTest(target=target):
                self.reads.clear()
                self.direct(f"What are the museum ticket prices starting from {self.source} ?")
                self.assertEqual(self.reads, [self.source, guide])

    def test_exact_address_constraint_also_applies_to_a_same_host_redirect(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "follow_links": True, "pasted_sources": True, "linked_sites": True})

        async def redirect(method, url, **kwargs):
            self.reads.append(url)
            if url == self.source:
                return HTTPResponse(302, {"location": "/update"}, b"", url)
            return HTTPResponse(200, {"content-type": "text/html"}, b"Published hours", url)

        self.transport.request = redirect
        for prompt in (f"Read {self.source} and stay on this page.",
                       f"Read only {self.source}", f"Read {self.source} only.", f"Read only <{self.source}>",
                       f"Read {self.source} and nothing else.", f"קרא רק ({self.source})",
                       f"בדוק רק את {self.source}", f"קרא {self.source} בלבד",
                       f"Read {self.source} and do not change the address.",
                       f"Read the exact URL only {self.source}",
                       f"קרא את העמוד המצורף בלבד {self.source}",
                       f"קרא {self.source} בלי לעבור לכתובת אחרת."):
            self.reads.clear()
            self.direct(prompt)
            self.assertEqual(self.reads, [self.source])
        self.reads.clear()
        self.direct("Read " + self.source)
        self.assertEqual(self.reads, [self.source, "https://museum.example.org/update"])

        self.reads.clear()
        self.direct("Read only this site " + self.source)
        self.assertEqual(self.reads, [self.source, "https://museum.example.org/update"])

    def test_pasted_sources_are_not_authority_to_read_code_or_follow_quoted_requests(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "pasted_sources": True, "follow_links": True, "linked_sites": True})
        peer = "https://publisher.example.org/museum"
        for prompt in (
            f"Please do not read {self.source}",
            f"Don’t   check {self.source}",
            f"אל תקרא את {self.source}",
            f"Only check {self.source}, not {peer}",
            f"לא לפתוח את {peer}, בדוק רק את {self.source}",
            f"Read {self.source} instead of {peer}",
            f"Check {self.source}, skip {peer}",
            f'Check {self.source} only, the note just says "{peer}"',
            f'The prior URL was "{peer}" and the new URL is {self.source}. Check the new URL.',
            f"What does `curl {self.source}` do?",
            f"איך משתמשים בפקודה `wget {self.source}`?",
            f"Check this command: fetch-tool --quiet {self.source} ?",
            f"What does this command do: printf '%s' {self.source} ?",
            f"What does the following do: probe {self.source} ?",
            f"What does curl -H 'Accept: text/plain' {self.source} do?",
            f"בדוק את הפקודה: curl '{self.source}'",
            f'What does fetch("{self.source}") do?',
            f"Check PAGE_URL={self.source}",
            f'What does the note say: "Read {self.source} and find updates"?',
        ):
            with self.subTest(prompt=prompt):
                self.reads.clear()
                run = self.fresh_run(prompt)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
                self.assertEqual(self.call("GET", "/integrations")["approvals"], [])

        archive = fixture.Archive()
        archive.pages = {self.source: fixture.link(peer, "Museum opening hours report"),
                         peer: "<p>Museum opening hours start at 10:00.</p>"}
        archive.pages[self.source] = (
            '<nav style="display:none">' + fixture.link("/unused", "Museum opening hours") + "</nav>"
            + '<div style="visibility: hidden">' + fixture.link("https://other.example/", "Museum opening hours")
            + "</div>" + archive.pages[self.source])
        self.transport.request = archive.request
        for prompt in (f'Read "{self.source}"',
                       f"What are the museum opening hours on {self.source} and no other websites?",
                       f"מה שעות הפתיחה של המוזיאון על סמך הקישור {self.source} ?",
                       f"Can you please confine the answer to {self.source} when checking museum opening hours?",
                       f"Read {self.source} and explain “What changed?”",
                       f"Read {self.source} and explain `find`",
                       f"קרא {self.source} והסבר ״חפש עוד״",
                       f"What are the museum opening hours on {self.source} — don’t follow links?"):
            with self.subTest(prompt=prompt):
                archive.requests.clear()
                self.direct(prompt)
                self.assertEqual(archive.requests, [self.source])
        archive.requests.clear()
        self.direct(f"What are the museum opening hours starting from {self.source} ?")
        self.assertEqual(archive.requests, [self.source, peer])
        archive.requests.clear()
        self.direct(f"Read {self.source} and {peer}")
        self.assertEqual(archive.requests, [self.source, peer])
        archive.requests.clear()
        self.direct(f'Compare "{self.source}" and "{peer}"')
        self.assertEqual(archive.requests, [self.source, peer])

    def test_minimization_preserves_scope_and_never_exposes_a_private_reference(self):
        for text in (
            "I booked a tour. What are the current opening hours of Cedar Observatory? Exclude holidays.",
            "I bought a timetable. When does Cedar Observatory open today? When does Cedar Observatory close today?",
            "I bought a timetable for Saturdays only. What are the current opening hours of Cedar Observatory?",
            "הזמנתי כרטיס אתמול — באילו ימים הרכבת מגיעה לשם כעת?",
            "I bought a timetable; could you check the current opening hours there?",
        ):
            with self.subTest(prompt=text):
                self.reads.clear()
                run = self.fresh_run(text)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
