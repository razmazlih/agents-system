from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
from urllib.parse import quote, urlsplit

from backend.chat_research import select_research_query
from integrations.net import NetworkDenied, public_resource_host
from orchestration.capacity import JobCapacity

from orchestration.web_intent import (
    conversation_web_exclusion, network_excluded, redirects_allowed,
    answer_request, explicit_web_lookup, followup_query, individual_query_review, needs_topic_context, needs_web_research,
    public_site_inquiry,
    public_question_private, public_search_text, public_source_urls,
)


class ChatWebIntentTests(unittest.TestCase):
    def test_separate_offline_scope_from_single_turn_and_destination_constraints(self):
        self.assertTrue(public_site_inquiry("בדוק באינטרנט את שעות הקבלה בעמוד הרשמי של רשות הטבע"))
        for command in ("ותקן את השגיאה", "והוסיפי קישור", "והזמן כרטיס"):
            self.assertFalse(public_site_inquiry("בדוק ברשת מחיר באתר של החברה " + command))
        for prompt in ("Throughout this conversation avoid using the internet",
                       "למשך השיחה אל תיעזרי במקורות חיצוניים", "בהמשך הצ׳אט אין לגלוש לאתרים",
                       "Keep the whole chat offline.", "Keep this entire conversation offline.",
                       "From this point onward do not use the web.",
                       "Across this chat please don't search online.",
                       "From here onwards do not browse.", "אל תצא לרשת בשיחה הנוכחית",
                       "בשיחה הזאת לא להשתמש בחיפוש באינטרנט",
                       "עד סוף השיחה לא לבדוק שום דבר ברשת", "מהיום ועד סוף השיחה לא לחפש מידע באינטרנט",
                       "לאורך השיחה אין להשתמש ברשת", "Work offline until we authorize access.",
                       "כל עוד אנחנו מתכתבים לא להשתמש באינטרנט", "עד לסיום השיח אסור לגלוש ברשת",
                       "בכל ההודעות הבאות תישאר במצב אופליין"):
            self.assertTrue(conversation_web_exclusion(prompt))
        for prompt in ("Without any online research, what are current events?",
                       "אַל תְּחַפֵּשׂ בָּרֶשֶׁת", "מה אפשר להסיק בלי לבצע חיפוש באינטרנט?", "בלי להיכנס לרשת, מה התוצאה?"):
            self.assertTrue(network_excluded(prompt))
            self.assertFalse(conversation_web_exclusion(prompt))
        self.assertFalse(conversation_web_exclusion("Translate: Please keep the whole conversation offline."))
        self.assertFalse(conversation_web_exclusion("For this one question, respond offline."))
        self.assertFalse(network_excluded("Please use the first site and no other websites"))
        self.assertFalse(redirects_allowed("Read the index but reject all redirects"))
        self.assertTrue(redirects_allowed("Which browsers support redirects?"))
        self.assertFalse(redirects_allowed("Check the site but refuse redirects."))
        self.assertFalse(needs_web_research("בדוק ברשת מחירי מנויים בבינג בלבד"))
        self.assertFalse(needs_web_research("Look up local rules solely through CityArchive"))

    def test_supplementary_fields_are_checked_before_aggregation_in_all_languages(self):
        for field in ("for resident Rowan Example", "as a delegate for Sidney Sample",
                      "via a declaration addressed to Arden Example", "בצירוף מכתב עבור לילך הבדיקה",
                      "כנציגה של טל דמיוני", "להורה האחראי על אור בדיקה",
                      "if Arden Fixture has a special permit", "when Jordan Specimen needs assistance",
                      "for her brother", "with a declaration signed by Mira Imaginary",
                      "כשיואב המצאה זקוק להסעה", "לנועה דוגמה בת תשע", "על סמך מסמך של דניאל בדיקה",
                      "custom[datos][uno]=dato", "company.people.member=var",
                      "with número de cliente TDAQZ", "לפי מס׳ לקוח דגימה",
                      "for a guest named Fictitious Person", "(מסמך סודי מהמרפאה מאת פלוני)",
                      "/mnt/share/contacts/list.csv", "<info>סינתטי</info>"):
            with self.subTest(field=field):
                self.assertTrue(public_question_private("Search online for exhibition hours " + field))
                self.assertIsNone(followup_query("What are the current exhibition hours?", "What about " + field))
        for resource in ("/pass?memberPassport=EXAMPLE", "/list?homeAddress=fictitious",
                         "/view/x.info%253Dfiction", "/filter?meta%5Bperson%5D%5Bn%5D=value"):
            with self.subTest(resource=resource), self.assertRaises(NetworkDenied):
                public_resource_host("https://events.example" + resource)
        self.assertTrue(public_resource_host("https://events.example/view?page=3&lang=fr"))
        self.assertTrue(public_resource_host("https://events.example/articles/medical-record-standards"))
        self.assertTrue(needs_web_research("Search online for public transport terms for visitors"))

    def test_private_supporting_material_is_not_a_grant_for_search(self):
        for prompt in ("Search online for train fares using the attached reservation zgx",
                       "What are the opening hours today based on this letter from Elm?",
                       "חפש ברשת מחירי מנוי על פי פרטי הזמנה דמיונית",
                       "Check online for guest hours on behalf of a visitor after treatment",
                       "חפש את שעות הקבלה ברשת למשפחה שמייצגת את פלוני"):
            with self.subTest(prompt=prompt):
                self.assertFalse(needs_web_research(prompt))
        self.assertTrue(needs_web_research("Search online for statistics using the published report on rainfall"))

    def test_time_words_in_supplied_givens_are_not_a_request_for_current_events(self):
        for prompt in (
            "Today a shuttle carried 18 people in the morning and 23 later. How many passengers altogether?",
            "היום פועלים 3 תנורים. לכל תנור יש 2 מדפים. כמה מדפים אפשר למלא?",
            "There are 7 items in stock, reserved in lots of 3. How many whole lots are available?",
            "The note says 'We still intend to deliver in May.' What did the author commit to?",
            "The record says 'It requires committee consent. The vote was postponed.' What is still undecided?",
            "A grant requires two approvals. One was given. What is still missing?",
            "The gate opens only after two approvals. One was given. What is still missing?",
            "The renovation still requires a vote. What has been authorized?",
            "השיבוץ עדיין תלוי באישור. מה סוכם?",
            "המועד אושר. המקום מחייב חתימה נוספת. מה עדיין חסר?",
        ):
            self.assertFalse(needs_web_research(prompt), prompt)
        for prompt in (
            "Are the 16 GB and 32 GB models still in stock?",
            "A library had two branches. One moved. Is the second still open?",
            "The project released a client. Months have passed. Is it still maintained?",
            "The gate was replaced. The owner has changed. What days is the site still open?",
            "The team still has a budget. Who is the current president of France?",
            "הסדנה עברה ליום אחר. האולם השתנה. מה המחיר העדכני?",
            "A group has 5 adults and 3 children. What are the current ticket prices?",
            "מחר יש שתי קבוצות של 20 ו-30 איש. מהן שעות הפתיחה של המוזיאון?",
            "Check online for today's fare for 2 adults and 3 children.",
        ):
            self.assertTrue(needs_web_research(prompt), prompt)

    def test_declarative_correction_is_supplied_context_even_with_a_freshness_cue(self):
        for prompt in (
            "תיקון: שם הקובץ הוא גפן. מהו השם העדכני? ענה בשם בלבד.",
            "תיקון! הנסיעה האחרונה נמשכה 17 דקות. מה הסכום החדש?",
            "Correction — the previous total is now 18. What is the current total?",
            "Correction: The locker is Alder. Which locker is currently assigned?",
            "Correction to the previous estimate, capacity is 41. Which figure is current?",
            "תיקון למדידה הקודמת, הגובה כעת שלושה מטרים. מה הגובה העדכני?",
        ):
            self.assertFalse(needs_web_research(prompt), prompt)
        self.assertFalse(needs_web_research("Correction to my last question: What is the latest Python version?"))
        self.assertTrue(needs_web_research("Correction to the last question: What is the latest Python version?"))
        self.assertTrue(needs_web_research("Correction: What's the latest Python release?"))
        self.assertTrue(needs_web_research("תיקון: מה הגרסה האחרונה של פייתון?"))

    def test_literal_correction_requires_a_unique_previous_term(self):
        prompt = "ומה לגבי שבת במקום ראשון?"
        self.assertEqual(followup_query("מהן שעות הפתיחה ביום ראשון?", prompt), "מהן שעות הפתיחה ביום שבת?")
        self.assertIsNone(followup_query("מהן שעות הפתיחה ביום שני?", prompt))
        self.assertIsNone(followup_query("האם יום ראשון נקרא ראשון?", prompt))
        self.assertIsNone(followup_query("מהן שעות הפתיחה ביום ראשון?", "ומה לגבי שם במקום ראשון?"))
        previous = "מהן שעות הפתיחה ביום ראשון?"
        self.assertIsNone(followup_query(previous, "ומה לגבי התעודה של גיל דוגמה במוזיאון תלתן?"))
        for public in ("ומה לגבי שעות הפתיחה של מוזיאון תלתן?", "ומה עם ההנחות של המוזיאון בחיפה?"):
            self.assertEqual(followup_query(previous, public), f"{previous} {public}")

    def test_long_question_and_dated_constraints_keep_a_public_route(self):
        query = ("Which Atlas night trains can a passenger book as of 2031-06-10 in Northport? "
                 "Include only seats sold individually with a refundable ticket. "
                 "Compare the date of the published operating timetable with the disruption notice, "
                 "specify whether the quoted fare includes the reservation, identify the class of travel, "
                 "and distinguish a scheduled train from a departure that can be booked for July.")
        self.assertGreater(len(query), 360)
        self.assertTrue(needs_web_research(query))
        compact = public_search_text(query)
        self.assertLessEqual(len(compact), 360)
        for term in ("Atlas", "2031-06-10", "July"):
            self.assertIn(term, compact.split())
        self.assertEqual(public_search_text("Is the Northern Line running today?"), "Is the Northern Line running today?")
        self.assertTrue(needs_web_research("נכון ל־2031-06-10, מה תעריף הנסיעה במעבורת לנמל ובאיזה תאריך נכנס לתוקף?"))
        self.assertTrue(needs_web_research("נכון למועד 2031-06-10T12:00:00Z, ברר מה תנאי הסף לגמלת סיעוד."))
        self.assertFalse(needs_web_research("As of April 2031, write a short story about the next train."))
        self.assertFalse(needs_web_research("As of 2031-04-06, calculate 7 times 20."))
        self.assertTrue(needs_web_research("Calculate the bill using the current tariff for the Northport ferry."))
        self.assertTrue(needs_web_research("What is the published tariff for vehicles on the Northport ferry?"))
        self.assertTrue(needs_web_research("Reconcile the published tide tables with the harbour authority's correction."))
        for suffix in (" Do not browse.", " Do not access the network.", " ללא שימוש ברשת.", " The account password is hidden.", " See our internal memo.",
                       "\nPasted code", " " + "a" * 80):
            with self.subTest(suffix=suffix):
                self.assertFalse(needs_web_research(query + suffix))

    def test_public_questions_and_requests_in_both_languages(self):
        for question in (
            "מהן התוצאות העדכניות של מפקד הציפורים?", "מה הגרסה האחרונה של פייתון?",
            "מה מזג האוויר בחיפה?", "מי ראש הממשלה בישראל?", "חפש באינטרנט מידע על נשרים",
            "כמה עולה אייפון בישראל?", "שער הדולר היום", "Please check online for bird census figures",
            "What's the latest Python release?", "Who is the current president of Brazil?",
            "תמצא לי מקורות על תנועת היבשות", "חקור איך נקבע השם של שפת פייתון", "תחפש לי על נדידת ציפורים",
            "Find sources on continental drift", "Research why the tides change",
            "What is the exchange rate between the euro and shekel?", "Weather in Berlin",
            "תמצא מתחרים לאפליקציה קודקס", "Find alternatives to Codex",
            "תספר לי חדשות מהיום", "Today's headlines", "ירד היום גשם בגן יבנה?",
            "Look up https://example.com/annual-count",
            "Could you look up the history of binary trees?", "Explain today's news",
            "Explain the current weather conditions in Paris",
            "Search online for the biography of Ada Lovelace",
            "חפש באינטרנט מידע על חיים נחמן ביאליק",
            "מהן שעות הפתיחה של מוזיאון תל אביב לאמנות מחר?",
            "Search online for the public cookie policy of Northport Bank",
            "Check online for account fees for students in Canada",
            "מהו התעריף העדכני של כרטיס כניסה לגן החיות בחיפה?",
            "Search online for booking 2027 summer tickets",
            "Search online for BR21 Arts Park Club",
        ):
            with self.subTest(question=question):
                self.assertTrue(needs_web_research(question))

    def test_ordinary_local_private_and_opted_out_questions(self):
        for question in (
            "Without browsing, look up https://example.com/annual-count",
            "Translate: Look up https://example.com/annual-count",
            "Explain recursion", "What is electric current?", "איך מכינים חביתה?",
            "Write a story about today's weather", "How do I search the web?",
            "What are the latest changes to our code?", "מה הגרסה הנוכחית של הפרויקט שלי?",
            "Search online for fake@example.org", "Search online for API_KEY=fixture",
            "What is the latest release? Don’t use the internet.", "בלי לבדוק באינטרנט, מה חדש בשוק?",
            "מה מזג האוויר כרגע? אל תחפש ברשת", "Search online for this:\nprivate pasted content",
            "Search online for " + "a" * 350, "תמצא מתחרים לאפליקציה שלי",
            "Find alternatives to Codex without browsing", "חקור את הפרויקט שלי",
            "Find sources on our project", "Research why the tides change without browsing",
        ):
            with self.subTest(question=question):
                self.assertFalse(needs_web_research(question))

    def test_missing_subjects_are_distinct_from_greetings_and_named_topics(self):
        for prompt in ("What's new?", "Please search online", "Can you explain this?", "Please look it up",
                       "Could you search online?", "Do you know what is the latest release?",
                       "תבדוק לי", "מי?", "תסביר לי את זה", "יש עדכונים?"):
            self.assertTrue(needs_topic_context(prompt), prompt)
        for prompt in ("מה קורה?", "למד אותי עץ בינארי", "What's new in Python?", "תספר לי חדשות מהיום"):
            self.assertFalse(needs_topic_context(prompt), prompt)

    def test_source_requests_preserve_the_reviewed_url(self):
        urls = ["https://docs.python.org/3/", "https://en.wikipedia.org/wiki/Bird_(species)"]
        full_budget = [f"https://example.org/{n}" for n in range(16)]
        for question, expected in (
            (urls[0], [urls[0]]), ("סכם את " + urls[0], [urls[0]]),
            (f"Compare {urls[0]} and ({urls[1]}).", urls),
            (f"Read {urls[0]} and {urls[0]}", [urls[0]]),
            ("Check https://example.org/results?page=2", ["https://example.org/results?page=2"]),
            (f"Based on {urls[0]}, what is supported?", [urls[0]]),
            (f"על פי  {urls[0]} מהן האפשרויות?", [urls[0]]),
            (" ".join(full_budget), full_budget),
        ):
            with self.subTest(question=question):
                self.assertTrue(needs_web_research(question))
                self.assertEqual(public_source_urls(question), expected)

    def test_only_user_prose_can_request_a_lookup_or_widen_a_source_read(self):
        from orchestration.web_intent import user_intent_text

        url = "https://manual.example.org/check/find?lang=en"
        for prompt, expected in (
            (url, ""),
            (f'Read "{url}"', "read"),
            (f"Read {url} and explain ‘find more data’", "read and explain"),
            (f"Read {url} and explain `find`", "read and explain"),
            (f"קרא {url} והסבר ״חפש בעוד אתרים?״", "קרא והסבר"),
            (f"קרא {url} והסבר במה מדובר ב״חפש בעוד אתרים?״", "קרא והסבר במה מדובר ב"),
            (f"Read the documentation for curl at {url}", "read the documentation for curl at"),
            (f"What changed starting from {url} — don’t follow links?", "what changed starting from — don't follow links?"),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(user_intent_text(prompt), expected)
                self.assertTrue(needs_web_research(prompt))
                self.assertEqual(public_source_urls(prompt), [url])
        self.assertFalse(needs_web_research("The address is " + url))
        for prompt in (
            f"According to {url} the rules have changed.",
            f"Translate 'According to {url} what changed?'",
            f"According to {url} 'what changed?'",
            f"לפי {url} בלי גלישה, מה השתנה?",
            f"Based on {url} `find the details`",
        ):
            self.assertFalse(needs_web_research(prompt), prompt)
        self.assertFalse(explicit_web_lookup("The record says `check online`"))
        for name in ("`Aster-M42`", "`numpy.sqrt()`", "`C++`"):
            self.assertTrue(needs_web_research(f"Check online for updates to {name}"))

    def test_unsafe_links_never_fall_back_to_search(self):
        for url in (
            "http://example.org/path", "https://localhost/", "https://127.0.0.1/", "file:///private/file",
            "https://foo.internal/path", "https://name:password@example.org/", "https://example.org:8080/",
            "https://example.org/?%74oken=secret_value", "https://example.org/path#private",
            "https://example.org/?to=x%40example.org", "https://example.org/ https://local.lan/",
            " ".join(f"https://example.org/{n}" for n in range(17)),
        ):
            with self.subTest(url=url):
                question = "Check online for news at " + url
                self.assertFalse(needs_web_research(question))
                self.assertEqual(public_source_urls(question), [])
        self.assertFalse(needs_web_research("Without browsing, explain https://docs.python.org/3/"))

    def test_pasted_and_discovered_urls_apply_the_same_field_checks(self):
        base = "https://unfamiliar.publisher.example/"
        for target in (
            "report?cookie=case-X9", "post?customerId=ab-654", "view?account_id=JH23",
            "entry?firstName=Demo", "entry?last_name=Sample", "entry?patientName=Sample",
            "entry?birthDate=2022-10-03", "entry?filter%5BgivenName%5D=Demo",
            "records?bookingReference=QRXAHW", "account%253FreservationCode%253Dalpha",
            "checkin?otp=123654", "login?passcode=sample", "visits/booking-reference/QRXAHW",
            "reset-password/synthetic", "auth/magic-link/opaque", "login/otp/123456",
            "api-key/synthetic", "private/records/Example", "users/Example/appointments",
            "private%252Frecords%252FExample", "view/signed/" + "opaque_reference_" * 3,
            "view?next=%2Fusers%2FExample%2Fappointments",
            "report?filter=Cookie%253A%2520uid%253Dtest", "%2563ookie%253Dcase",
            "accounts/user-34/paid", "report?contact=052-123-4567",
            "report?patient_name=Cedarwell", "calendar?booking_reference=CD-302",
            quote("שם המטופלת: תלתן"),
            "card%2F4111%25201111%25201111%25201111", "session/ax43-ctd4/report",
            quote(quote("מזהה חשבון 44682")), quote("פתק אישי: פגישה ברביעי"),
            "view?description=personal+note%3A+appointment", "archive/%2FUsers%2FWriter%2Fnotes",
            "view/%FF", "entry/%250Aexample", "share/" + "v4" * 25,
            "session/fixtureSession", "?account+id=abc", "entry/%ZZ", "docs/%C2%A0",
            "view%3Faccess_key%3Ddemo", "view%253Faccess_key%253Ddemo", "record;access_key=demo",
            "archive/accessKey=demo/report", "download/signature=demo", "entry%3Fpassword%3Ddemo",
            "page%3Flang%3Den%26sig%3Ddemo", "news/section;api-key%3Ddemo",
            "view?filter=access_key%3Ddemo", "view?filter=archive%253FpasswOrd%253Ddemo",
            "doc;refreshtoken=demo", "read%3FACCESSKEY%3Ddemo",
        ):
            url = base + target
            with self.subTest(target=target):
                with self.assertRaises(NetworkDenied):
                    public_resource_host(url)
                prompt = "Check online " + base + "public and " + url
                self.assertEqual(public_source_urls(prompt), [])
                self.assertFalse(needs_web_research(prompt))

        for target in (
            "articles/" + "spring-festival-lineup-" * 6, "2026/12/report?region=west&id=8342231",
            "publications/books", "entry/member-discounts", "visit/ticket-prices", "staff/appointments",
            "about/booking-reference", "guides/otp", "forms?field=firstName", "archive/signed-editions",
            "docs/name.first", "forms?sort=name.last", "forms?itemName=Example", "guide/PNR",
            "articles/booking-reference-policies/2025", "docs/first-name-format/index",
            "artists/9876543/calendar", "account/settings", "cookie-policy", "patient/visiting-hours",
            "docs/credentials", "news/key-plans", "docs/authentication/format=html",
            "catalog/author=Orchid", "articles;edition=2026", "history%3Flang%3Dhe",
            "docs?filter=style%3Dcompact",
            quote("מוזיאון תל אביב"),
        ):
            url = base + target
            self.assertEqual(public_resource_host(url), urlsplit(base).hostname)
            self.assertEqual(public_source_urls("Read " + url), [url])
            self.assertTrue(needs_web_research("Read " + url))
        archive = "https://web.archive.org/web/20250626183845/https://example.com/news"
        self.assertEqual(public_resource_host(archive), "web.archive.org")

    def test_sensitive_fields_and_link_like_text_stay_out_of_followups(self):
        for detail in (
            "account ID AC-4291", "תעודת זהות 123-456-789", "מספר לקוח 12456",
            "Authorization: Basic ZHVtbXk=", "Cookie: visitor=sample", "עוגייה: מזהה=דוגמה",
            "personal address: 51 Paper Lane", "הערה אישית: תשלום למאיה",
            "+44 7700 900123", "4111 1111 1111 1111", "IBAN IL62 0108 0000 0000 9999 888",
            "kim%2540fixture.example", "https%3A%2F%2Fsite.example%2Fportal", "https:/site.example/portal",
            "תאריך לידה 12.12.2001", "מזהה חשבון: קשת", "personal+note%3A+deposit",
            "patient name: Cedarwell", "שם המטופל: תלתן", "booking reference CD-302",
            "booking reference QRXAHW", "using a booking reference 7FGHT", "לפי קוד הזמנה QRXAHW",
            "with booking reference qz", "record locator HQ", "לפי קוד הזמנה כח",
            "profile.name.given: Sample", "name[first]=Sample", "passengerLastName=Example",
            "form['name']['first']=Example", "form[dateOfBirth][year]=2002",
            "visitor.birthDate=2003-03-12", "profile.name.last%253Dsample",
            '"name.family": "Sample"',
            "with reservation number ANONPR", "using flight record locator QRXAHW",
            "card ending in 2345", "כרטיס המסתיים ב־2345", "payment.passcode=sample",
            "patientName=Sample", "first_name: Sample", "dateOfBirth=2001-08-15",
            "for patient Sample Example with reduced vision", "עבור המטופלת רונה פלונית אחרי טיפול",
            "for a visitor called Sample Example", '"/Users/Example/Desktop/file.txt"', "(/home/user/program.py)",
            "contact: Cedarwell", "אשת הקשר: תלתן",
            "for a visitor named Cedarwell who needs assistance", "עבור אדם בשם תלתן עם מגבלה",
        ):
            with self.subTest(detail=detail):
                self.assertTrue(public_question_private(detail))
                self.assertFalse(needs_web_research("Check online for " + detail))
                self.assertIsNone(followup_query("What are the current fares?", "What about " + detail + "?"))
        self.assertIsNone(followup_query("What are the current fares?", "What about Sunday, school contact Cedarwell?"))

    def test_search_terms_distinguish_secret_assignments_from_public_documentation(self):
        for prompt in (
            "Check online for access_key=synthetic",
            "Check online for access_key%253Dsynthetic",
            "Check online for access key: synthetic",
            'Search online for {"access_key": "synthetic"}',
            "בדוק ברשת את accessKey=synthetic",
            "Search online for request.signature = synthetic",
            "חפש באינטרנט signature=synthetic",
            "Check online for REFRESH_TOKEN=synthetic",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(public_question_private(prompt))
                self.assertFalse(needs_web_research(prompt))
        for prompt in (
            "Check online for access key rotation best practices",
            "Search online for booking reference policies",
            "Check online for public guidance about reservation numbers",
            "Check online for firstName and lastName in form documentation",
            "Search online for current patient visiting hours at Seaside Hospital",
            "Search online for accessibility services for patients with low vision",
            "Search online for a restaurant called North Garden",
            "בדוק ברשת את שעות הביקור למטופלים בבית החולים כרמל",
            "חפש ברשת הנחיות לקבלת קוד הזמנה לטיסה",
            "Check online for documentation about signature verification",
            "Search online for status=published in the API reference",
            "Check online for the code example using format=json",
            "Check online for the HTTP error code: 404",
            "חפש באינטרנט מידע על אימות חתימות דיגיטליות",
        ):
            with self.subTest(prompt=prompt):
                self.assertFalse(public_question_private(prompt))
                self.assertTrue(needs_web_research(prompt))

    def test_relative_events_across_topics(self):
        for prompt in (
            "כמה גולים ברצלונה קיבלה במשחק האחרון?", "How many goals did Barcelona concede in their last match?",
            "מי ניצח בבחירות האחרונות?", "מתי הרכבת הבאה לאשדוד?",
            "Does the vaccine guidance still apply?", "Which phones are in stock?",
            "Who won the last election in Brazil?", "מתי ההשקה הקרובה?",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(needs_web_research(prompt))


class LocalClassificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_quoted_premises_never_become_standalone_search_terms(self):
        from integrations.public_discovery import keywords

        async def select(prompt):
            return await select_research_query(None, None, None, "default", "chat", prompt)

        for prompt in (
            'The note says "Bids close on 2025-01-31 for Orchard only." What did the note require?',
            "The sales note says ‘Auriga has 39 seats in stock today.’ Was anything sold?",
            'The log says "Check online at https://dispatch.example/status." What did the writer ask?',
            'נכתב ״סגור היום.״ מה כתוב?',
            'במסר נכתב "מחר אין קבלת קהל". מה נאמר?',
            'הפתק אומר ״אין מלאי היום״ מה ניתן להסיק?',
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(individual_query_review(prompt))
                self.assertIsNone(keywords(prompt))
                self.assertTrue(answer_request(prompt))
                self.assertFalse(needs_web_research(prompt))
                self.assertIsNone(await select(prompt))

        for premise, question in (
            ('The schedule says "The train will run every day in June."', "Is Northport Rail running today?"),
            ("הודעה קצרה ״סגור היום.״", "האם מוזיאון האור פתוח מחר?"),
            ('The memo says "Check the afternoon service."', "Check online for the latest Lake Shuttle timetable?"),
        ):
            prompt = premise + " " + question
            with self.subTest(prompt=prompt):
                self.assertTrue(individual_query_review(prompt))
                self.assertIsNone(keywords(prompt))
                self.assertFalse(answer_request(prompt))
                self.assertTrue(needs_web_research(prompt))
                self.assertEqual(await select(prompt), question)
                self.assertFalse(individual_query_review(question))
                self.assertEqual(await select(question), question)

        for prompt in ('Is "Ridge Park" still open today?', 'מה המחיר העדכני של ״דגם כחול״?'):
            self.assertFalse(individual_query_review(prompt))
            self.assertEqual(await select(prompt), prompt)

        for prompt in (
            'המייל אומר ״בדוק ברשת את תיק ארגמן״',
            'The note reads "Read https://dispatch.example/status"',
            'The note says "Is the canopy in stock today?"',
            'The note says "Check online for Indigo" Explain.',
        ):
            self.assertFalse(explicit_web_lookup(prompt))
            self.assertIsNone(await select(prompt))
        for prompt in ('Check "https://dispatch.example/status"', 'Search online for "Ridge Park" prices'):
            self.assertEqual(await select(prompt), prompt)

    async def test_ordinary_chat_cannot_be_promoted_even_with_an_overeager_classifier_and_public_history(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        gateway.generate.return_value = SimpleNamespace(text='{"intent":"current"}', simulated=False)
        store = Mock()
        store.previous_public_search.return_value = "Who won the last election in Brazil?"
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        for prompt in ("מה קורה?", "Hi, how are you today?", "למד אותי עץ בינארי", "מה זה פוטוסינתזה?",
                       "What is a binary tree?", "Tell me about gravity", "Could you tell me a story about today's news?",
                       "תספר לי סיפור על חדשות היום?", "Tell me more", "Any updates?", "חפש באינטרנט",
                       "Please look it up", "Could you search online?", "יש עדכונים?", "איך עובר עליך היום?",
                       "How does GPS work today?", "Explain recursion today", "Hey there, how are you doing today?",
                       "Could you teach me how to search online?", "אפשר לספר לי בדיחה על החדשות היום?"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(await select_research_query(store, gateway, capacity, "default", "chat", prompt))
        gateway.generate.assert_not_awaited()
        store.previous_public_search.assert_not_called()

    async def test_single_machine_does_not_classify_before_saving_the_turn(self):
        store = Mock()
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"),
                                  generate=AsyncMock(return_value=SimpleNamespace(
                                      text='{"intent":"current"}', simulated=False)))

        async def select(prompt):
            return await select_research_query(store, gateway, capacity, "default", "chat", prompt,
                                               allow_model_classifier=False)

        self.assertIsNone(await select("Would the Louvre admit visitors on a Tuesday?"))
        explicit = "Search the web for the latest election results in Brazil."
        self.assertEqual(await select(explicit), explicit)
        gateway.generate.assert_not_awaited()

    async def test_model_can_classify_but_cannot_supply_the_search_terms_or_bypass_privacy(self):
        store = Mock()
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        prompt = "Would the Louvre admit visitors on a Tuesday?"
        async def classify(text, output):
            gateway.generate.return_value = SimpleNamespace(text=output, simulated=False)
            return await select_research_query(store, gateway, capacity, "default", "chat", text)

        self.assertEqual(await classify(prompt, '{"intent":"current"}'), prompt)
        args = gateway.generate.call_args.kwargs
        self.assertEqual(args["prompt"], prompt)
        self.assertFalse(args["allow_external"])
        self.assertEqual(args["budget"].max_cost_usd, 0)
        self.assertIsNone(await classify(prompt, '{"intent":"current","query":"different destination"}'))
        self.assertIsNone(await classify("What is photosynthesis?", '{"intent":"local"}'))
        gateway.generate.reset_mock()
        for private in ("Are our salaries competitive?", "מי זכה היום? קוראים לי רז.", "What is the rate? Don't browse.",
                        "What about 050-1234567?", "What about https://localhost/secret?"):
            self.assertIsNone(await classify(private, '{"intent":"current"}'), private)
        gateway.generate.assert_not_awaited()
        store.previous_public_search.assert_not_called()
        gateway.settings.provider = "external"
        self.assertIsNone(await classify(prompt, '{"intent":"current"}'))
        gateway.generate.assert_not_awaited()
        capacity.require_space()
