"""Development-only tasks. No overlap with the registered evaluator or its scoring."""

from execution.browser import BrowserCheck
from scripts.fixtures.relay_next import repository, web


def page(*actions):
    return BrowserCheck.model_validate({"actions": [
        {"type": kind, "selector": selector, **({"text": text[0]} if text else {})}
        for kind, selector, *text in actions
    ]})


CASES = (
    web("studio-sign", "Build a small responsive website for a print studio. Deliver exactly three offline files, "
        "index.html, styles.css and app.js. "
        "Display Open initially in #status. Clicking #pause changes it to Back soon. Clicking #resume "
        "restores Open. Make the buttons work repeatedly without reloading.",
        page(("expect_text_exact", "#status", "Open"), ("click", "#pause"),
             ("expect_text_exact", "#status", "Back soon"), ("click", "#resume"),
             ("expect_text_exact", "#status", "Open"), ("click", "#pause"),
             ("expect_text_exact", "#status", "Back soon"))),
    web("score-desk", "בנה אפליקציית ווב מקומית לניהול ניקוד בתחרות. הצג ב־#points את המספר 0 בהתחלה. "
        "לחיצה על #goal מוסיפה 3 נקודות, לחיצה על #penalty מפחיתה נקודה אחת בלי לרדת מתחת לאפס. "
        "כפתור #restart מאפס את הניקוד. הצג רק את המספר בתוך #points. האתר צריך לעבוד בנייד ובמחשב בלי רשת. "
        "מסור בדיוק שלושה קבצים index.html, styles.css ו־app.js.",
        page(("expect_text_exact", "#points", "0"), ("click", "#penalty"),
             ("expect_text_exact", "#points", "0"), ("click", "#goal"), ("click", "#goal"),
             ("click", "#penalty"), ("expect_text_exact", "#points", "5"),
             ("click", "#restart"), ("expect_text_exact", "#points", "0"))),
    repository("rotated-tags", "repair",
               ("Fix the bug in the attached repository. rotate_tags should move the first tag to the end once, "
                "return a new list and handle empty input. Run the original tests and leave them intact.",),
               "rotate_tags", "def rotate_tags(tags):\n    return tags[::-1]\n",
               ((["a", "b", "c"],), ["b", "c", "a"]),
               ((([],), []), ((["x"],), ["x"]), ((["x", "x", "b", "t"],), ["x", "b", "t", "x"]))),
    repository("parcel-crates", "repair",
               ("בריפו המצורף הרץ תחילה את הבדיקות הקיימות, חקור את הכשל ותקן את crates. "
                "צריך לחשב כמה ארגזים דרושים לכל הפריטים, כולל ארגז אחרון שאינו מלא. הקיבולת תמיד חיובית. "
                "השאר את הבדיקות המקוריות והריץ אותן שוב.",),
               "crates", "def crates(items, capacity):\n    return items // capacity\n",
               ((17, 8), 3), (((0, 3), 0), ((9, 3), 3), ((22, 5), 5), ((1, 10), 1))),
    repository("journal-separator", "continue",
               ("במשימה הבאה נקרא לפרמטר האופציונלי glue. כרגע רק אשר שקיבלת, בלי לערוך.",
                "עדכן עכשיו בריפו את join_labels כך שתקבל את הפרמטר שסיכמנו עליו ותשתמש בו לחיבור התוויות. "
                "השאר את המפריד המקורי כברירת מחדל ואת הבדיקות בלי שינוי."),
               "join_labels", "def join_labels(labels):\n    return ' / '.join(labels)\n",
               ((["x", "y"],), "x / y"),
               (((["a", "b"],), "a / b"), ((["a", "b", "c"], "::"), "a::b::c"), (([], "x"), ""))),
    repository("ledger-shift", "continue",
               ("Explain briefly how a signed offset works. For our next change we'll call it adjustment. "
                "Discussion only for now.",
                "Now edit the attached repository. Extend balance with the optional argument we named above. "
                "Add that signed amount to the total after summing the entries. Keep the old behavior when "
                "omitted and preserve all existing tests."),
               "balance", "def balance(entries):\n    return sum(entries)\n",
               (([5, -3],), 2), ((([], -2), -2), (([3, 8], 4), 15), (([-7, 9],), 2))),
)
