"""Public development probes. Never include these in a qualification round."""

from scripts.fixtures.execution_pilot import page
from scripts.fixtures.relay_next import repository, web


CASES = (
    repository("package-weight", "repair",
               ("תקן את הבאג במאגר בקובץ service.py. הפונקציה weight צריכה לסכום רק משקלים חיוביים, "
                "גם כאשר הרשימה ריקה. הבדיקות כבר קיימות, השאר אותן ללא שינוי.",),
               "weight", "def weight(values):\n    return sum(values)\n",
               (([2, -4, 7],), 9), ((([],), 0), (([-10, -1],), 0), (([4, 0, 2, -3],), 6))),
    repository("falling-readings", "repair",
               ("Fix the attached repository so falls returns the number of times a reading is strictly lower "
                "than the previous one. Empty and single readings give zero. Leave the tests intact.",),
               "falls", "def falls(values):\n    count = 0\n    for i in range(1, len(values)):\n"
               "        if values[i] >= values[i - 1]:\n            count += 1\n    return count\n",
               (([5, 4, 3],), 2), ((([],), 0), (([1],), 0), (([3, 3, 2, 4, 0],), 2), (([1, 2, 3],), 0))),
    repository("rental-credit", "continue",
               ("For the next edit we will call an optional argument credit. Only acknowledge this for now.",
                "Now update the attached repository. Extend rent to subtract the optional amount we named "
                "from the total price. Never return a negative price. Omission keeps the original behavior. "
                "Preserve all existing tests."),
               "rent", "def rent(days, rate):\n    return days * rate\n",
               ((3, 7), 21), (((1, 4, 8), 0), ((3, 5, 4), 11), ((7, 3), 21))),
    web("train-board", "Build an offline responsive website for a train platform. Deliver exactly index.html, "
        "styles.css and app.js. Initially show Waiting in #board. The button #arrive sets #board to "
        "Boarding. The button #depart sets it to Departed. Keep both controls usable repeatedly.",
        page(("expect_text_exact", "#board", "Waiting"), ("click", "#arrive"),
             ("expect_text_exact", "#board", "Boarding"), ("click", "#depart"),
             ("expect_text_exact", "#board", "Departed"), ("click", "#arrive"),
             ("expect_text_exact", "#board", "Boarding"))),
)


# A separate transfer check, frozen after the original seven development probes.
TRANSFER = repository(
    "tier-price", "repair",
    ("Fix the attached repository. Run the original tests before and after your edit. "
     "The service charges 8 credits per item for the first 5 items, then 3 per additional item. "
     "A zero or negative quantity costs nothing. Preserve the tests and the public signature.",),
    "price", "def price(quantity):\n    return quantity * 8\n",
    ((7,), 46), (((-2,), 0), ((0,), 0), ((1,), 8), ((5,), 40), ((6,), 43), ((16,), 73)),
)
