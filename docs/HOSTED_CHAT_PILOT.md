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

This draft recognizes the proposed server field but does not configure it, add an endpoint, create a database, or change any tool or model access.
Before activating it, confirm server-enforced isolation, wire the approved
test project, and independently grade two linked answers with real Worker
and model receipts. The checks below validate the frontend contract with
simulated responses only.

```sh
node --test tests/hosted-chat-pilot-state.test.mjs
# With Playwright available in NODE_PATH and an installed Chromium:
RELAY_PILOT_CHROMIUM=/path/to/chromium node tests/browser/hosted-chat-pilot.cjs
```
