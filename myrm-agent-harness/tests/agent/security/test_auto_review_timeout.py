"""The time budget of a security review: one default, read from the config, and a merge that lets a choice stand."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.agent_overrides import merge_agent_overrides
from myrm_agent_harness.agent.security.channel_presets import build_channel_security_config
from myrm_agent_harness.agent.security.config import parse_security_config
from myrm_agent_harness.agent.security.types import DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS, SecurityConfig

_DEFAULT = DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS


def test_every_way_to_build_a_config_starts_from_the_same_budget() -> None:
    saying_nothing_about_review = {"autoModeEnabled": True}
    parsed = parse_security_config(saying_nothing_about_review)

    assert SecurityConfig().auto_review_timeout_seconds == _DEFAULT
    assert parsed is not None
    assert parsed.auto_review_timeout_seconds == _DEFAULT
    assert build_channel_security_config("web_chat").auto_review_timeout_seconds == _DEFAULT
    assert (
        build_channel_security_config("web_chat", saying_nothing_about_review).auto_review_timeout_seconds == _DEFAULT
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(20, 20.0), (500, 60.0), (0, 0.1), ("not a number", _DEFAULT), (None, _DEFAULT)],
)
def test_the_configured_budget_is_read_within_its_bounds(raw: object, expected: float) -> None:
    config = parse_security_config({"autoReviewTimeoutSeconds": raw})

    assert config is not None
    assert config.auto_review_timeout_seconds == expected


@pytest.mark.parametrize(
    ("user", "agent", "expected"),
    [
        (20.0, _DEFAULT, 20.0),  # an agent that says nothing leaves the user's choice alone
        (_DEFAULT, 20.0, 20.0),
        (20.0, 4.0, 4.0),  # an agent that names a budget has chosen it
        (_DEFAULT, _DEFAULT, _DEFAULT),
    ],
)
def test_merge_keeps_what_was_chosen_and_does_not_take_the_shorter_of_two(
    user: float, agent: float, expected: float
) -> None:
    merged = merge_agent_overrides(
        SecurityConfig(auto_review_timeout_seconds=user), SecurityConfig(auto_review_timeout_seconds=agent)
    )

    assert merged is not None
    assert merged.auto_review_timeout_seconds == expected


def test_a_users_budget_reaches_the_session_config_of_a_channel() -> None:
    config = build_channel_security_config("web_chat", {"autoReviewTimeoutSeconds": 20}, agent_security_raw={})

    assert config.auto_review_timeout_seconds == 20.0
