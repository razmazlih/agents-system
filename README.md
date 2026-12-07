# Relay

Relay היא סביבת עבודה עם AI בעברית ובאנגלית. מתחילים בשיחה, בוחרים פרויקט ועומק עבודה, ועוקבים אחר התשובה, המקורות ותוכנית הביצוע. אפשר להפעיל את Relay על מחשב אחד עם Ollama או לחבר מחשבים מורשים ל־Coordinator משותף. מרכז הבקרה מציג ראיות מהרצות, והמעבדה משווה דרכי עבודה בתנאים קבועים.

[![Relay validation on main](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml)

[התחלה מהירה](#run-locally) · [עבודה בשיחה](#examples) · [ארכיטקטורה](#architecture) · [למידה](#continuous-learning) · [יכולות ואימות](#what-you-can-do) · [מפת קוד](#repository-map)

![מסך שיחה חדשה ב־Relay בעברית](docs/screenshots/relay-workbench-he.png)

[מובייל](docs/screenshots/relay-workbench-mobile-he.png) · [מדריך מפעיל בעברית](docs/OPERATOR_GUIDE_HE.md) · [English setup and operation](DEPLOYMENT.md)

במצב אוטומטי, חישוב חשבוני שהמערכת מזהה מקבל תשובה מדויקת ומאומתת ללא קריאת מודל. בתוכנית הביצוע אפשר לראות את מסלול העבודה, השימוש במודל והבדיקות שנרשמו. [מדידה והשוואת גרסאות](docs/INTELLIGENCE_EVALUATION.md)

בבקשות לפלט מוגדר, למשל מספר בלבד או אובייקט JSON, Relay בודקת את הפורמט לפני הצגת הערך. בתשובה חופשית ממשיכה ההזרמה הרגילה. [מדידת איכות התשובות והפורמט](docs/INTELLIGENCE_FOLLOWUP_EVALUATION.md)

תיקון מפורש של ערך ובקשה לשליפת שדה מוגדר מהערות הפרויקט יכולים להיענות דרך הקוד וכלי הזיכרון הקיים. כאשר ברשומות שנשלפו יש ערכים סותרים, Relay מציגה את הסתירה. [מדידת השחרור](docs/INTELLIGENCE_RELEASE_EVALUATION.md)

<a id="run-locally"></a><a id="server"></a><a id="install-on-a-private-server"></a>

## התחלה מהירה

להפעלה מקומית על macOS או Linux נדרשים Git, ‏Python 3.12 ומעלה עם `venv`, דפדפן ו־Ollama עם מודל שיחה מותקן. ב־Apple Silicon השתמשו ב־Ollama Native. ההפעלה משתמשת במשקלים שכבר מותקנים.

```sh
git clone https://github.com/razmazlih/agents-system.git
cd agents-system
./scripts/setup
./scripts/start
```

1. פתחו את [Relay המקומית](http://127.0.0.1:8780/) ושלחו שאלה. בהפעלה Native, הגישה הישירה מכתובת ה־loopback מחברת אתכם כמפעיל. אפשר לדרוש מפתח באמצעות `RELAY_LOCAL_REQUIRE_KEY=1` ב־`.env` והפעלה מחדש.
2. בחרו מודל Ollama מותקן ליד בורר הפרויקט בתיבת ההודעה. הבחירה משמשת את סביבת העבודה וזמינה גם בהגדרות, בהפעלה Native ובפרופילי Compose המקומיים עם Ollama. השיחה נשמרת ב־SQLite.
3. השתמשו ב־`./scripts/start status` לבדיקת זמינות Ollama, המודל והיסק מוצלח בתהליך הנוכחי. לכיבוי או הפעלה מחדש השתמשו ב־`./scripts/start stop` או `./scripts/start restart`.

בהתקנה קיימת השתמשו באותו `.env` פרטי ובאותו `DATA_DIR` כדי לשמור על השיחות והפרויקטים. לעבודה מעותק אחר הגדירו `RELAY_ENV_FILE` שמצביע לקובץ הקיים. [פרטי הפעלה ושדרוג](docs/SINGLE_MACHINE.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md)

| מסלול | מתי להשתמש | נקודת כניסה |
| --- | --- | --- |
| Native במחשב אחד | שיחה פרטית עם SQLite ו־Ollama מקומי | `./scripts/start` · [המדריך המקומי](docs/SINGLE_MACHINE.md) |
| Docker Compose מקומי או בשרת פרטי | הפעלה בקונטיינרים עם מצב מתמשך משלה | אחרי הגדרה חד־פעמית, `docker compose up -d` להפעלה ו־`docker compose down` לכיבוי. בהרצה מקומית ניגשים ל־`127.0.0.1` בלי קוד. [התקנה מקומית](docs/LOCAL_COMPOSE.md) · [שרת פרטי](SERVER_SETUP.md) |
| למידה על מחשב אחד | Coordinator, ‏PostgreSQL, ‏Worker ו־Ollama באותו מארח | [למידה מקומית](docs/CONTINUOUS_LEARNING.md#standalone-local-learning) |
| Relay משותפת | Coordinator עם PostgreSQL ומחשבים מורשים שמריצים מודלים מקומית | [חיבור Worker](docs/DISTRIBUTED_RELAY.md#add-a-computer) · [Coordinator ב־Vercel](docs/VERCEL_CONTROL_PLANE.md) |

<a id="examples"></a><a id="engineering"></a><a id="models"></a><a id="api"></a>

## עבודה בשיחה

בחרו פרויקט מתיבת הכתיבה ועברו בין שיחות מההיסטוריה. פתחו **אפשרויות שיחה** כדי לבחור מצב ביצוע. במצב **אוטומטי**, בחרו רמת **העמקה** בין מהיר, קל, בינוני, מעמיק וגבוה. הרמה מנחה את Relay בבחירת היקף התכנון והתקציב. שאלה פשוטה יכולה להיענות ישירות גם ברמה גבוהה. משימה ניתוחית יכולה לכלול תכנון, חלוקת עבודה ובקשת חשיבה מובנית ממודל מקומי שתומך בכך. [כלי השיחה וההגדרות](docs/OPERATOR_GUIDE_HE.md) · [גרף אדפטיבי](docs/ADAPTIVE_WORKFLOW.md)

- **מחיקת שיחה**. לחצו על סמל הפח ליד השיחה בהיסטוריה ואשרו את המחיקה. השיחה וההרצות שלה יימחקו מהפרויקט. אם יש ריצה פעילה, יש להמתין לסיומה או לבטל אותה.
- **בדיקת ביצוע**. פתחו את **תהליך החשיבה** מעל התשובה כדי לראות בקצרה מה בוצע ובאיזה שלב. נתוני ההרצה, הפעילות המתועדת והאימות זמינים בהרחבה בתוך החלונית. [דוגמה לנייד](docs/chat-plan-mobile-he.png)
- **מחקר**. בקשו מקורות לשאלה, למשל ״איך מודדים היום את תנועת היבשות?״. כשהפרויקט מאשר חיפוש אוטומטי ופתיחת קישורים מודבקים, Relay יכול לבדוק עד 16 עמודי HTTPS ציבוריים באותה שאלה במסגרת האישור הקבוע. פתחו את **מקורות** בסוף התשובה כדי להשוות בין הטענות לקטעים שצוטטו. [חיפוש ומקורות](docs/INTEGRATIONS.md#web-and-cited-research)
- **סקירת קוד**. חברו מאגר מורשה לפרויקט ובקשו לסקור טיפול בשגיאות. כלי הפרויקט מציגים את גרסת המקור, השינויים והבדיקות. [סקירת קוד ותוצרים](docs/REPOSITORY_ENGINEERING.md)
- **בניית אתר**. בהתקנה מקומית עם Broker ומודל Ollama מותקן, תארו בשיחה את האתר ואת הפעולות שצריך לבדוק. Relay בונה מועמד, בודקת אותו ב־Chromium ומנסה לתקן לפי תוצאות הבדיקה. בהרצה שעברה אימות, פתחו את התצוגה המקדימה או הורידו את ה־ZIP ישירות מהשיחה. [הגדרת ההתקנה ומסירת האתר](docs/ENGINEERING.md)
- **עבודה מתוך קוד**. הפעילו את השרת והשתמשו במפתח המתאים לתפקיד ולפרויקט. [דוגמת API](docs/OPERATOR_GUIDE_HE.md#api)

<a id="architecture"></a><a id="distributed-workers"></a>

## ארכיטקטורה

```mermaid
flowchart LR
    subgraph Native["Relay Native · מחשב אחד"]
        Browser["ממשק השיחה"] --> API["API מקומי ותזמון שיחות"]
        API <--> SQLite[("SQLite · שיחות וידע פרטי")]
        API --> Route["בחירת מסלול, תקציב ואימות"]
        Route --> Gateway["Model Gateway"]
        Gateway --> Ollama["Ollama · מודל מותקן"]
        Route --> Broker["Broker לכלים מורשים · אם הוגדר"]
    end
    subgraph Shared["Relay משותפת · תפקידים אופציונליים"]
        Client["ממשק מפעיל או Companion"] --> Coordinator["Coordinator"]
        Coordinator <--> DB[("PostgreSQL · תור, חכירות וידע משותף")]
        Worker["Worker מורשה"] -->|"HTTPS · בקשת עבודה והחזרת תוצאות"| Coordinator
        Worker --> Provider["מודל מותקן על מחשב ה־Worker"]
    end
    API -.->|"קריאת ידע מאומתת · לפרויקטים שהוגדרו"| DB
```

במסלול Native, שיחה רגילה והיסטוריה נשארות מקומיות. בקשות מפורשות לידע משותף יכולות לקרוא ממסד קיים אם הוגדרו פרטי חיבור והרשאות לפרויקט. הגישה הזאת מוגבלת לקריאה. אפשר להפעיל תפקידים מבוזרים בהתקנה שהוגדרה לכך באמצעות `./scripts/start --mode configured`. ה־Coordinator שומר תור וחכירות, וה־Workers יוזמים את החיבור ומחזירים תוצאות וראיות. צירוף מחשב נעשה עם הזמנה מוגבלת לפרויקטים ולסוגי עבודה. [ארכיטקטורה](ARCHITECTURE.md) · [קריאת ידע משותף](docs/DISTRIBUTED_RELAY.md#shared-knowledge-on-one-machine) · [צירוף מחשב](docs/RABEN_SHARED_RELAY.md)

<a id="continuous-learning"></a><a id="automation"></a>

## למידה, הערכה ומרכז הבקרה

למידת הרקע מופעלת לפרויקט ול־Worker בהתאם למדיניות ולמכסה. המחקר משווה מועמד לגרסת בסיס על קבוצת משימות זהה ושומר מדדים, ראיות והחלטה. מדיניות השחרור קובעת אם המועמד יכול להפוך לגרסה המובילה של המחקר. שינויי ייצור עוברים ביקורת מפעיל. [הגדרת הלמידה והמכסות](docs/CONTINUOUS_LEARNING.md) · [מדיניות Runtime](docs/RUNTIME_POLICY.md)

```mermaid
flowchart LR
    Policy["פרויקט, Worker ומכסה מאושרים"] --> Pair["גרסת בסיס ומועמד על אותה קבוצת בדיקה"]
    Pair --> Gate{"איכות, רגרסיות ותקציב"}
    Gate -->|עבר| Review["החלטה לפי מדיניות השחרור"]
    Gate -->|נכשל| Reject["דחיית המועמד"]
    Review --> Evidence["שמירת החלטה, מדדים וראיות"]
    Reject --> Evidence
    Evidence --> Dashboard["מעבדה ומרכז הבקרה"]
```

במרכז הבקרה אפשר לראות אילו מדדים נאספו, להשוות הרצות עם תנאים תואמים ולעיין בנתוני Workers. הסימולטורים מציגים תרחישים מחושבים. הערכה זוגית מבוקרת בודקת תוצאות בפועל. [מרכז הבקרה והמחשות](docs/VISUAL_INTELLIGENCE.md) · [הערכה דינמית](docs/DYNAMIC_EVALUATION.md)

<a id="what-you-can-do"></a>

## יכולות ואימות

| יכולת | מה קיים | ראיה ומגבלת האימות |
| --- | --- | --- |
| שיחה מקומית ומצבי ביצוע | היסטוריה, הזרמה, ביטול, תכנון, מומחה ותהליכים מרובי סוכנים | ריצות עם Ollama מקומי בדקו שיחה דו־לשונית, רציפות וביטול בדפדפן, וכן Thinking ו־Multi-Agent דרך ה־API. [דוח Native](docs/validation/single-machine-2026-12-06.md) |
| ממשק ומרכז הבקרה | ניווט, תצוגה בהירה וכהה, גרפים, השוואת הרצות וסימולטורים | תרחישי Chromium בעברית ובאנגלית השתמשו בנתונים זמניים ובתגובות מדומות. אימות במכשירים פיזיים עדיין פתוח. [בדיקות דפדפן](TESTING.md#chat-interface) · [מרכז הבקרה](docs/VISUAL_INTELLIGENCE.md) |
| מחקר, ידע ותזמונים | מקורות וציטוטים, זיכרון לפי פרויקט, Skills בגרסאות ועבודה מתוזמנת | בדיקות הרשאות ותעבורה מתוסרטת מכסות אחזור ושימור. [מחקר](docs/RESEARCH_CHECKPOINT.md) · [ידע](docs/KNOWLEDGE.md) · [Skills](docs/PROJECT_SKILLS.md) · [תזמונים](docs/AUTOMATIONS.md) |
| פיתוח ויישומים מנוהלים | מקור מוצמד לגרסה, תיקונים, בדיקות, תוצרים ואימוץ לפי הרשאות | מסירת יישומים נבדקה עם ספק מתוסרט דרך ה־API והדפדפן. להסמכת פיתוח אוטונומי דרוש מבחן מודל נפרד. [הנדסת תוכנה](docs/REPOSITORY_ENGINEERING.md) · [יישומים](docs/MANAGED_APPLICATIONS.md) |
| תור, Workers וידע משותף | חכירות, מלאי מודלים, התאמת חומרה וגישה מוגבלת לפרויקט | PostgreSQL זמני שימש לבדיקות תעבורה ואחזור. קיימת גם ראיית Direct ממחשב Mac פיזי. אימות התאוששות של ההתקנה המאוחסנת ושני מחשבים פיזיים עדיין פתוח. [ראיות מאוחסנות](docs/validation/hosted-relay-release-2026-12-03.md) · [דרישות חומרה](HARDWARE_REQUIREMENTS.md) |
| למידה והשוואת אסטרטגיות | ניסויים זוגיים, קבוצות הערכה, קבלות וגרסאות הניתנות לשחזור | מחזור מלא נבדק עם נתונים סינתטיים. בהשוואה של שש משימות עם מודל אמיתי אף מסלול לא השיג הצלחה מלאה. תועלת כללית מהלמידה עדיין פתוחה. [למידה רציפה](docs/validation/continuous-learning-2026-12-03.md) · [השוואת ביצוע](docs/validation/adaptive-workflow-2026-12-03.md) |

פיילוט השיחה המאוחסנת זמין לבדיקה רק בפרויקט סינתטי מבודד שאושר בצד השרת. [תנאי הפיילוט והבדיקה הידנית](docs/HOSTED_CHAT_PILOT.md)

<a id="repository-map"></a><a id="reference"></a><a id="checks"></a>

## פיתוח ומפת קוד

| תחום | נקודת כניסה |
| --- | --- |
| הפעלה מקומית ובדיקת מצב | [`scripts/start`](scripts/start), [`scripts/local_runtime.py`](scripts/local_runtime.py) |
| ממשק שיחה, תכנון וניווט | [`frontend/conversations.js`](frontend/conversations.js), [`frontend/strength.js`](frontend/strength.js), [`frontend/plan.js`](frontend/plan.js), [`frontend/shell.js`](frontend/shell.js) |
| API, תזמון שיחות ושמירה | [`backend/conversations.py`](backend/conversations.py), [`backend/conversation_runs.py`](backend/conversation_runs.py), [`memory/conversations.py`](memory/conversations.py) |
| תכנון, מודלים וכלים | [`orchestration/adaptive.py`](orchestration/adaptive.py), [`models/gateway.py`](models/gateway.py), [`models/resources.py`](models/resources.py), [`tools/registry.py`](tools/registry.py), [`execution/`](execution) |
| ניתוב, הקשר ואימות תשובות | [`orchestration/auto_routing.py`](orchestration/auto_routing.py), [`memory/passages.py`](memory/passages.py), [`orchestration/verification.py`](orchestration/verification.py) |
| Coordinator, חכירות וידע משותף | [`backend/control_plane.py`](backend/control_plane.py), [`relay_cluster/queue.py`](relay_cluster/queue.py), [`relay_cluster/worker.py`](relay_cluster/worker.py), [`backend/shared_knowledge.py`](backend/shared_knowledge.py) |
| למידה ומרכז הבקרה | [`relay_cluster/learning.py`](relay_cluster/learning.py), [`lab/`](lab), [`backend/project_insights.py`](backend/project_insights.py), [`frontend/intelligence.js`](frontend/intelligence.js) |
| בדיקות וראיות | [`tests/`](tests), [השוואת מודלים מקומית](docs/INTELLIGENCE_EVALUATION.md), [GitHub Actions](.github/workflows/checks.yml), [דוחות אימות](docs/validation) |

לאחר ההתקנה, הריצו את בדיקות ה־Offline על Linux. לבדיקות האינטגרציה עם מסד PostgreSQL זמני הוסיפו `--with-postgres`. בדיקות דפדפן, OCI ומודל אמיתי דורשות סביבת אימות מתאימה. [הנחיות תרומה](AGENTS.md) · [הוראות בדיקה](TESTING.md#offline-regression)

```sh
.venv/bin/python -m scripts.test_offline all
```

<a id="roadmap"></a>

## אבטחה ומפת דרך

הרשאות נקבעות לפי זהות, תפקיד ופרויקט. כלי פיתוח פועלים במסגרת פרופיל ביצוע מוגדר. Relay מתייחס לפלט מודל, מסמך ותשובת כלי כנתונים. פרסום, שינוי הרשאות ופריסה לייצור כפופים לאישור מפעיל. [גבולות אמון](SECURITY.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md)

מצב המימוש, תוצאות הבדיקות ושערי הקבלה הפתוחים מתועדים במסמכי הפרויקט. [סטטוס](STATUS.md) · [מפת דרך](ROADMAP.md) · [משימות](TASKS.md) · [שערי אימות פתוחים](docs/VALIDATION_BACKLOG.md)
