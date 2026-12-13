# Staged browser sources · 2026-12-13

Following [the design rejection](proposal-recovery-2026-12-13.md), longer implementation responses exposed a separate output limit. Eligible new pages now use a bounded manifest and separate source calls. Incomplete output is discarded. Corrections can increase the allowance within budget or reconsider the dispatched model under routing policy. Existing projects retain their action path.

Earlier trials exposed event bubbling, competing save listeners, selectors inconsistent with generated markup and blocked native submission. Source generation now shares structural context across files. Browser scenarios can target generated leaf elements and check exact derived values across reloads.

## Autonomous run

The original request was submitted unchanged in its original conversation on Auto/Medium. The temporary local routing allowance was 32 GiB. Ollama used qwen3.8:27b for intent and qwen3.6:27b for implementation and checks. Relay generated HTML, JavaScript and CSS without manual edits. Five calls consumed 10,735 tokens in 111.474 seconds. The first candidate in this run passed scoped OCI Broker browser verification including reload and responsive checks. The downloaded ZIP matched its receipt and the extracted sources matched the draft.

Independent Chrome checks on both preview and extracted archive passed at 320, 390 and 1280 CSS pixels. They covered RTL layout, overflow, blank input, adding and saving by button and Enter, cancelling edits, toggling completion, counters, three filters, deletion, empty state and persistence across reloads. No script errors were observed. Storage is local to the browser origin. No physical phone was tested. The default routing allowance was restored and the app and preview rechecked.

## Regression evidence

Offline unit and integration suites passed 495 and 1,196 tests respectively. The final focused suite passed 362 tests including an additional repeated-inspection case. The mocked chat browser flow passed. Controlled transport tests exercised truncated responses including parseable partial output and exhausted budgets. The successful local run did not truncate, so it demonstrates prevention on one request. Real-model recovery after a cutoff remains a separate validation target.
