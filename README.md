# Relay

Relay היא סביבת עבודה עם AI בעברית ובאנגלית. לכל פרויקט יש שיחות, מקורות והרצות שאפשר לחזור אליהם. אפשר לשאול מודל מקומי שאלה, לבקש מחקר עם ציטוטים או למסור משימת פיתוח ולבדוק את התוצר. Relay מיועדת להתקנה ולהפעלה על MacBook עם Apple Silicon, במצב Single Machine שבו השרת, המודלים והסוכנים פועלים על אותו מחשב. מכשירים מורשים יכולים להשתמש באותו ממשק בהתאם להגדרות הגישה של ההתקנה.

[![בדיקות הענף הראשי](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml)

[הפעלה מקומית](#run-locally) · [עבודה בשיחה](#examples) · [איך זה עובד](#architecture) · [למידה](#continuous-learning) · [פיתוח ובדיקות](#repository-map)

![מסך השיחה של Relay בעברית, עם בורר פרויקט ותיבת הודעה](docs/screenshots/relay-workbench-he.png)

<a id="run-locally"></a><a id="server"></a><a id="install-on-a-private-server"></a>

## הפעלה ראשונה על מחשב אחד

להפעלה נדרשים Git, ‏Python 3.12 ומעלה עם `venv`, דפדפן ו־Ollama Native עם מודל שיחה מותקן. Relay משתמשת במשקלים שכבר מותקנים במחשב.

```sh
git clone https://github.com/razmazlih/agents-system.git
cd agents-system
./scripts/setup
./scripts/start
```

1. פתחו את [הממשק המקומי](http://127.0.0.1:8780/). בחיבור ישיר מהמחשב תיכנסו בהרשאת מפעיל. לתפקיד אחר בחרו בהגדרות כניסה עם מפתח.
   כלי הסימון של Codex זמין בכתובת המקומית גם בהרצת Docker Compose ללא מפתח. השתמשו ב־`127.0.0.1` ובפורט שהוגדר לשירות.
2. בתיבת ההודעה בחרו פרויקט ורמת העמקה. Relay בוחרת מודל מקומי לכל פעולה, לפי צורכי הפעולה והמשאבים הזמינים. שלחו שאלה קצרה, למשל ״הצע שלוש דרכים לחסוך בחשמל בבית״. השיחה תופיע בהיסטוריה של הפרויקט.
3. בחלון מסוף נוסף הריצו `./scripts/start status`. הפלט מציג בנפרד אם Ollama זמין, אם המודל נמצא ואם תהליך השרת הנוכחי כבר קיבל ממנו תשובה. לעצירה הריצו `./scripts/start stop`.
4. לאימות מצומצם עם המודל המותקן הריצו `./scripts/start verify`. הבדיקה משתמשת במסד זמני לשתי הודעות דרך ה־API.

**בהתקנה קיימת**, השתמשו באותו קובץ `.env` פרטי ובאותו `DATA_DIR` כדי לשמור על השיחות והפרויקטים. במעבר לעותק אחר של הריפו אפשר להפנות את `RELAY_ENV_FILE` לקובץ הקיים. לפני העברת הפורט למחשב אחר הגדירו `RELAY_LOCAL_REQUIRE_KEY=1` והפעילו מחדש. [הפעלה ושדרוג](docs/SINGLE_MACHINE.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md)

לבדיקות מקדימות במק בלבד, אחרי ההתקנה הרגילה אפשר להפעיל פעם אחת את `./scripts/enable-mac-checks`. בדיקות מתחילות ברקע אחרי קומיט, ו־GitHub מאמת תוצאות חתומות לפני שימוש חוזר בדחיפת ענף. [דרישות, התקנה וביטול](TESTING.md#optional-mac-checks-before-push)

להפעלת הממשק המקומי מספיק להריץ `docker compose up --build -d`. לעצירה הריצו `docker compose down`. מפתחות חסרים נוצרים אוטומטית לכל הפעלה במצב מקומי. חיבור למודל דורש שירות מודל זמין.

אפשר להריץ את היישום ב־Docker Desktop על אותו MacBook ולהמשיך להשתמש ב־Ollama המקומי. לתצורת Compose יש אחסון מתמשך משלה. [Compose מקומי](docs/LOCAL_COMPOSE.md) · [בדיקות קבלה ל־Mac](docs/MAC_ACCEPTANCE.md)

כש־Ollama פועל על ה־Mac והיישום רץ ב־Docker Desktop, אפשר להפעיל [מדידת משאבים דרך הברוקר הפרטי](docs/LOCAL_COMPOSE.md#native-ollama-headroom). המדידה כבויה כברירת מחדל. כשהיא פעילה, Relay מתאימה את המודל ואת חלון ההקשר לזיכרון הפנוי לפני כל קריאה. [מדיניות המשאבים](docs/ADAPTIVE_HARDWARE.md#desktop-admission) · [אימות הניתוב](docs/validation/isolated-routing-2026-12-14.md)

ב־Auto אפשר לבקש לשנות שדה אחד ב־`index.html` שיובא באישור או בתצוגה מקדימה שמורה בשיחה, להשאיר שדה שני כפי שהוא, ללחוץ פעם אחת ולדווח על התוצאה המספרית. ציינו מזהי שדות או תוויות מדויקות במירכאות. הפעולה רצה בעותק מבודד של הדף. [בדיקת הקבלה](docs/validation/local-page-auto-2026-12-11.md)

דרישות ההיסק לפי שלב מוגדרות ב־`orchestration/model_requirements.py`. גילוי המלאי, דירוג והקצאה נמצאים ב־`models/gateway.py` וב־`models/resources.py`. הלוח **תהליך החשיבה** מציג אסטרטגיה, מודלים שהשיבו בפועל, סיבת ניסיון חוזר וטוקנים מדודים או מוערכים. [מדידת חמש רמות ההעמקה](docs/validation/automatic-model-routing-2026-12-10.md) · [אימות ההתאוששות ב־Relay Next](docs/validation/adaptive-recovery-2026-12-10.md) · [אבחון התאוששות בנייה ומאגרים](docs/validation/relay-execution-recovery-2026-12-10.md) · [ייצוב בדיקות אינטראקטיביות](docs/validation/relay-execution-stability-2026-12-10.md)

<a id="examples"></a><a id="what-you-can-do"></a><a id="engineering"></a><a id="models"></a><a id="api"></a>

## מה אפשר לעשות בשיחה

ב־Auto אפשר לחשב ביטוי כמו `(14 + 5) × 3^2 − 8` ולקבל `163`. אפשר גם לכתוב ״כמה זה 20 כפול 80 בחזקת 10?״ ואז ״תראה לי את החישוב״. Relay מחשב מחדש מהביטוי המקורי ובודק כל שלב. [דוגמה בצ׳אט](docs/screenshots/relay-math-he.png)

אפשר לתאר רצף פעולות, למשל ״התחל עם 5, הוסף 3 ואז הכפל את התוצאה ב־2״, ולבקש ״תסביר״. בשאלות מילוליות שבהן מודל מקומי מציע ביטוי, Relay מציג אותו ומסמן שנדרשת בדיקה של הפירוש גם כשהחשבון עצמו אומת. [דוגמה בעברית](docs/screenshots/relay-sequence-he.png)

[מנוע החשבון](orchestration/arithmetic.py) תומך בסוגריים, שברים, מספרים עשרוניים ובחזקות עם מעריך שלם, כולל שלילי. תוצאה שאינה שלמה מוצגת כשבר מדויק. החלוקה באפס מחזירה הסבר.

ב־Auto אפשר לחשב סכום, לתקן ערך בהודעה הבאה או להחיל כלל על תרגיל. כשיש ביטוי מלא וחד־משמעי שנתמך ב[חישוב המקומי](orchestration/conversation_math.py), התשובה מתקבלת בלי קריאה למודל. בניסוח חופשי המודל עשוי לטעות. בקשה לבנות מחשבון ממשיכה למסלול פיתוח.

**חיפוש ציבורי פועל אוטומטית בצ׳אט.** למשל, שאלו ב־Auto ״מה מזג האוויר היום בברלין?״. החיפוש המובנה מתחיל מיד, בלי מנהל ובלי בקשת אישור. אפשר לראות מאיזה אתר Relay קוראת, לעצור את החיפוש ולפתוח את [המקורות בתשובה](docs/screenshots/chat-sources-mobile-he.png). אי אפשר לבטל פניות שכבר נשלחו.

בחיפוש מורחב Relay יכולה להשתמש במילות מפתח ציבוריות ב־Bing ולבדוק את דפי המפרסמים. בשאלה על ההופעה הבאה של אמן ששמו נכתב בעברית, היא יכולה לבדוק גם את הלוחות של מבלים ו־Keepon. כשאין תאריך מתאים, זיהוי מדויק בוויקיפדיה ובוויקינתונים יכול להוביל ללוח האמן ב־Songkick גם אם השם נכתב בשפה אחרת. תשובה עם תאריך מציינת את המועד העתידי המוקדם ביותר שנמצא בלוח המצוטט. אם הלוח מציין במפורש שאין בו תאריכים קרובים, התשובה מוגבלת לאותו לוח. [הגדרות החיפוש והמידע שנשלח](docs/INTEGRATIONS.md#web-and-cited-research)

כדי להימנע מחיפוש, כתבו ״בלי אינטרנט״. ״מעכשיו אל תחפש ברשת״ חל גם על הודעות המשך. הגדרה מפורשת שכיבתה את החיפוש בפרויקט נשמרת. אם השאלה כוללת רקע אישי או כמה משפטים, שלחו את השאלה הציבורית בנפרד במשפט אחד של עד 360 תווים. לפתיחת קישור שהודבק יש הגדרה נפרדת. [דוגמה לקישור](docs/screenshots/relay-approval-he.png) · [דוגמה לספק מותאם](docs/screenshots/relay-approval-mobile-he.png) · [בדיקת Auto במק](docs/validation/relay-intent-local.md)

במשימת תיקון אפשר לציין אילו קבצים מותר לערוך, אילו קבצים יש לשמר ומתי להריץ את הבדיקות. לדוגמה, ״תקן במאגר את חישוב המחיר. שנה רק את pricing.py. הרץ את הבדיקות לפני התיקון ואחריו והשאר אותן ללא שינוי.״ ההרשאות הקיימות של הפרויקט קובעות אילו קבצים זמינים. תיקון מאומת שמחייב סקירה עדיין ממתין לאישור לפני החלה.

[מדיניות המיזוג לפיתוח פנימי](docs/CODEX_COMPARISON.md#internal-development-merges) מאפשרת לדחות הערכה פרטית עצמאית. בדיקות רגרסיה, אבטחה, אינטגרציה, אימות תוצרים ו־CI נשארות חובה בהתאם להיקף השינוי ולסיכון.

תוצאות הבדיקות והפערים הפתוחים מתועדים ב[דוח הייצוב](docs/validation/execution-qualification-2026-12-13.md). [נוהל ההערכה העצמאית](docs/CODEX_COMPARISON.md#independent-operator-handoff) מיועד למעריך שמחזיק ביומן הסבבים המקורי.

| משימה | איך משתמשים בתוצאה |
| --- | --- |
| **שאלה או ניתוח** | בחרו מצב אוטומטי ואת רמת ההעמקה. שאלה פשוטה יכולה להיענות ישירות. למשימה מורכבת Relay יכולה לתכנן שלבים, להיעזר בכמה תפקידים ולבדוק את התשובה. פתחו את **תהליך החשיבה** כדי לראות אילו פעולות ובדיקות נרשמו. [מצבי העבודה](docs/ADAPTIVE_WORKFLOW.md) |
| **מחקר עם מקורות** | בקשו למשל ״מה השתנה בגרסה האחרונה של פייתון?״. בשאלה ציבורית קצרה החיפוש המובנה פועל ישירות. ספק שהוגדר בנפרד כפוף להרשאות הפרויקט. פתחו **מקורות** בסוף התשובה כדי לקרוא את הקטע שעליו נשענת כל הפניה. הדוח נשמר בספריית הפרויקט. [הרשאות, ספקים ומכסות](docs/INTEGRATIONS.md#web-and-cited-research) |
| **עבודה עם ידע קיים** | שמרו מסמכים והערות בפרויקט ובקשו לאתר פרט מתוכם. אפשר לחזור לרשומת המקור, לבדוק את הגרסה ולברר סתירה בין רשומות. [ידע ואחזור](docs/KNOWLEDGE.md) |
| **React ו־TypeScript** | בקשו ב־Auto אפליקציית React עם Vite. במסלול החדש אפשר לבנות רכיבים, לבדוק אינטראקציות בדפדפן ולהמשיך מאותה גרסה. נדרשים Broker מעודכן ותמונת הרצה חדשה עם תלויות נעולות. [פרויקטים נתמכים](docs/DEVELOPMENT_ENVIRONMENTS.md#react-with-vite-and-typescript) · [מצב האימות](docs/validation/react-vite-2026-12-13.md) |
| **פיתוח ובדיקת תוצר** | במצב אוטומטי בקשו אתר, משחק, אפליקציה או כלי תוכנה בשפה רגילה. ב־Relay עם מודל מקומי ו־Broker מוגדר, אפשר לעקוב אחרי הבנייה והבדיקות, לקרוא את קובצי הגרסה ולהוריד ZIP מתוך השיחה. לתוצר סטטי יש גם תצוגה מקדימה. בקשו שינויים באותה שיחה כדי להמשיך מהגרסה שנבדקה. תיקון במאגר או גרסה ליישום מנוהל יכולים לדרוש אישור לפני אימוץ. [הגדרת הביצוע](docs/ENGINEERING.md) · [עבודה עם מאגרים](docs/REPOSITORY_ENGINEERING.md) |

![חלונית המקורות בעברית מציגה את שם המפרסם ואת קטעי הטקסט שצוטטו](docs/screenshots/chat-sources-he.png)

[תצוגת מקורות בנייד](docs/screenshots/chat-sources-mobile-he.png) · [מדריך מפעיל בעברית ודוגמאות API](docs/OPERATOR_GUIDE_HE.md) · [משימות מתוזמנות](docs/AUTOMATIONS.md) · [מיומנויות לפי פרויקט](docs/PROJECT_SKILLS.md)

<a id="architecture"></a>

בעת תקלה, **דוח שגיאה לקודקס** מציג את הפעולה, מבנה הבקשה, מה שהשרת אישר ושלב הריצה האחרון שתועד. בפתיחה מחדש של ריצה, הדוח מציג גם את קבלת השליחה המקורית אם היא תועדה. אפשר לצרף בנפרד את נוסח ההודעה או השגיאה המקורית ולבדוק את הטקסט לפני ההעתקה. [תיעוד האבחון](ARCHITECTURE.md)

## איך בקשה עוברת במערכת

אפשר לבקש ב־Auto תיקון בקובץ קיים ולציין מה לשמור. לדוגמה, ״תקן את העיגול בקובץ invoice.py. אל תשנה את הבדיקות.״ Relay בודקת שהקובץ שייך לפרויקט ושה־Broker מאפשר לערוך אותו. בקשת הסבר נשארת בשיחה. אם מבקשים להמתין לאישור, העריכה נעצרת. אחרי אימות אפשר לעיין בשינוי המוצע לפני אימוץ.

בקובץ Python עם פונקציה אחת אפשר לבקש לשמור גם על החתימה. אם Relay מזהה הגבלה כזאת, ה־Broker בודק שכל מה שמחוץ לגוף הפונקציה נשאר זהה. כשאי אפשר לקבוע באיזו פונקציה מדובר, העריכה נעצרת. כשמבקשים במפורש גוף פונקציה ללא ייבואים, הבדיקה מחמירה וחלה על המודול כולו. גם ייבוא שכבר קיים עלול לעצור את התיקון.

בקשה ישירה לבנות או לעדכן פרויקט ולמסור ZIP עלולה לכלול הוראות סותרות. כש־Auto מזהה סתירה כזו, היא מבקשת הבהרה לפני יצירת התוצר. בקשת הסבר על מסירת ZIP עדיין יכולה לקבל תשובה בשיחה.

כשמבקשים לעדכן אתר שנמסר באותה שיחה, Relay בודקת את השינוי ומריצה שוב את בדיקות הגרסה הקודמת. אם תוכנית הבדיקות סותרת את עצמה, המודל יכול לתקן אותה בתוך התקציב שנשאר. ב[ניסוי המקומי](docs/validation/relay-adaptive-mac-2026-12-16.md) נבדקו גם תוצרים שהורדו מהצ׳אט. רמז המבוסס על בדיקה מוצלחת משיחה קודמת באותו פרויקט לא הראה שיפור עקבי ונשאר מחוץ לצ׳אט.

בפרויקט עם [מדיניות מאושרת](docs/RUNTIME_POLICY.md) אפשר לבחור משפחת משימות ושפה באפשרויות השיחה. נדרש אישור נפרד לכל מסלול, Auto בעומק ״מעמיק״ או Dynamic בעומק ״בינוני״. ב־Auto הבחירה חלה רק על בקשה שכבר נותבה לתהליך עבודה דינמי ומתאפסת לאחר השליחה. בלי בחירה מפורשת התכנון הרגיל נשמר. [תוצאות הניסויים במק ומגבלותיהן](docs/validation/relay-adaptive-mac-2026-12-16.md)

במצב Auto אפשר להתחיל עבודת פיתוח גם כשהתוכנית חלקית. המודל יכול לקרוא מקטעי קוד, לחפש בפרויקט, לעדכן טיוטה ולקבל פלט מתהליך או מדפדפן מבודד. הפעולות מוצגות בפירוט הריצה. אם גם אחרי שינוי קוד אותה בדיקה נכשלת ללא התקדמות, או שתיקון פגע בהתנהגות שכבר עבדה, Relay יכולה לחזור לטיוטה הטובה ביותר ולנסות דרך אחרת בתקציב שנותר. מסירה מחייבת מעבר של הבדיקות המקוריות. [אופן העבודה והמגבלות](docs/ENGINEERING.md#adaptive-drafts) · [תוצאות ניסויי Auto](docs/validation/general-execution-2026-12-14.md)

הדפדפן שולח את ההודעה לשרת FastAPI. השרת מזהה את המשתמש והפרויקט, שומר את השיחה ב־SQLite ובוחר מסלול לפי הבקשה, מצב העבודה והתקציב. במצב שיחה אוטומטי, בקשות שהכללים אינם מזהים יכולות לעבור סיווג סמנטי בידי מודל מקומי. המסלול יכול להחזיר תוצאה מחושבת, לפנות למודל דרך שער המודלים או לבקש פעולה מכלי רשום. הרשאות הפרויקט קובעות אילו כלים ומקורות זמינים. אירועי הביצוע והתשובה חוזרים לשיחה ונשמרים לעיון בהיסטוריה. [ארכיטקטורה](ARCHITECTURE.md) · [גבולות הרשאה ואמון](SECURITY.md)

ידע משותף יכול להישאר ב־PostgreSQL הקיים. מפעיל מורשה מגדיר חיבור קריאה ורשימת פרויקטים. השרת קורא רשומות ידע מאומתות רק בבקשות מתאימות, ושומר את השיחות ואת תורי העבודה ב־SQLite המקומי. [הגדרות גישה](docs/SINGLE_MACHINE.md#existing-shared-database)

בבקשות בנייה או תיקון, השיחה מציגה את מסלול הפיתוח ואת סביבת העבודה. אם סביבת הביצוע חסרה, הטיוטה נשארת זמינה וההודעה מסבירה מה נדרש. במסירת אתר מופיעים התצוגה המקדימה וה־ZIP לאחר בדיקה. תיקון ריפו שנבדק מציע מועמד לאימוץ בהרשאה המתאימה. [תצוגה מקדימה מבדיקת דפדפן בנייד](docs/screenshots/software-delivery-preview-he.png) · [אימות מקומי עם Ollama](TESTING.md#software-delivery-and-follow-up-through-auto)

בקשה לאישור קבלה בלבד נשארת בשיחה גם אם כבר יש פרויקט פתוח. במשימת מאגר מצומצמת, מודל מקומי שתומך בכלים יכול להתחיל בקריאת קוד מיד אחרי בדיקת סביבת העבודה. בבניית אתר עם קובצי מקור מוגדרים, Relay מנסה תחילה לקבוע מה ייבדק. אם התוכנית חלקית, אפשר להמשיך בטיוטה מבודדת. מעבר לבדיקה אינו אישור למסירה.

בבניית אתר סטטי מתבנית, [engineering.py](orchestration/engineering.py) בוחר את המחולל ושומר את המזהה שלו לחידוש העבודה. כל מחולל מגדיר את התוכן והפעולות לבדיקה. [browser_static.py](orchestration/browser_static.py) מרכיב את מסמך ה־HTML ומקשר או מטמיע את ה־CSS וה־JavaScript לפי רשימת הקבצים המבוקשת.

כשבקשת בנייה כוללת שמירת נתונים אחרי רענון, בדיקת הדפדפן יכולה לשמור ערך לדוגמה, לטעון מחדש את העמוד ולוודא שאותו ערך נשאר לפני שממשיכים לפעולות כמו ניקוי הרשימה. כללי הבדיקה נמצאים ב־[browser_persistence.py](orchestration/browser_persistence.py).

<a id="continuous-learning"></a><a id="automation"></a>

## מה Relay לומדת ואיך בודקים את זה

המעבדה בודקת אם שינוי **בדרך ביצוע המשימה** משפר תוצאות. היא מריצה גרסת בסיס ומועמד על אותן משימות, מודדת איכות וצריכת משאבים ושומרת גם ניסויים שנכשלו. במרכז הבקרה אפשר לפתוח את הראיות ולהשוות הרצות שתנאיהן תואמים. להקצאת מכסה היכנסו עם מפתח מנהל דרך **הגדרות ← כניסה עם מפתח**. פתחו את **מעבדה ← למידה ברקע**, בחרו את הפרויקט ועקבו אחרי הסיבה להמתנה ומספר יחידות הניסוי שהושלמו. [למידה רציפה](docs/CONTINUOUS_LEARNING.md) · [צילום מסך של הלמידה בנייד](docs/screenshots/local-learning-mobile-he.png) · [מדדים ומרכז הבקרה](docs/VISUAL_INTELLIGENCE.md)


<a id="repository-map"></a><a id="reference"></a><a id="checks"></a>

## מפת הקוד ובדיקות

| תחום | איפה להתחיל |
| --- | --- |
| הפעלה ותצורה | [הפעלה ב־macOS](scripts/start) · [מחזור חיי השרת](scripts/local_runtime.py) · [Compose על המק](scripts/compose_setup.py) |
| בחירת הקשר | [סינון שיחות לפני תכנון ותשובה](orchestration/adaptive.py) · [קטעים רלוונטיים](memory/passages.py) · [זיכרון פרויקט והרשאות](memory/service.py) |
| ממשק, שיחה ומקורות | [ממשק השיחה](frontend/conversations.js) · [תצוגת המקורות](frontend/chat-sources.js) · [API לשיחות](backend/conversations.py) · [אחסון שיחות](memory/conversations.py) |
| סביבת פיתוח ותוצרים | [ניווט וכלי הפרויקט](docs/UNIFIED_FRONTEND.md) · [פעולות בסביבת הפיתוח](frontend/development.js) · [פרופיל React/Vite](execution/web_builds.py) · [כפתורים ובדיקות דפדפן](orchestration/browser_control_binding.py) · [מצב אימות](frontend/delivery-state.js) · [תצוגה והורדה](frontend/engineering.js) |
| בחירת מסלול, מודלים ואימות | [ניתוב תוכנה](backend/strategy_routing.py) · [תכנון אדפטיבי](orchestration/adaptive.py) · [שער המודלים](models/gateway.py) |
| עריכת מאגר קיים | [מטרת הבקשה והגבלות](orchestration/delivery_intent.py) · [כשירות קובצי המקור](execution/repository_edits.py) · [גבולות שינוי בפונקציה](execution/function_scope.py) · [אימות במתווך](execution/repository_checks.py) · [לולאת תיקון](orchestration/repository_agent.py) |
| המשך פרויקט ובדיקת תוצר | [החלטות עריכה](orchestration/engineering_actions.py) · [ייבואים בטיוטת React](orchestration/draft_imports.py) · [בחירת גרסה לתיקון](orchestration/candidate_loop.py) · [תכנון בדיקות מצב](orchestration/browser_state_checks.py) · [בדיקת תיבות סימון בדפדפן](execution/browser_driver.py) · [בדיקת עומס מחודשת](models/thermal_recovery.py) |
| ניסוי ושימוש במדיניות | [למידה מקומית](docs/CONTINUOUS_LEARNING.md) · [איתותים ללא תוכן השיחה](memory/task_observations.py) · [ניסוי בחירת מודל](lab/model_study.py) · [בדיקה על משימות חדשות](lab/model_retest.py) · [תחום האישור](lab/learning/policies.py) · [בחירת מדיניות](backend/runtime_policy.py) · [אפשרויות הצ׳אט](frontend/chat-strategy.js) |
| ביצוע תוכנה ומסירה | [מתזמן השיחות](backend/conversation_runs.py) · [מנוע הפעולות](orchestration/action_engine.py) · [פעולות בניית מקור](orchestration/source_actions.py) · [גרסאות מאומתות](execution/engineering_revisions.py) |
| חקירה ותיקון של טיוטה | [בחירת פעולה ושמירת התקדמות](orchestration/engineering_actions.py) · [תצפיות בסביבה מבודדת](execution/engineering_explore.py) · [אימות חוזר](orchestration/candidate_loop.py) |
| כלים, מחקר ופיתוח | [רישום כלים](tools/registry.py) · [ניתוב חיפוש בצ׳אט](backend/chat_research.py) · [בדיקת היקף החיפוש](integrations/service.py) · [שמירת תוצאה בשיחה](memory/conversation_research.py) · [איסוף וייחוס מקורות](integrations/research.py) · [סביבת ביצוע](execution/) |
| חיפוש ציבורי מורחב | [בחירת מילות חיפוש ולוחות](integrations/public_discovery.py) · [סינון קישורים מ־Bing](integrations/web_index.py) · [אימות מועדי הופעות](integrations/event_evidence.py) · [זיהוי אמן](integrations/artist_directory.py) |
| תורים, למידה ומשאבים | [קיבולת תורים](orchestration/capacity.py) · [בקרת משאבי מודלים](models/resources.py) · [מעבדה](lab/) · [אישור מדיניות](docs/RUNTIME_POLICY.md) |
| בדיקות וראיות | [הרצה מלאה ובדיקת הכיסוי](docs/validation/full-validation.md) · [למידה אוטומטית מזמני CI](docs/validation/full-validation.md#continuous-timing-updates) · [בחירה לפי השינוי](scripts/regression/planner.py) · [הרצה והרחבה](scripts/regression/engine.py) · [חבילות הבדיקה](tests/) · [מסלולי CI](.github/workflows/checks.yml) · [דוחות אימות](docs/validation/) |
| השוואת ביצוע ב־Auto | [משימות פיתוח](scripts/fixtures/execution_pilot.py) · [מדידת פעולות](scripts/execution_observations.py) · [הרצה](scripts/execution_pilot.py) · [בדיקות המשך](scripts/fixtures/execution_reliability.py) · [תוצאות ומגבלות](docs/validation/execution-qualification-2026-12-13.md) |

במהלך פיתוח, `.venv/bin/python -m scripts.test_offline` בוחר בדיקות לפי ההבדל מול HEAD, כולל קבצים חדשים. כדי לבחון ענף שלם השתמשו ב־`run --base origin/main` אחרי עדכון הענף המרוחק. `plan` מסביר את הבחירה ו־`watch` מאפשר בדיקה חוזרת באותו תהליך. לפני קומיט עדיין נדרשת הרצה מלאה. [פקודות ומדיניות](TESTING.md#adaptive-development-checks) · [מדידות ומגבלות](docs/validation/adaptive-regression-engine.md)

לאחר ההתקנה אפשר להריץ את בדיקות היחידה על המק. להרצה מלאה במק עם Docker ותמונת בדיקות מקומית מתאימה, השתמשו ב־`./scripts/test_offline_linux IMAGE --with-postgres`. הרצה ישירה של כל הבדיקות ב־macOS תיכשל בבדיקות שדורשות יכולות של ליבת Linux. Linux משמש ל־CI ולבדיקות בידוד OCI. למסלול האינטגרציה המלא ב־Linux, התקינו את התלויות עם `RELAY_LINUX_VALIDATION=1 ./scripts/setup --with-postgres` ואת כלי PostgreSQL לפי מדריך הבדיקות. לאחר ההתקנה, `.venv/bin/python -m scripts.test_offline integration --with-postgres` מפעיל מסד זמני ומסיר אותו בסיום. [דרישות ופקודות לכל מסלול](TESTING.md#offline-regression)

```sh
.venv/bin/python -m scripts.test_offline unit
.venv/bin/python -m scripts.test_offline integration --with-postgres
```

<a id="roadmap"></a>

**ראיות מגרסאות קודמות.** בדיקות הדפדפן והתעבורה משחזרות פעולות משתמש עם נתונים זמניים ותגובות מתוסרטות. במסירת אתר הן בודקות גם את התצוגה המקדימה ואת הקבצים שחולצו מה־ZIP. לשיחה מקומית יש דוח נפרד עם Ollama אמיתי. מסירת אתר עם המודל המקומי ובדיקת התוצר ב־Safari עדיין דורשות הרצה נפרדת. [דוח המעבר למחשב אחד](docs/validation/single-host.md) · [ראיות מסירת אתר](docs/validation/website-delivery-repair-2026-12-07.md) · [בדיקת מודל מקומי](docs/validation/single-machine-2026-12-06.md) · [סטטוס](STATUS.md) · [מפת דרך](ROADMAP.md) · [משימות פתוחות](TASKS.md)
