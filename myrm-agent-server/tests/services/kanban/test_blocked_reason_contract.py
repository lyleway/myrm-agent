"""Contract: shared/config/kanban_blocked_reasons.json holds exactly the blocked reasons the server owns and translates for users.

[INPUT]
- shared/config/kanban_blocked_reasons.json (POS: the sentences the frontend matches against, read here only)
- app.services.kanban.task_runner.worktree.landing_gate::PARENT_MERGE_FAILED_REASON (POS: written to a dependent held by a failed parent merge)
- app.services.kanban.task_runner.runner::_USAGE_LIMIT_BLOCK_REASON (POS: written to a task waiting for the provider's usage limit to reset)
- app.services.kanban.task_runner.outcomes::APPROVAL_NEEDED_BLOCK_REASON, PERSON_APPROVAL_NEEDED_BLOCK_REASON, TAKEOVER_NEEDED_BLOCK_REASON (POS: written to a task whose run stopped on an approval, a step only the user may approve, or a browser step nobody can give)
- app.services.kanban.task_runner.external.outcome::UNANSWERED_REQUEST_BLOCK_REASON, SIGN_IN_NEEDED_BLOCK_REASON, UNAVAILABLE_BLOCK_REASON, DENIED_BLOCK_REASON, REPOS_NOT_OPENED_BLOCK_REASON (POS: written to a task whose external agent asked and nobody answered, is not signed in, is not available, is refused by the policy, or cannot open the task's other repositories)
- app.services.kanban.task_runner.worktree.workdir_gate::WORKDIR_TOO_BROAD_REASON (POS: written to a task whose working folder is too broad)
- app.services.batch_directory._helpers::_BATCH_PAUSE_BLOCK_REASON (POS: written to a task frozen with its batch; also the marker the batch resume filters on)

[OUTPUT]
Fails when a server constant and the shared file differ, which would silently show the raw text to users.

[POS]
tests/services/kanban/test_blocked_reason_contract.py
"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.batch_directory._helpers import _BATCH_PAUSE_BLOCK_REASON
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
from app.services.kanban.task_runner.runner import _USAGE_LIMIT_BLOCK_REASON
from app.services.kanban.task_runner.worktree.landing_gate import PARENT_MERGE_FAILED_REASON
from app.services.kanban.task_runner.worktree.workdir_gate import WORKDIR_TOO_BROAD_REASON

_REASONS_PATH = Path(__file__).resolve().parents[4] / "shared" / "config" / "kanban_blocked_reasons.json"


def test_the_shared_file_lists_exactly_the_reasons_the_server_owns() -> None:
    assert json.loads(_REASONS_PATH.read_text(encoding="utf-8")) == {
        "parentMergeFailed": PARENT_MERGE_FAILED_REASON,
        "usageLimit": _USAGE_LIMIT_BLOCK_REASON,
        "batchPause": _BATCH_PAUSE_BLOCK_REASON,
        "workdirTooBroad": WORKDIR_TOO_BROAD_REASON,
        "approvalNeeded": APPROVAL_NEEDED_BLOCK_REASON,
        "personApprovalNeeded": PERSON_APPROVAL_NEEDED_BLOCK_REASON,
        "takeoverNeeded": TAKEOVER_NEEDED_BLOCK_REASON,
        "externalAgentUnanswered": UNANSWERED_REQUEST_BLOCK_REASON,
        "externalAgentSignInNeeded": SIGN_IN_NEEDED_BLOCK_REASON,
        "externalAgentUnavailable": UNAVAILABLE_BLOCK_REASON,
        "externalAgentDenied": DENIED_BLOCK_REASON,
        "externalAgentReposNotOpened": REPOS_NOT_OPENED_BLOCK_REASON,
    }
