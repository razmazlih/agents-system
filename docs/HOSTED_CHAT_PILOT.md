# Hosted chat pilot

First frontend review checkpoint. It deliberately does not mount into a normal
hosted project. The invitation to enable it requires a **server-confirmed,
disposable project with synthetic data**. The authenticated session must report
`features.hosted_chat_pilot = {project_id, synthetic_only:true}` for the current
member and project, with its normal submit grant. A URL input, client-side allowlist
supplied by a user, or a hidden task ID is not isolation. Do not describe the
chat as private: the existing API exposes task results to authorized project
members.

The component takes an existing, authenticated coordinator transport and a
trusted isolated project selection. It submits only a pinned Prompt with one
attempt and reads only the exact task created by this tab. The next turn refers
to the last verified result by dependency ID, and explicitly includes that
context after consent. Lost submission responses can be retried only with
the same request key and unchanged body; polling never submits. If a result
does not match the pinned computer and local model receipt, the interface
does not display it as a successful answer. Leaving the scope aborts polling
and clears the displayed transcript; an already submitted coordinator task
is not erased.

The coordinator exposes the flag only with both explicit local-development and
pilot opt-ins, a loopback database, and a submit-capable member of
`relay-chat-pilot`. Vercel sessions cannot receive the flag. Use disposable
credentials and synthetic data. The frontend checks below use simulated
responses. To exercise two linked turns with a disposable worker and a real
local model, manually run **Relay isolated hosted-chat model proof** on `main`.

```sh
node --test tests/hosted-chat-pilot-state.test.mjs
# With Playwright available in NODE_PATH and an installed Chromium:
RELAY_PILOT_CHROMIUM=/path/to/chromium node tests/browser/hosted-chat-pilot.cjs
```
