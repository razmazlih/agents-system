# Local page action through Auto chat

Baseline `3cce1bf71905bc662b2ef77efcfd7e5ce630e8c2`, verified as the head of PR #39 before editing. A fresh signal-calibration fixture was used for both target paths. The preview case seeded a retained static revision and verified the actual Relay publication through authenticated link renewal and a sandboxed iframe response. Both cases then used the ordinary project conversation messages endpoint in Auto.

## Matched Mac result

| Turn | Baseline | Candidate |
| --- | --- | --- |
| Saved preview | Engineering inspect and verification, failed before dispatching a page interaction | Retained revision selected. Chromium observed signal `-17 → 122` and gain `9 → 9`. Chat answered `122`. |
| Approved import | Direct answer, no browser dispatch | Workspace selected. Same Chromium values and chat answer. |
| Expected `123` | Direct claimed it clicked once and saw `123` with no browser dispatch in the initial run | Failed verification. Chromium observed `122` and recorded `text_mismatch`. |
| Unspecified field | Stayed in chat | Asked which field to change. No browser dispatch. |
| Explanation | Stayed in chat | Stayed in chat with a real local model response. No browser action. |
| No approved page | Stayed in chat | Asked which approved page to use. The broker rejected the missing target before launching Chromium. |

The fixture adds 1000 to the result on a second click, so one click produces `122` and two produce `1122`. A separate control using the existing checker also verified click count `1`, accepted `122` and rejected `123`. The protected field is measured via its live control value in both successful Auto turns.

The runs used native Ollama with installed `gemma4:12b` at 8192 context on Apple Silicon, a disposable Relay server and Unix broker, and isolated Chromium in the installed Docker Desktop execution image. Real model calls were observed on the baseline and explanation path. Successful page actions are dispatched and answered deterministically using the Chromium receipt. The regular Relay chat was also exercised in a fresh Playwright Chromium session. It sent the request in Auto, displayed `122` in the assistant bubble and opened the run details without a page error.

The Mac offline suite ran 1345 tests on the candidate and 1337 on the baseline. Both had the same 11 failures, 13 errors and six skips. The focused regressions passed. The fixed evaluator and its thresholds are unchanged. Independent acceptance remains open.

## Reproduce with installed resources

```sh
python -m scripts.accept_local_page --control --socket /var/run/docker.sock
```

To exercise the baseline, use the same runner with the verified baseline checkout on Python's import path and pass `--baseline --control`. The runner uses disposable state and pins the existing model and image. It reports each check's observations and returns nonzero if an acceptance condition fails.

Add `--playwright-cli /path/to/playwright-cli` to also check the correction through the browser chat composer.
