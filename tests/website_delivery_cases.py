"""Reviewed synthetic sites and prompts for the conversation delivery replay."""

from scripts.accept_website import GOAL, challenge
from tests.website_fixture import SOURCE

SHIFT_PROMPT = """תבנה אתר לניהול משמרות אישיות בשם ״המשמרות שלי״.

האתר יהיה בעברית, מימין לשמאל, ונוח לשימוש בטלפון ובמחשב. אפשר להוסיף משמרת עם תאריך, שעת התחלה, שעת סיום והערה אופציונלית. הצג את המשמרות לפי תאריך, עם אפשרות לערוך ולמחוק כל משמרת ולראות את סך שעות העבודה בחודש שנבחר.

משמרת שמסתיימת אחרי חצות צריכה להיספר נכון. לדוגמה, 22:00 עד 06:00 הן 8 שעות. אם שעת ההתחלה ושעת הסיום זהות, הצג שגיאה ברורה בעברית. שמור את הנתונים ב־localStorage כשהדפדפן מאפשר זאת, והשתמש בזיכרון זמני אם האחסון חסום בתצוגה המקדימה.

צור אתר עובד בתיקייה חדשה ונפרדת, עם שלושה קבצים בלבד: index.html, styles.css ו-app.js. השתמש ב־HTML, CSS ו־JavaScript רגיל. כלול כפתור לטעינת נתוני דוגמה כדי שאוכל להתנסות בלי להקליד משמרות אמיתיות.

בדוק בדפדפן שאפשר להוסיף משמרת לילה, לקבל סיכום של 8 שעות, לערוך את המשמרת ולמחוק אותה. בדוק גם שהמשמרת נשמרת אחרי טעינה מחדש באתר המיוצא ושהמסך נוח לשימוש ברוחב של 390 פיקסלים.

בסיום, תן לי תצוגה מקדימה וקובץ ZIP להורדה, וציין בקצרה אילו בדיקות עברו בפועל."""

SHIFT_SOURCE = {
    "index.html": """<!doctype html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>המשמרות שלי</title>
<link rel="stylesheet" href="styles.css">
<script src="app.js" defer></script>
</head>
<body>
<main>
<h1>המשמרות שלי</h1>
<label>תאריך <input id="date" type="date"></label>
<label>התחלה <input id="start" type="time"></label>
<label>סיום <input id="end" type="time"></label>
<label>הערה <input id="note"></label>
<button id="save" type="button">שמור משמרת</button>
<button id="sample" type="button">טען דוגמה</button>
<p id="error" role="alert"></p>
<label>חודש להצגה <input id="month" type="month"></label>
<p>סך שעות בחודש <output id="hours">0</output></p>
<ul id="shifts"></ul>
</main>
</body>
</html>
""",
    "styles.css": """body { font: 1rem system-ui; margin: 0; background: #f0f5f5; color: #172536; }
main { max-width: 45rem; margin: auto; padding: 1rem; }
label { display: block; margin-block: .75rem; }
input, button { font: inherit; min-height: 2.6rem; max-width: 100%; }
li { margin-block: .75rem; }
#error { color: #9a241c; }
""",
    "app.js": """const el = id => document.getElementById(id);
const clock = new Date();
const today = [clock.getFullYear(), String(clock.getMonth() + 1).padStart(2, '0'),
  String(clock.getDate()).padStart(2, '0')].join('-');
let rows = [];
let editing = null;
try { rows = JSON.parse(localStorage.getItem('shifts') || '[]'); } catch {}
el('date').value = today;
el('month').value = today.slice(0, 7);
function minutes(time) {
  const [hour, minute] = time.split(':').map(Number);
  return hour * 60 + minute;
}
function persist() {
  try { localStorage.setItem('shifts', JSON.stringify(rows)); } catch {}
}
function render() {
  const visible = rows.filter(row => row.date.startsWith(el('month').value))
    .sort((first, second) => second.date.localeCompare(first.date));
  el('hours').textContent = visible.reduce((total, row) =>
    total + (minutes(row.end) - minutes(row.start) + 1440) % 1440, 0) / 60;
  el('shifts').replaceChildren(...visible.map(row => {
    const li = document.createElement('li');
    li.append(row.date + ' ' + row.start + '–' + row.end + ' ' + row.note + ' ');
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.textContent = 'ערוך';
    edit.className = 'edit';
    edit.onclick = () => {
      editing = row.id;
      for (const key of ['date', 'start', 'end', 'note']) el(key).value = row[key];
    };
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'מחק';
    remove.className = 'remove';
    remove.onclick = () => {
      rows = rows.filter(other => other.id !== row.id);
      if (editing === row.id) editing = null;
      persist();
      render();
    };
    li.append(edit, remove);
    return li;
  }));
}
el('save').onclick = () => {
  const row = Object.fromEntries(['date', 'start', 'end', 'note'].map(key => [key, el(key).value]));
  if (!row.date || !row.start || !row.end || row.start === row.end) {
    el('error').textContent = 'יש להזין תאריך ושעות התחלה וסיום שונות';
    return;
  }
  el('error').textContent = '';
  row.id = editing ?? Date.now();
  rows = rows.filter(other => other.id !== row.id);
  rows.push(row);
  editing = null;
  persist();
  render();
};
el('sample').onclick = () => {
  rows.push({id: Date.now(), date: today, start: '09:00', end: '17:00', note: 'דוגמה'});
  persist();
  render();
};
el('month').onchange = render;
render();
""",
}
SHIFT_BROKEN = {**SHIFT_SOURCE, "app.js": SHIFT_SOURCE["app.js"].replace(
    "el('month').value = today.slice(0, 7);", "el('month').value = '2024-01';"
)}
CONVERTER_PROMPT = """Build a responsive standalone recipe-scaling website called Kitchen Ratios. Put the whole site in
index.html, styles.css and app.js with no external resources. Accept original and target servings and grams
of an ingredient, show the scaled grams rounded to two decimal places, and show a clear error for zero original
servings. Verify the calculation in a browser and give me a preview and downloadable ZIP."""
CONVERTER_SOURCE = {
    "index.html": """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kitchen Ratios</title>
<link rel="stylesheet" href="styles.css">
<script src="app.js" defer></script>
<main>
<h1>Kitchen Ratios</h1>
<label>Original servings <input id="original" type="number" value="4"></label>
<label>Target servings <input id="target" type="number" value="6"></label>
<label>Ingredient in grams <input id="grams" type="number" value="250"></label>
<button id="scale" type="button">Scale ingredient</button>
<p id="result" aria-live="polite"></p>
</main>
</html>
""",
    "styles.css": "main { max-width: 40rem; padding: 1rem; margin: auto; font: 1rem system-ui; } label { display: block; }",
    "app.js": """const el = id => document.getElementById(id);
el('scale').onclick = () => {
  const [original, target, grams] = ['original', 'target', 'grams'].map(id => el(id).valueAsNumber);
  el('result').textContent = original > 0 && target > 0 && grams >= 0
    ? (grams * target / original).toFixed(2) + ' g'
    : 'Enter positive serving counts and a nonnegative weight.';
};
""",
}


