"""What an answer given in a group chat can leave behind: it approves this request once and saves nothing.

An always-answer (``/approve-always``, ``aa``, a reaction of ♾️ or ⭐, an ``aa`` in a batch) saves a standing approval
under the answering member's account, which every later request of that account then rides, in this group and outside
it. A group is a mixed-trust surface (other members' messages reach the agent as context), so only a direct chat may
save one; a group member's always-answer is taken as an allow-once answer, and the chat says so: on the approval card,
or as a reply when the channel has no card it can edit. Runs the real ``AgentRouter`` dispatch; the session gate only
records what it is asked to run, so ``submit`` shows the decision a run resumes with.
"""

from __future__ import annotations

import contextlib
import logging

import pytest

from app.channels.i18n import get_text
from app.channels.routing.router import AgentRouter
from app.channels.types import InboundMessage
from tests.support.pending_approvals import (
    CARD_ID,
    answer_from,
    reaction_from,
    route_answer,
    router_waiting_on,
    said_by,
)

_ROUTER_LOGGER = "app.channels.routing.router"
_ONCE = {"type": "approve"}
_SAVED = {"type": "approve", "extensions": {"allowAlways": True}}

# Every way a person can ask for a standing approval, as typed
_ALWAYS_TYPED = ["/approve-always", "/always", "!y", "1!", "aa", "永远允许", "总是允许", "一直允许"]
_ALWAYS_REACTIONS = ["\u267e\ufe0f", "\u2b50"]


def _decisions(router: AgentRouter) -> list[dict[str, object]]:
    """The decisions of the one run the answer resumed."""
    router._gate.submit.assert_called_once()
    resume_value = router._gate.submit.call_args.args[0].resume_value
    assert resume_value is not None
    return resume_value["decisions"]


def _always_answer(kind: str) -> InboundMessage:
    """A member of the group asking for a standing approval the way ``kind`` says: typed, in a batch or as a reaction."""
    if kind == "reaction":
        return reaction_from("alice", _ALWAYS_REACTIONS[0])
    return answer_from("alice", "/batch a,aa,d" if kind == "batch" else "aa")


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", _ALWAYS_TYPED)
async def test_an_always_answer_typed_in_a_group_approves_once(answer: str) -> None:
    router, _ = router_waiting_on(group=True)

    await route_answer(router, answer_from("alice", answer))

    assert _decisions(router) == [_ONCE]


@pytest.mark.asyncio
@pytest.mark.parametrize("emoji", _ALWAYS_REACTIONS)
async def test_an_always_reaction_in_a_group_approves_once(emoji: str) -> None:
    router, _ = router_waiting_on(group=True)

    await route_answer(router, reaction_from("alice", emoji))

    assert _decisions(router) == [_ONCE]


@pytest.mark.asyncio
async def test_a_batch_in_a_group_approves_its_always_items_once_and_keeps_the_rest() -> None:
    router, _ = router_waiting_on(group=True)

    await route_answer(router, answer_from("alice", "/batch a,aa,d"))

    decisions = _decisions(router)
    assert [d["type"] for d in decisions] == ["approve", "approve", "reject"]
    assert all("extensions" not in d for d in decisions)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", _ALWAYS_TYPED)
async def test_an_always_answer_typed_in_a_direct_chat_is_saved(answer: str) -> None:
    router, _ = router_waiting_on(group=False)

    await route_answer(router, answer_from("alice", answer, group=False))

    assert _decisions(router) == [_SAVED]


@pytest.mark.asyncio
@pytest.mark.parametrize("emoji", _ALWAYS_REACTIONS)
async def test_an_always_reaction_in_a_direct_chat_is_saved(emoji: str) -> None:
    router, _ = router_waiting_on(group=False)

    await route_answer(router, reaction_from("alice", emoji, group=False))

    assert _decisions(router) == [_SAVED]


@pytest.mark.asyncio
async def test_a_batch_in_a_direct_chat_saves_its_always_items() -> None:
    router, _ = router_waiting_on(group=False)

    await route_answer(router, answer_from("alice", "/batch a,aa,d", group=False))

    decisions = _decisions(router)
    assert [d["type"] for d in decisions] == ["approve", "approve", "reject"]
    assert decisions[1] == _SAVED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("asked_in_group", "answered_in_group"),
    [
        pytest.param(True, False, id="request-says-group"),
        pytest.param(False, True, id="answer-says-group"),
    ],
)
async def test_either_side_saying_group_is_enough_to_save_nothing(asked_in_group: bool, answered_in_group: bool) -> None:
    """A flag only counts as evidence when it says group: a channel that cannot tell reports a direct chat."""
    router, _ = router_waiting_on(group=asked_in_group)

    await route_answer(router, answer_from("alice", "aa", group=answered_in_group))

    assert _decisions(router) == [_ONCE]


