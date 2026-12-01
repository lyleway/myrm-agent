"""The pure rules of approval authority: when the chat counts as a group, and what a group's answer can save."""

from __future__ import annotations

import pytest

from app.channels.routing.commands import ApprovalDecision, DenyWithReason
from app.channels.routing.commands.router_commands.approval_policy import is_group_chat, without_standing_grant
from app.channels.types import InboundMessage
from tests.support.pending_approvals import asked_in


def _answer(*, group: bool) -> InboundMessage:
    return InboundMessage(channel="telegram", sender_id="alice", content="/approve", chat_id="c1", is_group=group)


@pytest.mark.parametrize(
    ("answer_says_group", "request_says_group", "is_group"),
    [
        pytest.param(False, False, False, id="neither"),
        pytest.param(True, False, True, id="answer"),
        pytest.param(False, True, True, id="request"),
        pytest.param(True, True, True, id="both"),
    ],
)
def test_the_chat_counts_as_a_group_when_the_request_or_the_answer_says_so(
    answer_says_group: bool, request_says_group: bool, is_group: bool
) -> None:
    """A flag is only evidence when it says group: a channel that cannot tell what chat an event came from says direct."""
    asked = asked_in(is_group=request_says_group)

    assert is_group_chat(_answer(group=answer_says_group), asked) is is_group


@pytest.mark.parametrize("group", [True, False])
def test_a_chat_that_waits_on_no_request_counts_as_the_answer_says(group: bool) -> None:
    assert is_group_chat(_answer(group=group), None) is group


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        pytest.param("allow_always", "allow_once", id="always"),
        pytest.param("allow_once", "allow_once", id="once"),
        pytest.param("deny", "deny", id="deny"),
    ],
)
def test_only_an_always_answer_loses_its_standing(decision: ApprovalDecision, expected: ApprovalDecision) -> None:
    assert without_standing_grant(decision) == expected


def test_a_batch_loses_the_standing_of_its_always_items_only() -> None:
    batch: list[ApprovalDecision] = ["allow_once", "allow_always", "deny", "allow_always"]

    assert without_standing_grant(batch) == ["allow_once", "allow_once", "deny", "allow_once"]
    assert batch[1] == "allow_always", "the answer as parsed is left as it was"


def test_a_denial_with_a_reason_is_left_as_it_is() -> None:
    denial = DenyWithReason(reason="not now")

    assert without_standing_grant(denial) is denial
