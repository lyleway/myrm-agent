"""What a finished external agent run means for its task: a result, a hold for the user, or a failure."""

from __future__ import annotations

import pytest
from myrm_agent_harness.toolkits.kanban.types import BlockKind, TaskExecutionOutcome, TaskExecutionResult

from app.services.kanban.task_runner.external.fold import TurnError, TurnFold
from app.services.kanban.task_runner.external.outcome import (
    REPOS_NOT_OPENED_BLOCK_REASON,
    SIGN_IN_NEEDED_BLOCK_REASON,
    UNANSWERED_REQUEST_BLOCK_REASON,
    UNAVAILABLE_BLOCK_REASON,
    external_outcome,
)

_API_KEY = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


def _said(text: str) -> TurnFold:
    fold = TurnFold()
    fold.add({"type": "message", "data": text})
    return fold


def _failed(message: str, kind: str | None = None) -> TurnFold:
    fold = TurnFold()
    fold.error = TurnError(message, kind)
    return fold


def _held_for_user(result: TaskExecutionResult, reason: str) -> None:
    assert result.outcome is TaskExecutionOutcome.BLOCKED
    assert result.block_kind is BlockKind.HUMAN
    assert result.blocked_reason == reason


def test_the_closing_words_are_the_result() -> None:
    result = external_outcome(_said("Fixed the bug."), unanswered=False)

    assert result.is_success
    assert result.message == "Fixed the bug."


def test_a_turn_that_said_nothing_fails() -> None:
    result = external_outcome(TurnFold(), unanswered=False)

    assert result.outcome is TaskExecutionOutcome.FAILURE
    assert result.message == "The external agent returned no answer"


@pytest.mark.parametrize("kind", ["auth_subscription", "auth_api_key"])
def test_an_agent_that_is_not_signed_in_holds_the_task_for_the_user(kind: str) -> None:
    _held_for_user(external_outcome(_failed("not signed in", kind), unanswered=False), SIGN_IN_NEEDED_BLOCK_REASON)


def test_an_agent_that_is_not_installed_holds_the_task_for_the_user() -> None:
    _held_for_user(external_outcome(_failed("no such file", "not_installed"), unanswered=False), UNAVAILABLE_BLOCK_REASON)


def test_a_request_nobody_answered_holds_the_task_for_the_user() -> None:
    _held_for_user(external_outcome(_said("partial work"), unanswered=True), UNANSWERED_REQUEST_BLOCK_REASON)


def test_a_cancelled_stream_on_a_request_nobody_answered_is_still_a_hold() -> None:
    fold = _said("partial work")
    fold.cancelled = True

    _held_for_user(external_outcome(fold, unanswered=True), UNANSWERED_REQUEST_BLOCK_REASON)


def test_an_error_outranks_a_request_nobody_answered() -> None:
    result = external_outcome(_failed("the CLI crashed"), unanswered=True)

    assert result.outcome is TaskExecutionOutcome.FAILURE
    assert result.message == "the CLI crashed"


@pytest.mark.parametrize("kind", [None, "timeout", "failed"])
def test_any_other_error_is_a_failure_the_dispatcher_may_retry(kind: str | None) -> None:
    result = external_outcome(_failed("it broke", kind), unanswered=False)

    assert result.outcome is TaskExecutionOutcome.FAILURE
    assert result.message == "it broke"


def test_a_cancelled_turn_is_a_failure() -> None:
    fold = _said("partial work")
    fold.cancelled = True

    result = external_outcome(fold, unanswered=False)

    assert result.outcome is TaskExecutionOutcome.FAILURE
    assert result.message == "The external agent run was cancelled"


def _withheld(text: str) -> TurnFold:
    fold = _said(text)
    fold.roots_withheld = True
    return fold


def test_a_turn_that_could_not_open_the_further_repositories_holds_a_task_that_spans_them_for_the_user() -> None:
    _held_for_user(
        external_outcome(_withheld("Fixed the API."), unanswered=False, spans_repos=True), REPOS_NOT_OPENED_BLOCK_REASON
    )


def test_a_task_of_one_repository_is_done_whatever_the_agent_could_open() -> None:
    result = external_outcome(_withheld("Fixed the API."), unanswered=False)

    assert result.is_success
    assert result.message == "Fixed the API."


def test_a_task_that_spans_repositories_is_done_when_the_agent_opened_them() -> None:
    assert external_outcome(_said("Fixed both."), unanswered=False, spans_repos=True).is_success


def test_an_error_a_request_nobody_answered_and_a_cancel_each_outrank_the_further_repositories() -> None:
    failed = _failed("the CLI crashed")
    failed.roots_withheld = True
    cancelled = _withheld("partial work")
    cancelled.cancelled = True

    assert external_outcome(failed, unanswered=False, spans_repos=True).outcome is TaskExecutionOutcome.FAILURE
    _held_for_user(
        external_outcome(_withheld("partial work"), unanswered=True, spans_repos=True), UNANSWERED_REQUEST_BLOCK_REASON
    )
    assert external_outcome(cancelled, unanswered=False, spans_repos=True).outcome is TaskExecutionOutcome.FAILURE


def test_the_failure_text_is_redacted_and_cut_before_it_is_stored_on_the_task() -> None:
    result = external_outcome(_failed(f"Invalid API key {_API_KEY} " + "x" * 5000), unanswered=False)

    assert _API_KEY not in result.message
    assert len(result.message) <= 1_000
