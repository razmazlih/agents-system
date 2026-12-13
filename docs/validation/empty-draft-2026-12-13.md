# Empty draft recovery · 2026-12-13

The report omitted a revision. The clean checkout at bc8136a included two recovery commits above origin/main 250f662. Seven runtime files matched that checkout by SHA-256 across the conversation UI, both conversation handlers, engineering orchestration, action validator, action journal and gateway. This comparison covers the running app only.

The server logged an accepted send and a successful read of the failed run. The stored request matched the send identifier. The GET log did not independently identify the run. The incremental build checkpoint had no source files, draft files or admitted actions. Two local gemma3:4b implementation calls each returned 25 tokens. The first rejection and terminal diagnostic identify an unlisted read. The model's exact paths and rationale are unknown.

The previous prompt led with read even on an empty inventory. The second proposal hit the same rejection category at unchanged revision and coverage. No candidate reached verification. The fix changes action guidance in the shared work loop and constrains the local Ollama correction for empty drafts. It preserves read scope, budget, cycle detection and verification.

A disposable operator chat with synthetic CLI requirements reproduced verification_failed at implementation attempt 2 before the change. The corrected API replay and the valid-first-action control used injected model and command responses. Both required a failed check followed by a verified revision and matched the delivered source digest. A separate test checks schema lifetime, routing feedback and absence of unauthorized probes.

A local Gemma probe seeded the invalid read and used a simulated exploration broker. Exploratory trials encountered repeated source and an invalid path. After removing the placeholder path from the empty-tree instructions, the open-ended probe wrote and submitted a draft but failed during check design. This gives no evidence of a working application for the original request.

The final offline unit and integration suite passed 1,694 tests on Linux with temporary PostgreSQL 17 and networking disabled. The focused suite passed 146 tests. Chrome 158 passed the chat flow, including a synthetic failed-run report and lost-response receipt recovery. Safari was not exercised. An earlier test image lacked ssh-keygen. Direct macOS execution had 11 failures and 14 errors including Linux-only isolation and missing psycopg.
