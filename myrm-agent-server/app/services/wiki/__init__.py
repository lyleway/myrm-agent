"""Wiki services for myrm-agent-server business layer.

[INPUT]
- .memory_to_wiki::MemoryToWikiArchiver (POS: Memory→Wiki automatic archiving)

[OUTPUT]
- MemoryToWikiArchiver: wiki archiving facade for API / background consumers

[POS]
Top-level wiki facade. Domain subpackages (vault / maintain / governance / obsidian /
source_sync / clip / knowledge_pack) live under this package and expose their own facades.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.wiki.memory_to_wiki import MemoryToWikiArchiver

_EXPORTS: dict[str, tuple[str, str]] = {
    "MemoryToWikiArchiver": ("app.services.wiki.memory_to_wiki", "MemoryToWikiArchiver"),
}

__all__ = [
    "MemoryToWikiArchiver",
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
