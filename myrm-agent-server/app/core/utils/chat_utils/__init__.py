"""Chat helper functions used by the agent pipeline.

[INPUT]
- myrm_agent_harness.utils.chat_utils / image_utils / json_parsing (POS: framework primitives)

[OUTPUT]
- Public chat helpers (history conversion, judge parsing, text extraction) and the image/video
  preprocessing helpers the streaming path and the tests use.

[POS]
Aggregate exit of the chat-utils package: history conversion, image compression, inbound multimodal
preprocessing and per-item image/video conversion each live in their own module.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.utils.chat_utils import (
        ChatHistory,
        ChatHistoryReq,
        ContentItem,
        extract_answer_text,
        extract_completion_text,
    )

    from app.core.utils.chat_utils.history import convert_chat_history, parse_judge_json
    from app.core.utils.chat_utils.image_items import _process_image_item
    from app.core.utils.chat_utils.images import _compress_base64_image, _degrade_old_images, _needs_compression_base64
    from app.core.utils.chat_utils.multimodal import _process_human_content, preprocess_inbound_multimodal_query
    from app.core.utils.chat_utils.video_items import _process_video_item

_EXPORTS: dict[str, tuple[str, str]] = {
    "_process_human_content": ("app.core.utils.chat_utils.multimodal", "_process_human_content"),
    "_process_image_item": ("app.core.utils.chat_utils.image_items", "_process_image_item"),
    "_process_video_item": ("app.core.utils.chat_utils.video_items", "_process_video_item"),
    "preprocess_inbound_multimodal_query": ("app.core.utils.chat_utils.multimodal", "preprocess_inbound_multimodal_query"),
    "_degrade_old_images": ("app.core.utils.chat_utils.images", "_degrade_old_images"),
    "_needs_compression_base64": ("app.core.utils.chat_utils.images", "_needs_compression_base64"),
    "_compress_base64_image": ("app.core.utils.chat_utils.images", "_compress_base64_image"),
    "ChatHistory": ("myrm_agent_harness.utils.chat_utils", "ChatHistory"),
    "ChatHistoryReq": ("myrm_agent_harness.utils.chat_utils", "ChatHistoryReq"),
    "ContentItem": ("myrm_agent_harness.utils.chat_utils", "ContentItem"),
    "convert_chat_history": ("app.core.utils.chat_utils.history", "convert_chat_history"),
    "extract_answer_text": ("myrm_agent_harness.utils.chat_utils", "extract_answer_text"),
    "extract_completion_text": ("myrm_agent_harness.utils.chat_utils", "extract_completion_text"),
    "parse_judge_json": ("app.core.utils.chat_utils.history", "parse_judge_json"),
}

__all__ = [
    "_process_human_content",
    "_process_image_item",
    "_process_video_item",
    "preprocess_inbound_multimodal_query",
    "_degrade_old_images",
    "_needs_compression_base64",
    "_compress_base64_image",
    "ChatHistory",
    "ChatHistoryReq",
    "ContentItem",
    "convert_chat_history",
    "extract_answer_text",
    "extract_completion_text",
    "parse_judge_json",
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
