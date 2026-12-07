"""Select a chat execution strategy. The broker independently authorizes the workspace."""

from orchestration.delivery_intent import delivery_intent


EXECUTION_MODES = frozenset({"application", "engineering", "repository"})


def select_strategy(message, latest_strategy):
    if message.mode not in EXECUTION_MODES and (message.mode != "auto" or message.replies):
        return message.mode, None
    intent = delivery_intent(message.prompt)
    if message.mode in EXECUTION_MODES:
        discussion = not message.prompt.strip() or intent.discussion
        return message.mode, "discussion_requested" if discussion else None
    if intent.mode != "auto":
        return intent.mode, None
    if intent.follows_project_work:
        previous = latest_strategy()
        # An unscoped software repair can continue repository work.
        if previous in EXECUTION_MODES and (previous == "repository" or not intent.repository_scope_needed):
            return previous, None
    if intent.repository_scope_needed:
        return "repository", "workspace_required"
    return "auto", None
