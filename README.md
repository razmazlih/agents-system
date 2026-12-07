# Relay

Relay היא סביבת עבודה עם AI בעברית ובאנגלית. לכל פרויקט יש שיחות, מקורות והרצות שאפשר לחזור אליהם. אפשר לשאול מודל מקומי שאלה, לבקש מחקר עם ציטוטים או למסור משימת פיתוח ולבדוק את התוצר. ההתקנה הפשוטה פועלת על מחשב אחד. בהתקנה משותפת אפשר לחלק עבודה בין מחשבים מורשים ולהשוות את תוצאותיה.

[![בדיקות הענף הראשי](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml)

[הפעלה מקומית](#run-locally) · [עבודה בשיחה](#examples) · [איך זה עובד](#architecture) · [למידה](#continuous-learning) · [פיתוח ובדיקות](#repository-map)

![מסך השיחה של Relay בעברית, עם בורר פרויקט ותיבת הודעה](docs/screenshots/relay-workbench-he.png)

<a id="run-locally"></a><a id="server"></a><a id="install-on-a-private-server"></a>

## הפעלה ראשונה על מחשב אחד

נדרשים macOS או Linux, ‏Git, ‏Python 3.12 ומעלה עם `venv`, דפדפן ו־Ollama עם מודל שיחה מותקן. ב־Apple Silicon השתמשו בגרסה המקומית של Ollama. המפעיל של Relay משתמש במשקלי המודל שכבר מותקנים במחשב.

```sh
git clone https://github.com/razmazlih/agents-system.git
cd agents-system
./scripts/setup
./scripts/start
```

1. פתחו את [הממשק המקומי](http://127.0.0.1:8780/). בחיבור ישיר מהמחשב תיכנסו בהרשאת מפעיל. לתפקיד אחר בחרו בהגדרות כניסה עם מפתח.
2. בתיבת ההודעה בחרו פרויקט ומודל מותקן. שלחו שאלה קצרה, למשל ״הצע שלוש דרכים לחסוך בחשמל בבית״. השיחה תופיע בהיסטוריה של הפרויקט.
3. בחלון מסוף נוסף הריצו `./scripts/start status`. הפלט מציג בנפרד אם Ollama זמין, אם המודל נמצא ואם תהליך השרת הנוכחי כבר קיבל ממנו תשובה. לעצירה הריצו `./scripts/start stop`.

**בהתקנה קיימת**, השתמשו באותו קובץ `.env` פרטי ובאותו `DATA_DIR` כדי לשמור על השיחות והפרויקטים. במעבר לעותק אחר של הריפו אפשר להפנות את `RELAY_ENV_FILE` לקובץ הקיים. לפני העברת הפורט למחשב אחר הגדירו `RELAY_LOCAL_REQUIRE_KEY=1` והפעילו מחדש. [הפעלה ושדרוג](docs/SINGLE_MACHINE.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md)

| אם רוצים… | מסלול ההתקנה |
| --- | --- |
| להפעיל את Relay בקונטיינרים במחשב או בשרת פרטי | ל־Docker Compose יש הגדרה חד־פעמית ואחסון מתמשך משלו. [Compose מקומי](docs/LOCAL_COMPOSE.md) · [שרת פרטי](SERVER_SETUP.md) |
| להריץ ניסויי למידה על מחשב אחד | מפעילים Coordinator, מסד PostgreSQL ו־Worker לצד Ollama. [התקנת למידה מקומית](docs/CONTINUOUS_LEARNING.md#standalone-local-learning) |
| לשתף עבודה בין כמה מחשבים | מקימים Coordinator ומצרפים כל Worker בהזמנה מוגבלת לפרויקט ולסוגי משימות. [צירוף מחשב](docs/DISTRIBUTED_RELAY.md#add-a-computer) · [אירוח ה־Coordinator](docs/VERCEL_CONTROL_PLANE.md) |

<a id="examples"></a><a id="what-you-can-do"></a><a id="engineering"></a><a id="models"></a><a id="api"></a>

## מה אפשר לעשות בשיחה

| משימה | איך משתמשים בתוצאה |
| --- | --- |
| **שאלה או ניתוח** | בחרו מצב אוטומטי ואת רמת ההעמקה. שאלה פשוטה יכולה להיענות ישירות. למשימה מורכבת Relay יכולה לתכנן שלבים, להיעזר בכמה תפקידים ולבדוק את התשובה. פתחו את **תהליך החשיבה** כדי לראות אילו פעולות ובדיקות נרשמו. [מצבי העבודה](docs/ADAPTIVE_WORKFLOW.md) |
| **מחקר עם מקורות** | בקשו למשל ״מה השתנה בגרסה האחרונה של פייתון? צרף מקורות״. מנהל יכול לאשר את הבקשה בשיחה או להגדיר הרשאת חיפוש לפרויקט. לפתיחת קישורי HTTPS שהודבקו בשיחה יש הרשאה נפרדת. כאשר היא מופעלת, Relay יכולה לקרוא את הקישורים ישירות. פתחו **מקורות** בסוף התשובה כדי לקרוא את הקטע שעליו נשענת כל הפניה. הדוח נשמר בספריית הפרויקט. [הרשאות, ספקים ומכסות](docs/INTEGRATIONS.md#web-and-cited-research) |
| **עבודה עם ידע קיים** | שמרו מסמכים והערות בפרויקט ובקשו לאתר פרט מתוכם. אפשר לחזור לרשומת המקור, לבדוק את הגרסה ולברר סתירה בין רשומות. [ידע ואחזור](docs/KNOWLEDGE.md) |
| **פיתוח ובדיקת תוצר** | חברו מאגר מורשה לסקירת קוד. בהתקנה עם מודל ו־Broker מתאים אפשר גם לבקש אתר ולתאר פעולה שהאתר חייב לבצע. Relay בונה גרסה, בודקת אותה ב־Chromium ויכולה לנסות לתקן כשל. לאחר אימות מוצלח אפשר לפתוח תצוגה מקדימה ולהוריד ZIP מהשיחה. [עבודה עם מאגרים](docs/REPOSITORY_ENGINEERING.md) · [מסירת אתר](docs/ENGINEERING.md) |

![חלונית המקורות בעברית מציגה את שם המפרסם ואת קטעי הטקסט שצוטטו](docs/screenshots/chat-sources-he.png)

[תצוגת מקורות בנייד](docs/screenshots/chat-sources-mobile-he.png) · [מדריך מפעיל בעברית ודוגמאות API](docs/OPERATOR_GUIDE_HE.md) · [משימות מתוזמנות](docs/AUTOMATIONS.md) · [מיומנויות לפי פרויקט](docs/PROJECT_SKILLS.md)

<a id="architecture"></a><a id="distributed-workers"></a>

## איך בקשה עוברת במערכת

**בהפעלה מקומית**, הדפדפן שולח את ההודעה לשרת FastAPI. השרת מזהה את המשתמש והפרויקט, שומר את השיחה ב־SQLite ובוחר מסלול לפי הבקשה, מצב העבודה והתקציב. המסלול יכול להחזיר תוצאה מחושבת, לפנות למודל דרך שער המודלים או לבקש פעולה מכלי רשום. הרשאות הפרויקט קובעות אילו כלים ומקורות זמינים. אירועי הביצוע והתשובה חוזרים לשיחה ונשמרים לעיון בהיסטוריה. [ארכיטקטורה](ARCHITECTURE.md) · [גבולות הרשאה ואמון](SECURITY.md)

**בהתקנה משותפת**, ה־Coordinator שומר ב־PostgreSQL את התור, הקצאות העבודה והתוצאות. כל Worker יוזם חיבור, מקבל עבודה שמתאימה להרשאות וליכולות שלו ומחזיר תוצאה עם פרטי הביצוע. כך אפשר להריץ מודל על המחשב שבו הוא מותקן ולעיין בתוצאה ממחשב אחר. התקנה מקומית יכולה גם לקבל גישת קריאה לידע משותף בפרויקטים שהוגדרו לכך. [עבודה מבוזרת](docs/DISTRIBUTED_RELAY.md) · [דרישות חומרה](HARDWARE_REQUIREMENTS.md)

<a id="continuous-learning"></a><a id="automation"></a>

## מה Relay לומדת ואיך בודקים את זה

המעבדה בודקת אם שינוי **בדרך ביצוע המשימה** משפר תוצאות. היא מריצה גרסת בסיס ומועמד על אותן משימות, מודדת איכות וצריכת משאבים ושומרת גם ניסויים שנכשלו. במרכז הבקרה אפשר לפתוח את הראיות ולהשוות הרצות שתנאיהן תואמים. למידת רקע מחייבת פרויקט ו־Worker מורשים ומכסה מתאימה. [למידה רציפה](docs/CONTINUOUS_LEARNING.md) · [מדדים ומרכז הבקרה](docs/VISUAL_INTELLIGENCE.md)

עם Worker אישי מוגדר על Mac, מנהל יכול לפתוח **למידה ← הלמידה שלי**, להפעיל עבודת רקע או לעצור קבלת עבודה חדשה, לעקוב אחרי המכסה ולראות כמה זוגות ניסוי הושלמו. העבודה שכבר התקבלה יכולה להסתיים. [הגדרה חד־פעמית ובקרות](docs/CONTINUOUS_LEARNING.md#personal-learning-controls-on-mac) · [צילום מסך בנייד](docs/screenshots/continuous-learning-mobile-he.png)

<a id="repository-map"></a><a id="reference"></a><a id="checks"></a>

## מפת הקוד ובדיקות

| תחום | איפה להתחיל |
| --- | --- |
| הפעלה ותצורה | [מפעיל מקומי](scripts/start) · [מחזור חיי השרת](scripts/local_runtime.py) · [Compose](compose.yaml) |
| ממשק, שיחה ומקורות | [ממשק השיחה](frontend/conversations.js) · [תצוגת המקורות](frontend/chat-sources.js) · [API לשיחות](backend/conversations.py) · [אחסון שיחות](memory/conversations.py) |
| בחירת מסלול, מודלים ואימות | [תכנון אדפטיבי](orchestration/adaptive.py) · [שער המודלים](models/gateway.py) · [אימות תשובות](orchestration/verification.py) |
| כלים, מחקר ופיתוח | [רישום כלים](tools/registry.py) · [כניסה למחקר מתוך שיחה](backend/chat_research.py) · [איסוף וייחוס מקורות](integrations/research.py) · [סביבת ביצוע](execution/) |
| תור, Workers ולמידה | [Coordinator](backend/control_plane.py) · [תור](relay_cluster/queue.py) · [Worker](relay_cluster/worker.py) · [ניסויי למידה](relay_cluster/learning.py) · [מעבדה](lab/) |
| בדיקות וראיות | [חבילות הבדיקה](tests/) · [מסלולי CI](.github/workflows/checks.yml) · [דוחות אימות](docs/validation/) |

לאחר ההתקנה אפשר להריץ את בדיקות היחידה מקומית. למסלול האינטגרציה המלא ב־Linux נדרשים גם כלי שרת PostgreSQL זמינים ב־`PATH` או מוגדרים לפי מדריך הבדיקות. האפשרות `--with-postgres` יוצרת מסד זמני ומסירה אותו בסיום. [דרישות ופקודות לכל מסלול](TESTING.md#offline-regression)

```sh
.venv/bin/python -m scripts.test_offline unit
.venv/bin/python -m scripts.test_offline integration --with-postgres
```

<a id="roadmap"></a>

**מה כבר אומת.** בדיקות הדפדפן והתעבורה משחזרות פעולות משתמש עם נתונים זמניים ותגובות מתוסרטות. במסירת אתר הן בודקות גם את התצוגה המקדימה ואת הקבצים שחולצו מה־ZIP. לשיחה מקומית יש דוח נפרד עם Ollama אמיתי. מסירת אתר עם המודל המקומי ובדיקת התוצר ב־Safari עדיין דורשות הרצה נפרדת. [ראיות מסירת אתר](docs/validation/website-delivery-repair-2026-12-07.md) · [בדיקת מודל מקומי](docs/validation/single-machine-2026-12-06.md) · [סטטוס](STATUS.md) · [מפת דרך](ROADMAP.md) · [משימות פתוחות](TASKS.md)