@pytest.mark.asyncio
async def test_the_card_says_the_approval_was_not_saved_when_an_always_answer_came_from_a_group() -> None:
    router, bus = router_waiting_on(group=True)
    answer = answer_from("alice", "aa")

    await route_answer(router, answer)

    shown = bus.edit_channel_message.call_args.args[3]
    assert shown == f"{get_text(answer, 'approval_processing')}\n{get_text(answer, 'approval_always_group_note')}"
    assert bus.edit_channel_message.call_args.kwargs["user_id"] == "alice"  # the asker's card, edited as the asker


@pytest.mark.asyncio
async def test_the_card_of_a_batch_counts_what_was_approved_and_says_nothing_was_saved() -> None:
    router, bus = router_waiting_on(group=True)
    answer = answer_from("alice", "/batch a,aa,d")

    await route_answer(router, answer)

    shown = bus.edit_channel_message.call_args.args[3]
    assert shown == (
        f"{get_text(answer, 'approval_batch_processing', approve_count=2, reject_count=1)}\n"
        f"{get_text(answer, 'approval_always_group_note')}"
    )


@pytest.mark.asyncio
async def test_the_card_of_an_always_answer_in_a_direct_chat_says_it_is_saved() -> None:
    router, bus = router_waiting_on(group=False)
    answer = answer_from("alice", "aa", group=False)

    await route_answer(router, answer)

    assert bus.edit_channel_message.call_args.args[3] == get_text(answer, "approval_always_processing")


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["/approve", "/deny", "/deny not now"])
async def test_a_once_or_deny_answer_in_a_group_gets_no_note(text: str) -> None:
    router, bus = router_waiting_on(group=True)
    answer = answer_from("alice", text)

    await route_answer(router, answer)

    assert get_text(answer, "approval_always_group_note") not in bus.edit_channel_message.call_args.args[3]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["typed", "batch", "reaction"])
@pytest.mark.parametrize(
    ("card_message_id", "edit_applied", "replied"),
    [
        pytest.param("", False, True, id="no-card-id"),
        pytest.param(CARD_ID, False, True, id="edit-refused"),
        pytest.param(CARD_ID, True, False, id="card-carries-it"),
    ],
)
async def test_the_note_is_a_reply_only_when_the_card_cannot_carry_it(
    kind: str, card_message_id: str, edit_applied: bool, replied: bool
) -> None:
    router, bus = router_waiting_on(group=True, card_message_id=card_message_id)
    bus.edit_channel_message.return_value = edit_applied
    answer = _always_answer(kind)

    await route_answer(router, answer)

    assert all("extensions" not in d for d in _decisions(router))
    sent = [(call.args[0].content, call.args[0].reply_to_id) for call in bus.publish_outbound.call_args_list]
    assert sent == ([(get_text(answer, "approval_always_group_note"), answer.message_id)] if replied else [])


@pytest.mark.asyncio
async def test_a_note_the_chat_refuses_does_not_strand_the_run() -> None:
    """The run resumes before the note is sent, so a chat that refuses the reply cannot leave the run waiting."""
    router, bus = router_waiting_on(group=True, card_message_id="")
    bus.publish_outbound.side_effect = RuntimeError("chat unreachable")

    with contextlib.suppress(RuntimeError):
        await route_answer(router, answer_from("alice", "aa"))

    bus.publish_outbound.assert_awaited_once()
    assert _decisions(router) == [_ONCE]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("group", "text"),
    [
        pytest.param(True, "/approve", id="group-once"),
        pytest.param(True, "/deny", id="group-deny"),
        pytest.param(False, "aa", id="direct-always"),
    ],
)
async def test_an_answer_that_downgrades_nothing_sends_no_note_even_without_a_card(group: bool, text: str) -> None:
    router, bus = router_waiting_on(group=group, card_message_id="")

    await route_answer(router, answer_from("alice", text, group=group))

    assert said_by(bus) == []


@pytest.mark.asyncio
async def test_a_group_always_answer_is_logged_as_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    router, _ = router_waiting_on(group=True)

    with caplog.at_level(logging.WARNING, logger=_ROUTER_LOGGER):
        await route_answer(router, answer_from("alice", "aa"))

    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "Always-answer from a group chat approved once: sender=alice channel=telegram chat=c1"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("group", "text"),
    [pytest.param(True, "/approve", id="group-once"), pytest.param(False, "aa", id="direct-always")],
)
async def test_an_answer_that_downgrades_nothing_logs_no_warning(
    caplog: pytest.LogCaptureFixture, group: bool, text: str
) -> None:
    router, _ = router_waiting_on(group=group)

    with caplog.at_level(logging.WARNING, logger=_ROUTER_LOGGER):
        await route_answer(router, answer_from("alice", text, group=group))

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


@pytest.mark.asyncio
async def test_a_bystanders_always_answer_in_a_group_is_refused_before_anything_is_downgraded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    router, _ = router_waiting_on(asked_by="alice", group=True)

    with caplog.at_level(logging.WARNING, logger=_ROUTER_LOGGER):
        await route_answer(router, answer_from("bob", "aa"))

    router._gate.submit.assert_not_called()
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
