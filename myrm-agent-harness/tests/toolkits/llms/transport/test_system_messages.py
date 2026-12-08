"""``single_system_message``: the leading system message stays, every later one becomes text inside a user message."""

from __future__ import annotations

import copy
import itertools
import json
import random
from collections.abc import Mapping

import pytest

from myrm_agent_harness.toolkits.llms.transport.system_messages import single_system_message

Messages = list[dict[str, object]]

IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}


def _system(text: object, role: str = "system") -> dict[str, object]:
    return {"role": role, "content": text}


def _user(text: object) -> dict[str, object]:
    return {"role": "user", "content": text}


def _assistant(text: str = "ok") -> dict[str, object]:
    return {"role": "assistant", "content": text}


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    assert isinstance(content, list)
    return "".join(str(part["text"]) for part in content if isinstance(part, Mapping) and part.get("type") == "text")


def test_a_request_with_one_system_message_comes_back_equal() -> None:
    messages: Messages = [_system("main"), _user("q"), _assistant()]
    assert single_system_message(messages) == messages


def test_a_request_without_a_system_message_comes_back_equal() -> None:
    messages: Messages = [_user("q"), _assistant(), _user("q2")]
    assert single_system_message(messages) == messages


def test_system_text_behind_the_leading_message_and_before_the_user_joins_that_users_start() -> None:
    result = single_system_message([_system("main"), _system("memory"), _user("q")])

    assert result == [_system("main"), _user("memory\n\nq")]


def test_a_run_right_behind_a_user_message_joins_its_end_in_order() -> None:
    result = single_system_message([_system("main"), _user("q"), _system("boundary"), _system("canary")])

    assert result == [_system("main"), _user("q\n\nboundary\n\ncanary")]


def test_the_shipped_first_call_shape() -> None:
    first: Messages = [_system("main"), _system("memory"), _user("q"), _system("boundary"), _system("canary")]

    assert single_system_message(first) == [_system("main"), _user("memory\n\nq\n\nboundary\n\ncanary")]


def test_a_run_after_an_assistant_turn_joins_the_start_of_the_next_user_message() -> None:
    result = single_system_message([_system("main"), _user("q"), _assistant(), _system("rules"), _user("q2")])

    assert result == [_system("main"), _user("q"), _assistant(), _user("rules\n\nq2")]


@pytest.mark.parametrize(
    "messages",
    [
        [_system("main"), _user("q"), _assistant(), _system("rules")],
        [_system("main"), _user("q"), _assistant(), _system("rules"), _assistant("more"), _user("q2")],
        [_system("main"), _system("extra")],
        [_assistant(), _system("late")],
    ],
    ids=["after-assistant-at-the-end", "assistant-between-run-and-user", "no-user-message", "no-leading-system"],
)
def test_a_run_with_no_user_message_next_to_it_leaves_the_request_unchanged(messages: Messages) -> None:
    assert single_system_message(messages) == messages


def test_developer_and_system_are_treated_alike() -> None:
    result = single_system_message([_system("main", "developer"), _user("q"), _system("late", "developer")])

    assert result == [_system("main", "developer"), _user("q\n\nlate")]


def test_a_user_message_of_content_parts_gets_a_text_part_that_carries_its_own_blank_line() -> None:
    parts = [{"type": "text", "text": "look"}, IMAGE]
    result = single_system_message([_system("main"), _system("memory"), _user(parts), _system("boundary")])

    assert result[1]["content"] == [
        {"type": "text", "text": "memory\n\n"},
        {"type": "text", "text": "look"},
        IMAGE,
        {"type": "text", "text": "\n\nboundary"},
    ]
    # Both outbound wires join text parts with an empty string: the folded text must stay set apart from the user's.
    assert _text(result[1]["content"]) == "memory\n\nlook\n\nboundary"


@pytest.mark.parametrize(
    "late",
    [
        _system([{"type": "text", "text": "x"}, IMAGE]),
        _system([{"type": "text", "text": "x", "cache_control": {"type": "ephemeral"}}]),
        _system([{"type": "text", "text": None}]),
    ],
    ids=["image", "cache-marker", "non-string-text"],
)
def test_a_later_system_message_that_is_not_plain_text_leaves_the_request_unchanged(late: dict[str, object]) -> None:
    messages: Messages = [_system("main"), _user("q"), late]
    assert single_system_message(messages) == messages


def test_a_blank_system_message_adds_nothing() -> None:
    assert single_system_message([_system("main"), _user("q"), _system("  \n"), _assistant()]) == [
        _system("main"),
        _user("q"),
        _assistant(),
    ]


def test_the_input_is_not_modified_and_the_result_is_stable_under_a_second_fold() -> None:
    messages: Messages = [_system("main"), _system("memory"), _user([{"type": "text", "text": "q"}]), _system("b")]
    frozen = copy.deepcopy(messages)

    result = single_system_message(messages)

    assert messages == frozen
    assert single_system_message(result) == result


def test_a_growing_conversation_folds_to_byte_prefixes_of_one_another() -> None:
    """What the product sends: every later system message sits before a user message or right behind one."""
    first: Messages = [_system("main"), _system("memory"), _user("q"), _system("boundary"), _system("canary")]
    second: Messages = [*first, _assistant(), {"role": "tool", "content": "result"}]
    third: Messages = [*second, _assistant("more"), _user("q2"), _system("rules")]
    folds = [json.dumps(single_system_message(m)) for m in (first, second, third)]

    # The last message may grow, so the earlier calls end where the next one's earlier messages end.
    for earlier, later in itertools.pairwise(folds):
        assert later.startswith(earlier[: earlier.rindex('"content"')])


def test_every_folded_text_survives_in_order_on_random_shapes() -> None:
    rng = random.Random(20261204)
    for _ in range(2000):
        roles = rng.choices(["system", "user", "assistant", "tool"], weights=[4, 3, 2, 1], k=rng.randint(1, 9))
        messages: Messages = [
            {"role": role, "content": rng.choice([f"{role}-{i}", [{"type": "text", "text": f"{role}-{i}"}]])}
            for i, role in enumerate(roles)
        ]
        frozen = copy.deepcopy(messages)

        result = single_system_message(messages)

        assert messages == frozen
        assert single_system_message(result) == result
        later = [_text(m["content"]) for m in messages[1:] if m["role"] == "system"]
        if result == [dict(m) for m in messages]:
            continue
        assert sum(m["role"] == "system" for m in result) == (1 if messages[0]["role"] == "system" else 0)
        dumped = json.dumps(result)
        positions = [dumped.find(text) for text in later]
        assert all(p >= 0 for p in positions), messages
        assert positions == sorted(positions), messages
