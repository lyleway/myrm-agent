"""Tests for persistent background work metadata helpers."""

from app.core.channel_bridge.persistent_background import (
    BACKGROUND_SOURCE_BTW,
    BACKGROUND_SOURCE_VOICE,
    INHERIT_APPROVAL_POLICY_KEY,
    inherits_approval_policy,
    is_persistent_background,
)


def test_is_persistent_background_btw() -> None:
    assert is_persistent_background({"background_source": BACKGROUND_SOURCE_BTW}) is True


def test_is_persistent_background_voice() -> None:
    assert is_persistent_background({"background_source": BACKGROUND_SOURCE_VOICE}) is True


def test_is_persistent_background_unknown() -> None:
    assert is_persistent_background({"background_source": "cron"}) is False
    assert is_persistent_background({}) is False
    assert is_persistent_background(None) is False


def test_inherits_approval_policy_only_for_an_explicit_mark() -> None:
    assert inherits_approval_policy({INHERIT_APPROVAL_POLICY_KEY: True}) is True
    assert inherits_approval_policy({INHERIT_APPROVAL_POLICY_KEY: False}) is False
    # A task whose metadata came from elsewhere (an import, a hand edit) is not unlocked by a lookalike value.
    assert inherits_approval_policy({INHERIT_APPROVAL_POLICY_KEY: "true"}) is False
    assert inherits_approval_policy({"background_source": BACKGROUND_SOURCE_VOICE}) is False
    assert inherits_approval_policy({}) is False
    assert inherits_approval_policy(None) is False
