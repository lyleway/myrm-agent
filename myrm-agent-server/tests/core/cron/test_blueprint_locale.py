"""Blueprint text follows the language of the locale a caller passes, in any spelling.

[POS]
Locale handling of the cron blueprint registry: Chinese in any spelling reads the Chinese text and every other
language reads the English text, for the fill result and for the catalog the agent reads.
"""

from __future__ import annotations

import re

import pytest

from app.core.cron.blueprints import (
    BUILTIN_BLUEPRINTS,
    CronBlueprint,
    fill_blueprint,
    get_blueprints_for_tool_description,
)

# The bare UI value, the normalized tags the agent runs with, and the spellings that normalize to them.
_CHINESE_TAGS = ("zh", "zh-CN", "zh_CN", "zh-TW", "zh-Hant-HK")
_OTHER_TAGS = ("en", "en-US", "ja", "fr", "")

# Required text slots have no default; these values stand in for what a user types.
_REQUIRED_TEXT: dict[str, dict[str, str]] = {
    "custom_reminder": {"message": "Water the plants"},
    "competitor_watch": {"competitors": "Acme Corp"},
    "social_media_watch": {"brand": "MyBrand"},
}


@pytest.mark.parametrize("tag", _CHINESE_TAGS)
def test_chinese_in_any_spelling_fills_the_chinese_text(tag: str) -> None:
    fill = fill_blueprint("morning_briefing", {}, locale=tag)

    assert fill is not None
    assert fill.name == "每日早报"
    assert fill == fill_blueprint("morning_briefing", {}, locale="zh")


@pytest.mark.parametrize("tag", _OTHER_TAGS)
def test_every_other_language_fills_the_english_text(tag: str) -> None:
    fill = fill_blueprint("morning_briefing", {}, locale=tag)

    assert fill is not None
    assert fill.name == "Morning Briefing"
    assert fill == fill_blueprint("morning_briefing", {}, locale="en")


def test_catalog_follows_the_same_language_rule() -> None:
    chinese = get_blueprints_for_tool_description("zh")
    english = get_blueprints_for_tool_description("en")

    assert chinese != english
    assert all(get_blueprints_for_tool_description(tag) == chinese for tag in _CHINESE_TAGS)
    assert all(get_blueprints_for_tool_description(tag) == english for tag in _OTHER_TAGS)


@pytest.mark.parametrize("blueprint", BUILTIN_BLUEPRINTS, ids=lambda bp: bp.id)
def test_every_blueprint_fills_in_the_normalized_chinese_tag(blueprint: CronBlueprint) -> None:
    values = _REQUIRED_TEXT.get(blueprint.id, {})

    chinese = fill_blueprint(blueprint, values, locale="zh-CN")
    english = fill_blueprint(blueprint, values, locale="en")

    assert chinese is not None
    assert english is not None
    assert chinese == fill_blueprint(blueprint, values, locale="zh")
    assert chinese.name == blueprint.title["zh"][:40]
    assert chinese.prompt != english.prompt
    assert not re.search(r"\{\w+\}", chinese.prompt)
    if chinese.pre_condition_script:
        compile(chinese.pre_condition_script, f"<{blueprint.id}>", "exec")
