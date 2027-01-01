"""Vision Toolkits.

[INPUT]
- 图像/视频输入（回退模型配置）

[OUTPUT]
- VisionFallbackEngine: 视觉回退引擎（视频双槽位）
- create_vision_fallback_engine(): 工厂函数

[POS]
Vision capability layer — orchestrates fallback chains
for images and videos (including dual-slot video parity).
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.llms.vision.fallback_engine import (
        VisionDescriptionError,
        VisionFallbackEngine,
        create_vision_fallback_engine,
        pick_video_fallback_model_cfgs,
        resolve_vision_fallback_llm_configs,
    )
    from myrm_agent_harness.toolkits.llms.vision.ocr_tier import OcrTierEngine
    from myrm_agent_harness.toolkits.llms.vision.transcode import has_ffmpeg, transcode_video_h264
    from myrm_agent_harness.toolkits.llms.vision.types import VisionBackendKind, VisionResult
    from myrm_agent_harness.toolkits.llms.vision.video_analysis_engine import VideoAnalysisEngine

_EXPORTS: dict[str, tuple[str, str]] = {
    "OcrTierEngine": ("myrm_agent_harness.toolkits.llms.vision.ocr_tier", "OcrTierEngine"),
    "VideoAnalysisEngine": ("myrm_agent_harness.toolkits.llms.vision.video_analysis_engine", "VideoAnalysisEngine"),
    "VisionBackendKind": ("myrm_agent_harness.toolkits.llms.vision.types", "VisionBackendKind"),
    "VisionDescriptionError": ("myrm_agent_harness.toolkits.llms.vision.fallback_engine", "VisionDescriptionError"),
    "VisionFallbackEngine": ("myrm_agent_harness.toolkits.llms.vision.fallback_engine", "VisionFallbackEngine"),
    "VisionResult": ("myrm_agent_harness.toolkits.llms.vision.types", "VisionResult"),
    "create_vision_fallback_engine": ("myrm_agent_harness.toolkits.llms.vision.fallback_engine", "create_vision_fallback_engine"),
    "has_ffmpeg": ("myrm_agent_harness.toolkits.llms.vision.transcode", "has_ffmpeg"),
    "pick_video_fallback_model_cfgs": ("myrm_agent_harness.toolkits.llms.vision.fallback_engine", "pick_video_fallback_model_cfgs"),
    "resolve_vision_fallback_llm_configs": ("myrm_agent_harness.toolkits.llms.vision.fallback_engine", "resolve_vision_fallback_llm_configs"),
    "transcode_video_h264": ("myrm_agent_harness.toolkits.llms.vision.transcode", "transcode_video_h264"),
}

__all__ = [
    "OcrTierEngine",
    "VideoAnalysisEngine",
    "VisionBackendKind",
    "VisionDescriptionError",
    "VisionFallbackEngine",
    "VisionResult",
    "create_vision_fallback_engine",
    "has_ffmpeg",
    "pick_video_fallback_model_cfgs",
    "resolve_vision_fallback_llm_configs",
    "transcode_video_h264",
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