def fill(id, value):
    return {"type": "fill", "selector": "#" + id, "text": value}


def click(selector):
    return {"type": "click", "selector": selector}


def expect(selector, value):
    return {"type": "expect_text", "selector": selector, "text": value}


def plan(case, date):
    title = {"shifts": "המשמרות שלי", "journal": "Field Journal", "converter": "Kitchen Ratios"}[case]
    if case == "shifts":
        def total(value):
            return {"type": "expect_text_exact", "selector": "#hours", "text": value}
        actions = [
            fill("date", date), fill("start", "22:00"), fill("end", "06:00"), fill("note", "משמרת בדיקה"),
            click("#save"), total("8"), {"type": "navigate", "path": "/"}, total("8"), click(".edit"),
            fill("end", "05:00"), click("#save"), total("7"), click(".remove"), total("0"),
            fill("end", "22:00"), click("#save"), expect("#error", "שעות התחלה וסיום שונות"),
            click("#sample"), total("8"),
        ]
    elif case == "journal":
        actions = [
            {"type": "expect_text_exact", "selector": "#count", "text": "0"},
            fill("note", "Sample log"),
            {"type": "expect_text_exact", "selector": "#add", "text": "Add"},
            {"type": "click_expect_change", "selector": "#add", "result_selector": "#count", "text": "1"},
            expect("#entries", "Sample log"),
        ]
    else:
        actions = [fill("target", "9"), click("#scale"), expect("#result", "562.50 g")]
    return {
        "summary": title,
        "design": "Three local static assets with a responsive form and in-page interactions.",
        "steps": ["Create separate HTML, CSS and JavaScript", "Verify the required interaction"],
        "browser": {"server": "static", "entry": ".", "actions": actions},
        "source_files": ["index.html", "styles.css", "app.js"],
    }


def independent_actions(case):
    if case == "journal":
        return challenge().model_dump()["actions"]
    if case == "converter":
        return [fill("original", "3"), fill("target", "7"), fill("grams", "113"), click("#scale"),
                expect("#result", "263.67 g"), fill("original", "0"), click("#scale"),
                expect("#result", "Enter positive serving counts")]
    return []


CASES = {
    "shifts": (SHIFT_PROMPT, SHIFT_SOURCE),
    "journal": (GOAL, SOURCE),
    "converter": (CONVERTER_PROMPT, CONVERTER_SOURCE),
}
