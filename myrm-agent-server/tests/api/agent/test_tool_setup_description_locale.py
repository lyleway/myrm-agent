"""Tool setup forwards the session's description locale into the tools that come in two languages.

The harness exposes bilingual (en/zh) LLM tool descriptions; the host's ``_tool_description_locale`` binds the session
and channel language, and a tool setup that does not hand it to its factory shows every session the English text.
web_fetch_tool and the memory tools are checked at the factory call (the Turn1 schema-locale contract, same as
web_search); the skill market, skill manage and cron tools by the descriptions they end up with.
"""

from __future__ import annotations

from typing import cast
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.tools import BaseTool
from myrm_agent_harness.agent.meta_tools.skills.manage.skill_manage_tool import resolve_skill_manage_tool_description
from myrm_agent_harness.agent.meta_tools.skills.market.skill_market_tool import resolve_skill_market_tool_description
from myrm_agent_harness.toolkits.cron import resolve_cron_tool_description

from app.ai_agents.general_agent.tool_setup import ToolSetupMixin
from app.core.types import ModelConfig

# The resolver reads the channel with a None default, for hosts that mount only some tool families and carry none.
_NO_CHANNEL = cast("str", None)


class _Stub(ToolSetupMixin):
    """Minimal mixin stand-in exposing only the attrs ``_setup_search_and_basic_tools`` reads."""

    locale: str | None = "zh-CN"
    channel_name = _NO_CHANNEL
    enable_web_fetch = True
    fetch_raw_webpage = False
    enable_web_search = False
    search_service_cfg = None


def test_web_fetch_tool_receives_resolved_description_locale() -> None:
    with (
        patch("myrm_agent_harness.toolkits.create_web_fetch_tool") as mock_create,
        patch.object(ToolSetupMixin, "_setup_image_generation_tools"),
        patch.object(ToolSetupMixin, "_setup_video_generation_tools"),
        patch.object(ToolSetupMixin, "_setup_tts_tools"),
    ):
        tools: list[object] = []
        _Stub()._setup_search_and_basic_tools(tools)

    assert mock_create.call_count == 1
    assert mock_create.call_args.kwargs["description_locale"] == "zh-CN"


def test_web_fetch_tool_description_locale_defaults_to_english() -> None:
    class _EnglishStub(_Stub):
        locale = None
        channel_name = "web"

    with (
        patch("myrm_agent_harness.toolkits.create_web_fetch_tool") as mock_create,
        patch.object(ToolSetupMixin, "_setup_image_generation_tools"),
        patch.object(ToolSetupMixin, "_setup_video_generation_tools"),
        patch.object(ToolSetupMixin, "_setup_tts_tools"),
    ):
        tools: list[object] = []
        _EnglishStub()._setup_search_and_basic_tools(tools)

    assert mock_create.call_count == 1
    assert mock_create.call_args.kwargs["description_locale"] == "en"


class _SkillHost(ToolSetupMixin):
    """Minimal mixin stand-in exposing only the attrs the skill market and manage setups read."""

    enable_skill_manage = True
    force_skill_manage = False
    locale: str | None = None
    channel_name = _NO_CHANNEL


@pytest.mark.parametrize(
    ("locale", "channel", "described_in"),
    [
        pytest.param("zh-CN", "web_chat", "zh-CN", id="chinese-session"),
        pytest.param(None, "feishu", "zh-CN", id="im-channel-without-a-session-language"),
        pytest.param("en", "feishu", "en", id="english-session-on-an-im-channel"),
        pytest.param("fr", "web_chat", "en", id="language-without-a-translation"),
        pytest.param(None, "web_chat", "en", id="no-language-at-all"),
    ],
)
def test_skill_tools_are_described_in_the_language_of_the_session(
    monkeypatch: pytest.MonkeyPatch, locale: str | None, channel: str, described_in: str
) -> None:
    monkeypatch.delenv("MYRM_LOCALE", raising=False)
    host = _SkillHost()
    host.locale, host.channel_name = locale, channel
    tools: list[object] = []

    host._setup_skill_market_tool(tools, MagicMock())
    host._setup_skill_manage_tool(tools, MagicMock(), MagicMock())

    descriptions = {tool.name: tool.description for tool in cast("list[BaseTool]", tools)}
    # The market tool appends its cross-tool hints after the text, and the framework trims the text's trailing newline.
    assert descriptions["skill_market_tool"].startswith(resolve_skill_market_tool_description(described_in).strip())
    assert descriptions["skill_manage_tool"].startswith(resolve_skill_manage_tool_description(described_in).strip())


class _CronHost(ToolSetupMixin):
    """Minimal mixin stand-in exposing only the attrs ``_setup_cron_tools`` reads."""

    locale: str | None = None
    channel_name = _NO_CHANNEL
    chat_id = "chat-1"
    agent_id = "agent-1"
    memory_conversation_id = None
    model_cfg = ModelConfig(model="test-model", api_key="test-key")


@pytest.mark.parametrize(
    ("locale", "channel", "described_in"),
    [
        pytest.param("zh-CN", "web_chat", "zh-CN", id="chinese-session"),
        pytest.param(None, "feishu", "zh-CN", id="im-channel-without-a-session-language"),
        pytest.param("en", "feishu", "en", id="english-session-on-an-im-channel"),
        pytest.param("fr", "web_chat", "en", id="language-without-a-translation"),
        pytest.param(None, "web_chat", "en", id="no-language-at-all"),
    ],
)
async def test_cron_tool_is_described_in_the_language_of_the_session(
    monkeypatch: pytest.MonkeyPatch, locale: str | None, channel: str, described_in: str
) -> None:
    monkeypatch.delenv("MYRM_LOCALE", raising=False)
    host = _CronHost()
    host.locale, host.channel_name = locale, channel
    tools: list[object] = []

    with patch("app.core.cron.adapters.setup.get_cron_manager", return_value=MagicMock()):
        await host._setup_cron_tools(tools)

    assert [getattr(tool, "name", None) for tool in tools] == ["cron_manage_tool"]
    assert getattr(tools[0], "description", None) == resolve_cron_tool_description(described_in)


async def test_cron_blueprints_follow_the_agent_language_not_the_channel_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Feishu session with no language reads the description in Chinese, while its blueprint catalog stays English."""
    monkeypatch.delenv("MYRM_LOCALE", raising=False)
    host = _CronHost()
    host.channel_name = "feishu"

    with (
        patch("myrm_agent_harness.toolkits.create_cron_tools", return_value=[]) as create,
        patch("app.core.cron.blueprints.get_blueprints_for_tool_description", return_value="") as catalog,
        patch("app.core.cron.adapters.setup.get_cron_manager", return_value=MagicMock()),
    ):
        await host._setup_cron_tools([])
        create.call_args.kwargs["blueprint_catalog_provider"]()

    assert create.call_args.kwargs["description_locale"] == "zh-CN"
    catalog.assert_called_once_with("en")
