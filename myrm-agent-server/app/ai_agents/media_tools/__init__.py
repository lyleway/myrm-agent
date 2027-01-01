"""Media tool helpers and unified facade for agent runtime.

[INPUT]
- app.ai_agents.media_tools.image_agent_tool::create_image_generation_tool
- app.ai_agents.media_tools.image_clamp::clamp_image_payload
- app.ai_agents.media_tools.media_persist::create_media_persist_callback
- app.ai_agents.media_tools.tts_agent_tool::create_tts_tool
- app.ai_agents.media_tools.video_agent_tool::create_video_generation_tool

[OUTPUT]
- Standard package-level facade exports for multimodal media agent tools

[POS]
Clean unified facade providing single-import entrypoint for media generation tools.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.ai_agents.media_tools.image_agent_tool import create_image_generation_tool
    from app.ai_agents.media_tools.image_clamp import clamp_image_payload
    from app.ai_agents.media_tools.media_persist import create_media_persist_callback
    from app.ai_agents.media_tools.tts_agent_tool import create_tts_tool
    from app.ai_agents.media_tools.video_agent_tool import create_video_generation_tool

_EXPORTS: dict[str, tuple[str, str]] = {
    "clamp_image_payload": ("app.ai_agents.media_tools.image_clamp", "clamp_image_payload"),
    "create_image_generation_tool": ("app.ai_agents.media_tools.image_agent_tool", "create_image_generation_tool"),
    "create_media_persist_callback": ("app.ai_agents.media_tools.media_persist", "create_media_persist_callback"),
    "create_tts_tool": ("app.ai_agents.media_tools.tts_agent_tool", "create_tts_tool"),
    "create_video_generation_tool": ("app.ai_agents.media_tools.video_agent_tool", "create_video_generation_tool"),
}

__all__ = [
    "clamp_image_payload",
    "create_image_generation_tool",
    "create_media_persist_callback",
    "create_tts_tool",
    "create_video_generation_tool",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
