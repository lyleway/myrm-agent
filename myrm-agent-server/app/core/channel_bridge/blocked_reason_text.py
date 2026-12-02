"""A blocked task's reason, said in the language of the notice that carries it.

[INPUT]
- app.channels.i18n::channel_t (POS: Fluent catalogs; one message per sentence below, English text equal to the constant)
- app.services.kanban.task_runner.outcomes, .external.outcome, .worktree.landing_gate, .worktree.workdir_gate
  (POS: the modules that write these sentences into ``task.blocked_reason``)

[OUTPUT]
- blocked_reason_in: the reason in a locale; text the server did not write is returned unchanged

[POS]
Server business layer. A task row keeps the English sentence (the kanban page matches it and shows its own copy), so a
notice composed on the server translates it here. The set is the one of ``shared/config/kanban_blocked_reasons.json``
minus the two that never reach a notice: the usage-limit wait resumes by itself (``BlockKind.SCHEDULED`` gets no
notice) and the batch pause is a marker on tasks that name no chat. A reason the agent or the user typed is open text
in whatever language it was written, and stays as it is.
"""

from __future__ import annotations

from typing import Final

from app.channels.i18n import channel_t
from app.services.kanban.task_runner.external.outcome import (
    DENIED_BLOCK_REASON,
    REPOS_NOT_OPENED_BLOCK_REASON,
    SIGN_IN_NEEDED_BLOCK_REASON,
    UNANSWERED_REQUEST_BLOCK_REASON,
    UNAVAILABLE_BLOCK_REASON,
)
from app.services.kanban.task_runner.outcomes import (
    APPROVAL_NEEDED_BLOCK_REASON,
    PERSON_APPROVAL_NEEDED_BLOCK_REASON,
    TAKEOVER_NEEDED_BLOCK_REASON,
)
from app.services.kanban.task_runner.worktree.landing_gate import PARENT_MERGE_FAILED_REASON
from app.services.kanban.task_runner.worktree.workdir_gate import WORKDIR_TOO_BROAD_REASON

_CATALOG_KEYS: Final = {
    PARENT_MERGE_FAILED_REASON: "blocked_reason_parent_merge_failed",
    WORKDIR_TOO_BROAD_REASON: "blocked_reason_workdir_too_broad",
    APPROVAL_NEEDED_BLOCK_REASON: "blocked_reason_approval_needed",
    PERSON_APPROVAL_NEEDED_BLOCK_REASON: "blocked_reason_person_approval_needed",
    TAKEOVER_NEEDED_BLOCK_REASON: "blocked_reason_takeover_needed",
    UNANSWERED_REQUEST_BLOCK_REASON: "blocked_reason_external_agent_unanswered",
    SIGN_IN_NEEDED_BLOCK_REASON: "blocked_reason_external_agent_sign_in_needed",
    UNAVAILABLE_BLOCK_REASON: "blocked_reason_external_agent_unavailable",
    DENIED_BLOCK_REASON: "blocked_reason_external_agent_denied",
    REPOS_NOT_OPENED_BLOCK_REASON: "blocked_reason_external_agent_repos_not_opened",
}


def blocked_reason_in(locale: str, reason: str) -> str:
    """``reason`` as ``locale`` says it when it is one of the server's own sentences, else ``reason`` itself."""
    key = _CATALOG_KEYS.get(reason)
    return str(channel_t(locale, key)) if key else reason
