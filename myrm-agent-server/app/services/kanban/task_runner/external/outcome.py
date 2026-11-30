"""What a finished external agent run means for its task.

[INPUT]
- myrm_agent_harness.api::redact_sensitive_text (POS: 写入任务前的凭证脱敏)
- myrm_agent_harness.toolkits.kanban.types::TaskExecutionResult (POS: Kanban run result.)
- app.services.external_agents.delegation::NOT_INSTALLED_KIND, SIGN_IN_KINDS (POS: the failures only the user can cure)
- task_runner.external.fold::TurnFold (POS: what the turn amounted to)

[OUTPUT]
- UNANSWERED_REQUEST_BLOCK_REASON, SIGN_IN_NEEDED_BLOCK_REASON, UNAVAILABLE_BLOCK_REASON, DENIED_BLOCK_REASON, REPOS_NOT_OPENED_BLOCK_REASON: written to a task held for the user
- blocked_for_user: a result that holds the task for the user with one of those reasons
- external_outcome: the result of a turn that ran

[POS]
Interprets the end of one external agent turn. The completion gate of the agent worker does not apply: the agent has no
``kanban_complete`` to call, its closing words are the result. What only the user can cure (nobody answered a request,
the agent is not signed in or not installed, the policy refuses it, it cannot open the task's further repositories)
holds the task for the user, since a retry would stop at the same place; every other failure is a failure and goes
through the dispatcher's retry pipeline.
"""

from __future__ import annotations

from typing import Final

from myrm_agent_harness.api import redact_sensitive_text
from myrm_agent_harness.toolkits.kanban.types import BlockKind, TaskExecutionResult

from app.services.external_agents.delegation import NOT_INSTALLED_KIND, SIGN_IN_KINDS
from app.services.kanban.task_runner.external.fold import TurnFold

UNANSWERED_REQUEST_BLOCK_REASON: Final = (
    "The external agent asked for permission and nobody answered in time; run the task again when you can answer"
)
SIGN_IN_NEEDED_BLOCK_REASON: Final = (
    "The external agent needs you to sign in, but tasks run unattended; sign in from its settings, then continue"
)
UNAVAILABLE_BLOCK_REASON: Final = "The external agent isn't available here; check its settings, then continue"
DENIED_BLOCK_REASON: Final = (
    "The security policy doesn't let tasks use this external agent; allow it in the security policy, then continue"
)
REPOS_NOT_OPENED_BLOCK_REASON: Final = (
    "The external agent can't open this task's other repositories; choose another agent, then continue"
)

# A failure message is stored on the task and shown on its card, and a CLI may echo what it was given.
_MAX_ERROR_CHARS = 1_000


def blocked_for_user(reason: str) -> TaskExecutionResult:
    return TaskExecutionResult.blocked(reason, block_kind=BlockKind.HUMAN)


def external_outcome(fold: TurnFold, *, unanswered: bool, spans_repos: bool = False) -> TaskExecutionResult:
    """The result of a turn: an error outranks a request nobody answered, and both outrank a cancelled stream.

    A turn that finished in the main folder alone, for a task that spans further repositories, did not do the task.
    """
    error = fold.error
    if error is not None:
        if error.kind in SIGN_IN_KINDS:
            return blocked_for_user(SIGN_IN_NEEDED_BLOCK_REASON)
        if error.kind == NOT_INSTALLED_KIND:
            return blocked_for_user(UNAVAILABLE_BLOCK_REASON)
        return TaskExecutionResult.failure(redact_sensitive_text(error.message)[:_MAX_ERROR_CHARS])
    if unanswered:
        return blocked_for_user(UNANSWERED_REQUEST_BLOCK_REASON)
    if fold.cancelled:
        return TaskExecutionResult.failure("The external agent run was cancelled")
    if spans_repos and fold.roots_withheld:
        return blocked_for_user(REPOS_NOT_OPENED_BLOCK_REASON)
    summary = fold.summary
    if not summary:
        return TaskExecutionResult.failure("The external agent returned no answer")
    return TaskExecutionResult.success(summary)
