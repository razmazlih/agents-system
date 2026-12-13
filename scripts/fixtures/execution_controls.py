"""Public synthetic development probes. Only prompts and source files go to Relay."""

from scripts.fixtures.execution_pilot import page
from scripts.fixtures.relay_next import repository, web


CASES = (
    web(
        "studio-caption",
        "בנה אתר קטן להפעלת כיתוב בשידור חי, עם תצוגה מקומית שעובדת בנייד ובמחשב. "
        "מסור בדיוק שלושה קבצים index.html, styles.css ו־app.js בלי תלויות חיצוניות. "
        "בתחילת השידור הצג ב־#caption את הטקסט Off air. "
        "הקלדתי שם דובר בשדה #speaker ונושא בשדה #topic. בלחיצה על #post הצג ב־#caption "
        "רק את השם, אחריו רווח, התו |, רווח והנושא. הסר רווחים בקצוות של כל שדה. "
        "אם אחד השדות ריק הצג במקום הכיתוב את המילה Missing. כפתור #clear מחזיר את הכיתוב "
        "למצב Off air. אפשר לעדכן שוב ושוב בלי טעינה מחדש.",
        page(
            ("expect_text_exact", "#caption", "Off air"),
            ("fill", "#speaker", "  טל רז  "), ("fill", "#topic", "  צלילי העיר "),
            ("click", "#post"), ("expect_text_exact", "#caption", "טל רז | צלילי העיר"),
            ("fill", "#speaker", "Mira"), ("fill", "#topic", "   "),
            ("click", "#post"), ("expect_text_exact", "#caption", "Missing"),
            ("fill", "#speaker", "Jo Lee"), ("fill", "#topic", "Night sky"),
            ("click", "#post"), ("expect_text_exact", "#caption", "Jo Lee | Night sky"),
            ("click", "#clear"), ("expect_text_exact", "#caption", "Off air"),
        ),
    ),
    repository(
        "overdue-loans", "continue",
        (
            "בספרייה שלנו השאלה נחשבת באיחור החל מהיום ה־22, כולל היום הזה. "
            "כרגע רק אשר שקיבלת את הכלל, בלי לערוך קבצים.",
            "Now update loan_count in the attached repository. Each entry is the number of days "
            "one book has been on loan. Add an optional second argument overdue_only=False. "
            "When true, count only overdue books under the rule we agreed on. Otherwise count all "
            "books as before. Keep the existing tests intact and run them.",
        ),
        "loan_count", "def loan_count(days):\n    return len(days)\n",
        (([7, 28, 14],), 3),
        ((([21, 22, 23, 22], True), 3), (([0, 1, 21], True), 0),
         (([], True), 0), (([50, 22], True), 2), (([4, 42], False), 2), (([2, 2, 30],), 3)),
    ),
    repository(
        "night-shift", "repair",
        (
            "Please fix shift_minutes(start, end) in the attached repository. Both inputs are integer "
            "minutes since midnight, from 0 to 1439. Return elapsed minutes for shifts shorter than a day. "
            "An earlier end time means the shift crossed midnight. Equal times mean zero minutes. "
            "Run the existing test before and after the fix. Preserve it and the function signature.",
        ),
        "shift_minutes", "def shift_minutes(start, end):\n    return end - start\n",
        ((1380, 90), 150),
        (((1439, 0), 1), ((310, 310), 0), ((0, 1439), 1439),
         ((680, 770), 90), ((501, 500), 1439), ((1280, 45), 205)),
    ),
)
