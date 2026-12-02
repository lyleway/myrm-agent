"""Real tool definitions of the GUI-togglable built-in toggles, built the way the runtime builds them.

[INPUT]
- app.ai_agents.general_agent.tool_setup::ToolSetupMixin (POS: the server mounts image, video, TTS and skill tools through these setup methods)
- myrm_agent_harness.toolkits / agent.meta_tools factories (POS: the harness constructors every other toggle's tools come from)

[OUTPUT]
- Language: the two description languages a tool is rendered in
- LANGUAGES: those languages, in table order
- build_toggle_tools(): the tools a toggle mounts for the chat agent, built over stand-in ports

[POS]
Test support for the measured token table of ``builtin_tool_wire_cost``. A stand-in port carries nothing a tool
definition reads, so the definitions it yields are the ones the model receives. The browser and desktop definitions
list the credential labels the process-wide vault holds, so those two are built over an empty vault: a measurement
must not depend on what an earlier test left in it.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Final, Literal
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool

from app.ai_agents.general_agent.tool_setup import ToolSetupMixin

Language = Literal["en", "zh"]
LANGUAGES: Final[tuple[Language, ...]] = ("en", "zh")

_LOCALE: Final[dict[Language, str]] = {"en": "en", "zh": "zh-CN"}


def _mixin(locale: str, **attrs: object) -> ToolSetupMixin:
    """A tool-setup host carrying only what the media and skill setup methods read."""
    host = ToolSetupMixin.__new__(ToolSetupMixin)
    host.chat_id = None
    host.declared_allowed_roots = ()
    host.locale = locale
    host.channel_name = "web_chat"
    host.enable_skill_manage = True
    host.force_skill_manage = False
    for name, value in attrs.items():
        setattr(host, name, value)
    return host


def _mounted(setup: Callable[[list[object]], None]) -> list[BaseTool]:
    tools: list[object] = []
    setup(tools)
    return [tool for tool in tools if isinstance(tool, BaseTool)]


def _web_search(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.web_search.engine import SearchServiceConfig
    from myrm_agent_harness.toolkits.web_search.web_search_agent_tools import create_web_search_tool

    config = SearchServiceConfig(search_service="tavily", api_key="measurement-placeholder")
    return [create_web_search_tool(config, description_locale=locale)]


def _memory(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.memory.agent_surface.memory_agent_tools import create_memory_tools

    return create_memory_tools(MagicMock(), description_locale=locale)


def _without_vault_labels() -> AbstractContextManager[object]:
    """The process-wide credential vault as an empty one: a measured definition names no credential label."""
    return patch(
        "myrm_agent_harness.core.security.credential_vault.get_global_credential_vault",
        return_value=MagicMock(list_labels=MagicMock(return_value=[])),
    )


def _browser(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.browser.tools import create_browser_tools

    with _without_vault_labels():
        return create_browser_tools(MagicMock())


def _computer_use(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.computer_use.desktop_agent_tools import create_desktop_tools

    with _without_vault_labels():
        return create_desktop_tools(MagicMock())


def _wiki(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.wiki.wiki_agent_tools import create_wiki_tools

    return create_wiki_tools(MagicMock(), MagicMock(), MagicMock(), locale=locale)


def _kanban(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.kanban.kanban_agent_tools import create_kanban_tools

    # A chat agent binds the orchestrator tools; the worker tools are bound only for a task-bound run.
    return create_kanban_tools(MagicMock(), None, mode="orchestrator")


def _structured_clarify(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.agent.meta_tools.clarification.clarification_agent_tools import create_ask_question_tool

    return [create_ask_question_tool(AsyncMock(), locale=locale)]


def _planning(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.agent.meta_tools.progress.todo_write_tool import create_todo_write_tool

    return [create_todo_write_tool(None)]


def _cron(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools

    return create_cron_tools(MagicMock(), description_locale=locale)


def _external_cli(locale: str) -> list[BaseTool]:
    from myrm_agent_harness.toolkits.acp.acp_agent_tools import create_invoke_acp_agent_tool

    return [create_invoke_acp_agent_tool(MagicMock(), workspace="/tmp")]


def _image_generation(locale: str) -> list[BaseTool]:
    from app.ai_agents.agents import ImageGenerationParams

    params = ImageGenerationParams(model="gpt-image-2.6-sunburst", api_key="test-key")
    return _mounted(_mixin(locale, image_generation_params=params)._setup_image_generation_tools)


def _video_generation(locale: str) -> list[BaseTool]:
    from app.ai_agents.agents import VideoGenerationParams

    params = VideoGenerationParams(provider="volcengine", model="seedance-2-0", api_key="test-key")
    return _mounted(_mixin(locale, video_generation_params=params)._setup_video_generation_tools)


def _tts(locale: str) -> list[BaseTool]:
    from app.ai_agents.agents import TTSParams

    params = TTSParams(provider="elevenlabs", model="eleven_flash_v2_5", voice="21m00Tcm4TlvDq8ikWAM", api_key="tts-key")
    return _mounted(_mixin(locale, tts_params=params)._setup_tts_tools)


def _skill_market(locale: str) -> list[BaseTool]:
    host = _mixin(locale)
    return _mounted(lambda tools: host._setup_skill_market_tool(tools, MagicMock()))


def _skill_manage(locale: str) -> list[BaseTool]:
    host = _mixin(locale)
    return _mounted(lambda tools: host._setup_skill_manage_tool(tools, MagicMock(), MagicMock()))


_PROBES: Final[dict[str, Callable[[str], list[BaseTool]]]] = {
    "web_search": _web_search,
    "memory": _memory,
    "wiki": _wiki,
    "browser": _browser,
    "computer_use": _computer_use,
    "image_generation": _image_generation,
    "video_generation": _video_generation,
    "tts": _tts,
    "kanban": _kanban,
    "cron": _cron,
    "planning": _planning,
    "structured_clarify": _structured_clarify,
    "external_cli": _external_cli,
    "skill_market": _skill_market,
    "skill_manage": _skill_manage,
}


def build_toggle_tools(toggle_id: str, language: Language) -> list[BaseTool]:
    """The tools ``toggle_id`` mounts for the chat agent, described in ``language``."""
    return _PROBES[toggle_id](_LOCALE[language])
