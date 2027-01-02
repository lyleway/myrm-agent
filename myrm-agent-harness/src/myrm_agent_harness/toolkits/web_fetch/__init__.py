"""Web fetch toolkit.

[INPUT]
- engine::FetchEngine, FailedResult, SuccessResult (POS: single-page fetch engine: an HTTP read plus an optional remote fallback)

[OUTPUT]
- FetchEngine: single-page fetch engine (re-export)
- FailedResult: failed fetch result model (re-export)
- SuccessResult: successful fetch result model (re-export)
- web_fetch_tools: global FetchEngine instance

[POS]
Web fetch toolkit entry point. Re-exports the core single-page fetch engine. The engine and
its HTML processing chain load on first use; importing the package only exposes the facade.
"""

from __future__ import annotations

from importlib import import_module
from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .engine import FailedResult, FetchEngine, SuccessResult

    web_fetch_tools: FetchEngine

_EXPORTS: dict[str, tuple[str, str]] = {
    "FailedResult": (".engine", "FailedResult"),
    "FetchEngine": (".engine", "FetchEngine"),
    "SuccessResult": (".engine", "SuccessResult"),
}

__all__ = [
    "FailedResult",
    "FetchEngine",
    "SuccessResult",
    "web_fetch_tools",
]

_engine_lock = Lock()


def _shared_engine() -> object:
    from .engine import FetchEngine

    with _engine_lock:
        existing = globals().get("web_fetch_tools")
        if existing is None:
            existing = FetchEngine()
            globals()["web_fetch_tools"] = existing
        return existing


def __getattr__(name: str) -> object:
    if name == "web_fetch_tools":
        return _shared_engine()
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
