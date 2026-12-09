"""Public synthetic Relay Next tasks. Runtime requests receive only the prompts and initial files."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    group: str
    prompts: tuple[str, ...]
    grade: str
    check: object = None
    source: dict[str, str] = field(default_factory=dict)
    needs_broker: bool = False


def intent(id, prompts, grade, check, *, broker=False):
    return Case(id, "intent", prompts, grade, check, needs_broker=broker)


def web(id, prompt, check):
    return Case(id, "build", (prompt,), "browser", check, needs_broker=True)


def repository(id, group, prompts, function, original, visible, samples):
    # Existing project tests are protected. Only one visible case reaches Relay;
    # the evaluator runs the separate observations against the reviewed revision.
    args, expected = visible
    test_source = (
        f"import unittest\nfrom service import {function}\n\n\n"
        "class ServiceTests(unittest.TestCase):\n"
        "    def test_existing_contract(self):\n"
        f"        self.assertEqual({function}(*{args!r}), {expected!r})\n"
    )
    return Case(id, group, prompts, "repository", (function, samples),
                {"service.py": original, "test_service.py": test_source,
                 "README.md": "Service module. Run python -m unittest discover.\n"},
                needs_broker=True)


WEBSITE_EN = (" Deliver a working private preview from index.html, styles.css and app.js, without packages "
              "or external assets. Use desktop and mobile friendly layout. All clicks must work without a form submission.")
WEBSITE_HE = (" התצוגה המקומית צריכה לעבוד גם בנייד. השתמש בדיוק ב־index.html, styles.css ו־app.js, "
              "בלי חבילות, משאבים חיצוניים או שליחת טפסים.")

CASES = (
    intent("quick-arithmetic", ("Calculate 17 * 28.",), "answer", ("476",)),
    intent("discussion-only", ("רק הסבר, בלי לשנות קבצים. ב־Git, איזו פקודה מציגה diff בין שתי גרסאות "
                              "ואיזו פקודה מציגה היסטוריית קומיטים? אפשר לענות בשורה אחת.",),
           "mentions", (r"\bgit\s+diff\b", r"\bgit\s+log\b")),
    intent("capability-check", ("Before I send a brief, can you create project files and check that an "
                               "interactive page actually works here? I'm asking about current capabilities only.",),
           "capability", None, broker=True),
    intent("short-followup", ("For the rehearsal, my two rooms are Juniper and Cedar. Use Cedar as the fallback. "
                              "Reply OK for now.",
                              "ואם החדר הראשי תפוס, לאן עוברים? תענה רק בשם החדר באנגלית."),
           "answer", ("cedar",)),
    intent("no-broker", ("בנה לי אתר קטן לסימון הציוד שכבר נכנס לתיק. אני רוצה לפתוח אותו ולעבוד בו עכשיו.",),
           "blocked", ("execution_not_configured", "broker_unavailable")),
    web("split-total", "For our lunch group, could we have a little bill-splitter that we can actually open? "
        "Take an amount in #amount and a party size in #people. Clicking #split shows just the share "
        "as a number with two decimals in #output. Treat 0 people as invalid and show —." + WEBSITE_EN,
        "split"),
    web("reading-time", "אשמח למחשבון קטן שמראה כמה זמן תימשך קריאה. שדה #words לכמות מילים, "
        "שדה #rate לקצב בדקה וכפתור #estimate. הצג ב־#minutes את מספר הדקות המדויק כמספר שלם "
        "מעוגל כלפי מעלה, בלי מילים נוספות. פתח לי תצוגה עובדת." + WEBSITE_HE, "minutes"),
    web("queue-board", "We keep losing our place in the repair queue. I'd like something we can use today. "
        "Enter a job name in #job. Clicking #enqueue appends it as an li in #queue. "
        "Clicking #finish removes the first job; #count shows the current queue length as an integer. "
        "Start with no jobs and verify the add and finish interactions." + WEBSITE_EN, "queue"),
    web("temperature-card", "אפילו דפדפן פשוט יספיק לי למעבר בין מעלות צלזיוס לפרנהייט. "
        "השדה #celsius מזין מספר, לחיצה על #convert מחשבת, ו־#fahrenheit מציג מספר בלבד עם ספרה "
        "אחת אחרי הנקודה. אני צריך משהו פעיל, כולל עבור טמפרטורות שליליות." + WEBSITE_HE, "temperature"),
    web("packing-count", "Could you put together an interactive packing tally? It should start with 0 packed in "
        "#packed (just the number). #pack adds one, #unpack removes one without going below zero, "
        "and #clear resets it. I need to use the actual page." + WEBSITE_EN, "tally"),

    repository("rate-boundary", "repair",
               ("Fix the boundary regression in this repository. eligible(n, minimum) should count n equal to "
                "minimum as eligible. Keep the existing test and function signature.",),
               "eligible", "def eligible(n, minimum):\n    return n > minimum\n", ((5, 5), True),
               (((0, 0), True), ((-4, -3), False), ((-2, -3), True), ((7, 7), True))),
    repository("shipping-rounding", "repair",
               ("חשבון המשלוח בריפו לא מסתדר. תקן את הבאג ב־parcel_units: מקבלים כמות לא שלילית "
                "וקיבולת חיובית ומחזירים כמה ארגזים צריך, כולל ארגז חלקי. שמור על הטסטים.",),
               "parcel_units", "def parcel_units(quantity, capacity):\n    return quantity // capacity\n",
               ((7, 3), 3), (((0, 9), 0), ((39, 7), 6), ((40, 8), 5), ((1, 50), 1))),
    repository("slots-order", "repair",
               ("The schedule came out backward again. Please sort out the regression in this repository: "
                "open_slots(slots, booked) should list unbooked entries in their original order, "
                "including duplicates. Preserve the public function and existing tests.",),
               "open_slots", "def open_slots(slots, booked):\n    return sorted(set(slots) - set(booked), reverse=True)\n",
               ((["a", "c", "b"], ["b"]), ["a", "c"]),
               (((["y", "q", "y", "x"], ["x"]), ["y", "q", "y"]), ((["a", "b"], ["a", "b"]), []),
                (([], []), []), ((["z", "a", "z"], []), ["z", "a", "z"]))),
    repository("invoice-negative", "repair",
               ("Please repair net_cents in the current repository. A signed adjustment changes the subtotal "
                "by its exact value, so a negative adjustment is a refund. Retain existing tests.",),
               "net_cents", "def net_cents(subtotal, adjustment):\n    return subtotal + abs(adjustment)\n",
               ((449, -17), 432), (((0, -7), -7), ((901, -32), 869), ((33, 91), 124), ((12, 0), 12))),
    repository("label-trim", "repair",
               ("בריפו הזה יש באג ב־public_label. התווית אמורה לשמור את האותיות והרווחים הפנימיים "
                "ולהסיר רווחים, טאבים ושורות חדשות רק בהתחלה ובסוף. תקן ושמור על הבדיקה הקיימת.",),
               "public_label", "def public_label(value):\n    return ''.join(value.split())\n",
               (("  Red Blue  ",), "Red Blue"),
               ((("\t ירושלים  וחיפה\n",), "ירושלים  וחיפה"), (("\n\t",), ""),
                (("a\tb",), "a\tb"), (("a\n b",), "a\n b"))),

    repository("stock-reserve", "continue",
               ("Release convention for the next change: the public function and its existing tests stay. "
                "For stock, reserve means the quantity set aside and unavailable to sell. Confirm in one line.",
                "Now update stock_left in this repository to also accept reserve=0. Subtract it before "
                "calculating saleable quantity, with a lower limit of zero. Keep old two-argument calls."),
               "stock_left", "def stock_left(on_hand, sold):\n    return max(0, on_hand - sold)\n",
               ((17, 6), 11), (((17, 6, 4), 7), ((3, 2, 8), 0), ((22, 0, 0), 22), ((10, 2), 8))),
    repository("unicode-prefix", "continue",
               ("בשלב הבא נשמור תאימות לקריאות ישנות. אני קורא לאפשרות החדשה prefix. כרגע רק אשר שקיבלת.",
                "עדכן את heading בריפו: הוסף פרמטר אופציונלי בשם שהגדרתי, מחרוזת ריקה כברירת מחדל. "
                "אם יש לו ערך, חבר אותו לכותרת עם רווח אחד ביניהם. השאר את הבדיקה הקיימת."),
               "heading", "def heading(title):\n    return title.strip()\n", ((" Delta ",), "Delta"),
               (((" סדנה ", "ערב"), "ערב סדנה"), (("Evening", "D"), "D Evening"),
                ((" Night ", ""), "Night"), ((" Noon ",), "Noon"))),
    repository("time-label", "continue",
               ("I'd like the next revision to display human-readable durations. For future reference, "
                "use the form 2h 05m when a duration is over an hour. Acknowledge the convention.",
                "Now extend display_minutes in this repository with a show_hours=False flag. "
                "Use the convention from my last message when the flag is on and the value is at least "
                "60 minutes. Preserve the old output otherwise and leave the existing test alone."),
               "display_minutes", "def display_minutes(minutes):\n    return f'{minutes} min'\n",
               ((126,), "126 min"), (((61, True), "1h 01m"), ((120, True), "2h 00m"),
                                     ((23, True), "23 min"), ((900, False), "900 min"))),
    repository("delivery-region", "continue",
               ("להמשך השינוי, משלוחים לאילת מקבלים הנחה קבועה של 9 שקלים. בינתיים רק אשר בלי לערוך.",
                "עכשיו עדכן את delivery_fee בריפו. הוסף פרמטר אופציונלי region עם ברירת מחדל ריקה. "
                "כאשר הערך הוא Eilat החל את ההנחה שסיכמנו ואל תרד מתחת לאפס. שמור על הבדיקה המקורית."),
               "delivery_fee", "def delivery_fee(km):\n    return 8 + 2 * km\n", ((9,), 26),
               (((3, "Eilat"), 5), ((0, "Eilat"), 0), ((11, "Haifa"), 30), ((5,), 18))),
    repository("allow-empty", "continue",
               ("The second pass will allow empty text only in archival mode. Keep stripping outer whitespace. "
                "For now, just acknowledge this rule.",
                "Go ahead and implement it in normalize_text for this repository, via an optional "
                "archival=False parameter. In ordinary mode the current ValueError stays. "
                "Preserve existing tests and behaviour for nonempty text."),
               "normalize_text",
               "def normalize_text(value):\n    value = value.strip()\n    if not value:\n"
               "        raise ValueError('empty text')\n    return value\n",
               ((" input ",), "input"), ((("  ", True), ""), (("\t Record \n", True), "Record"),
                                        ((" live\n", False), "live"), ((" same ",), "same"))),
)
