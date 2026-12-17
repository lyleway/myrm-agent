"""User-visible stream copy follows the chat locale instead of a fixed language."""

from __future__ import annotations

import pytest

from app.services.agent.stream_session.stream_notices import (
    BUDGET_EXHAUSTED_NOTICE,
    GATE_BLOCKED_FIELDS,
    GATE_POLICY_NOTE,
    PRIVACY_BLOCKED_FIELDS,
    stream_locale,
)


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("zh-CN", "zh"),
        ("zh-TW", "zh"),
        ("zh", "zh"),
        ("en", "en"),
        ("en-US", "en"),
        ("fr", "en"),
        (None, "en"),
    ],
)
def test_stream_locale_resolves_chinese_and_falls_back_to_english(locale: str | None, expected: str) -> None:
    assert stream_locale(locale) == expected


def test_budget_notice_has_both_languages_and_no_cjk_in_english() -> None:
    assert set(BUDGET_EXHAUSTED_NOTICE) == {"en", "zh"}
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in BUDGET_EXHAUSTED_NOTICE["en"])
    assert any("\u4e00" <= ch <= "\u9fff" for ch in BUDGET_EXHAUSTED_NOTICE["zh"])


def test_gate_and_privacy_copy_share_the_same_field_set_across_locales() -> None:
    assert PRIVACY_BLOCKED_FIELDS["en"].keys() == PRIVACY_BLOCKED_FIELDS["zh"].keys()
    assert GATE_BLOCKED_FIELDS["en"].keys() == GATE_BLOCKED_FIELDS["zh"].keys()
    assert set(GATE_POLICY_NOTE) == {"en", "zh"}
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in GATE_POLICY_NOTE["en"])
