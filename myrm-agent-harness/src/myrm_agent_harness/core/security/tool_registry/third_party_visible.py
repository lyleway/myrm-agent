"""Process-level registry for the externally-visible-to-third-party dimension.

[INPUT]
- safety_table::SafetyMetadata (overlay target; the flag lives on the metadata SSOT)
- tool names registered by the business layer (server) from explicit signals only

[OUTPUT]
- register_third_party_visible_tools: idempotent registration entry the business layer calls
- is_registered_third_party_visible / registered_third_party_visible_tools: registry reads
- overlay_third_party_visible: metadata copy with the flag raised for registered names
- reset_third_party_visible_registry: test hook, never used in production code

[POS]
Registration mechanism only — the harness holds no vendor, connector or platform name; the
business layer owns the list (same layering as ``register_integration_write_patterns``).
The dimension is an opt-in classification claim from explicit signals, so undeclared tools
keep ``False``; the approval floor for unknown tools stays the fail-closed defaults.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable
from dataclasses import replace

from .safety_table import SafetyMetadata

_LOGGER = logging.getLogger(__name__)
_LOCK = threading.Lock()
_REGISTERED: set[str] = set()


def register_third_party_visible_tools(tool_names: Iterable[str]) -> None:
    """Idempotently mark tool names whose produced content a third party sees."""
    names = {name for name in tool_names if name}
    with _LOCK:
        fresh = names - _REGISTERED
        _REGISTERED.update(fresh)
    if fresh:
        _LOGGER.info("Registered %d third-party-visible tool name(s)", len(fresh))


def is_registered_third_party_visible(tool_name: str) -> bool:
    """Whether the name was registered as third-party visible."""
    with _LOCK:
        return tool_name in _REGISTERED


def registered_third_party_visible_tools() -> frozenset[str]:
    """Snapshot of the registered names."""
    with _LOCK:
        return frozenset(_REGISTERED)


def overlay_third_party_visible(tool_name: str, metadata: SafetyMetadata) -> SafetyMetadata:
    """A copy of ``metadata`` with the registered flag raised; never mutates the input."""
    if metadata.is_third_party_visible or not is_registered_third_party_visible(tool_name):
        return metadata
    return replace(metadata, is_third_party_visible=True)


def reset_third_party_visible_registry() -> None:
    """Clear the registry; test isolation hook."""
    with _LOCK:
        _REGISTERED.clear()
