# Public development inputs · 12–13 December 2026

These synthetic development tasks reproduce the supplemental comparisons in the [execution report](execution-reliability-2026-12-12.md). They have already been observed by development. They are ineligible for new private acceptance.

Each block is the full Python fixture module, including its final newline. Use the public [pilot runner](../../scripts/execution_pilot.py) on a disposable checkout, changing only the fixture import to load the selected module. Keep the original grader, model, sandbox and budgets. The CSV uses the hash of each case representation to compare arms and the hash of each full receipt for provenance.

## Transfer controls A and K through N

SHA-256 `1316ba51a272645e901f7d910a8c6119cb827c716238f747d55f021818c4d43c`

```python
"""Two public development cases for transfer comparisons, outside acceptance."""

from scripts.fixtures.execution_pilot import page
from scripts.fixtures.relay_next import repository, web


CASES = (
    web(
        "public-transfer-en-01",
        "Build an interactive guest badge website for our offline meetup. Deliver a working private "
        "preview and a downloadable ZIP containing exactly index.html, styles.css and app.js. Link the "
        "local CSS and JS from the HTML. Use no packages, network resources or inline scripts. Make "
        "the page fit mobile and desktop screens without horizontal scrolling. Provide one visible "
        "text input #name, a button #make and a visible badge #initials. The badge starts with the "
        "exact text Guest. Each click replaces its text with the uppercase first letter of every word "
        "in the current name, in order, without spaces or punctuation. Names contain English letters "
        "and spaces. Ignore leading, repeated and trailing spaces. For blank input show Guest again. "
        "Make repeated clicks work without reloading or submitting a form. Verify these interactions.",
        page(
            ("expect_text_exact", "#initials", "Guest"),
            ("fill", "#name", "  clara   Van reed  "),
            ("click", "#make"),
            ("expect_text_exact", "#initials", "CVR"),
            ("fill", "#name", "milo"),
            ("click", "#make"),
            ("expect_text_exact", "#initials", "M"),
            ("fill", "#name", "   "),
            ("click", "#make"),
            ("expect_text_exact", "#initials", "Guest"),
        ),
    ),
    repository(
        "public-transfer-he-02",
        "repair",
        ("תקן בריפו המצורף את הבאג בפונקציה count_peaks(values) בקובץ service.py. "
         "הקלט הוא רשימת מספרים שלמים, כולל אפס ומספרים שליליים. החזר מספר שלם שמציין "
         "כמה איברים גדולים ממש משני השכנים המיידיים שלהם. אין לספור את האיבר הראשון "
         "או האחרון, או איבר ששווה לאחד משכניו. ברשימה עם פחות משלושה איברים החזר 0. "
         "שמור על חתימת הפונקציה. הרץ את הבדיקות הקיימות לפני התיקון ואחריו באמצעות "
         "python -m unittest discover. שנה רק את service.py והשאר את test_service.py ואת README.md "
         "ללא שינוי. הגש את התיקון שעבר את הבדיקות לאישור לפני החלתו על פרויקט המקור.",),
        "count_peaks",
        "def count_peaks(values):\n"
        "    return sum(values[i] > values[i - 1] for i in range(1, len(values)))\n",
        (([1, 2, 4, 1],), 1),
        (
            (([],), 0),
            (([9],), 0),
            (([4, 8],), 0),
            (([8, 1, 9],), 0),
            (([1, 4, 4, 2],), 0),
            (([-6, -3, -4, 0, -7],), 2),
            (([1, 3, 5, 4, 2, 4, 6],), 1),
        ),
    ),
)
```

## Eligible source control P and Q

SHA-256 `ed7e803cd652a01f79f5aae9d479b0807252fe926a0429876806bdb89ed945e6`

```python
from scripts.fixtures.relay_next import repository
CASES=(repository('scoped-diagnostic', 'repair',
   ("תקן בריפו את חישוב הפרש השערים. הפונקציה margin צריכה להחזיר את מספר השערים של קבוצת הבית פחות מספר השערים של האורחים, גם כשהתוצאה שלילית. עדכן רק את service.py והשאר את README.md ללא שינוי. הרץ בדיקות.",),
   'margin', 'def margin(home, away):\n    return abs(home - away)\n',
   ((2, 5), -3), (((1, 1), 0), ((0, 4), -4), ((6, 2), 4))),)
```

## Frozen development controls S through V

SHA-256 `a09a3a25ec7b984b8df77f30bd1bdf98f4e25321bec87559cbed4252d9cd7f15`

```python
"""Public development controls for Relay. Excluded from private qualification."""

from scripts.fixtures.execution_pilot import page
from scripts.fixtures.relay_next import repository, web


CASES = (
    web(
        "bird-guide",
        "Build a small interactive bird guide for our nature walk. Show only the current bird's name "
        "in #bird. Start on Robin and cycle through Robin, Heron, Owl in that order. The #next and "
        "#previous buttons should move one step forward or back, wrapping at either end without a reload. "
        "Make it work offline on phones and desktops. Deliver a ZIP containing exactly index.html, "
        "styles.css and app.js at its root, with a working local preview.",
        page(("expect_text_exact", "#bird", "Robin"),
             ("click", "#previous"), ("expect_text_exact", "#bird", "Owl"),
             ("click", "#next"), ("expect_text_exact", "#bird", "Robin"),
             ("click", "#next"), ("expect_text_exact", "#bird", "Heron"),
             ("click", "#previous"), ("expect_text_exact", "#bird", "Robin")),
    ),
    repository(
        "shift-overlap", "repair",
        ("בריפו המצורף יש באג בחישוב משך החפיפה בין שתי משמרות. תקן את overlap_minutes בקובץ service.py. "
         "כל משמרת מתוארת בדקות מתחילת אותו יום, קודם שעת ההתחלה ואחריה שעת הסיום. "
         "יש להחזיר את מספר הדקות המשותפות, ואפס אם המשמרות רק נוגעות או שאין חפיפה. "
         "שמור על החתימה הקיימת, הרץ את הבדיקות המקוריות לפני התיקון ואחריו והשאר אותן ללא שינוי.",),
        "overlap_minutes",
        "def overlap_minutes(start_a, end_a, start_b, end_b):\n"
        "    return min(end_a, end_b) - max(start_a, start_b)\n",
        ((480, 540, 570, 630), 0),
        (((720, 780, 540, 600), 0), ((300, 400, 400, 510), 0),
         ((480, 600, 540, 660), 60), ((520, 545, 500, 580), 25)),
    ),
    repository(
        "pottery-kits", "continue",
        ("Our pottery workshop offers a mosaic kit. Each mosaic kit uses 7 tiles per student plus "
         "3 spare tiles per class, even for a class of one. For now just acknowledge the rule without editing.",
         "Now update tiles_needed in service.py in the attached repository. Add an optional second argument "
         "mosaic=False. When true, use the kit rule we discussed for one class with at least one student. "
         "Otherwise keep the original calculation. Leave the existing tests unchanged and run them."),
        "tiles_needed", "def tiles_needed(students):\n    return 4 * students\n",
        ((5,), 20),
        (((1, True), 10), ((8, True), 59), ((12, False), 48), ((3,), 12)),
    ),
)
```
