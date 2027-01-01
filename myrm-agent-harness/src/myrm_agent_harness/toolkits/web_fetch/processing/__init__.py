"""Content processing pipeline utilities for web fetch.

[INPUT]
- processing.pipeline (POS: HTML/JSON/XML to Markdown pipeline)
- processing.spill (POS: UECD spill wrapper for large pages)

[OUTPUT]
- Re-exports: ContentPipeline, spill helpers, markdown and sanitization utilities

[POS]
Subpackage entry for post-fetch content processing and markdown conversion.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import ContentPipeline

_EXPORTS: dict[str, tuple[str, str]] = {
    "ContentPipeline": ("myrm_agent_harness.toolkits.web_fetch.processing.pipeline", "ContentPipeline"),
}

__all__ = [
    "ContentPipeline",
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
