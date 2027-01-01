"""Tencent ima knowledge-base and notes connector (read-only import into the wiki vault).

[INPUT]
- .job_runner / .operations / .report (POS: cron slice, user operations, status and item report)
- .errors (POS: typed ima failures)

[OUTPUT]
- run_ima_sync_job / ImaJobOutcome: the ``__wiki_ima_sync__`` cron entry
- connect / disconnect / list_libraries / save_selection: account and scope
- start_sync / pause_sync / resume_sync / retry_failed / compile_imported: sync control
- build_status / list_items: read side
- ImaOperationError and the ``Ima*Error`` family

[POS]
Facade of the ima subpackage; see ``_ARCH.md`` for the module map.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.wiki.source_sync.ima.errors import (
        ImaAuthError,
        ImaError,
        ImaPageUnavailableError,
        ImaPermanentError,
        ImaRateLimitError,
        ImaTooLargeError,
        ImaTransientError,
    )
    from app.services.wiki.source_sync.ima.job_runner import ImaJobOutcome, run_ima_sync_job
    from app.services.wiki.source_sync.ima.operations import (
        ImaOperationError,
        compile_imported,
        connect,
        disconnect,
        list_libraries,
        pause_sync,
        resume_sync,
        retry_failed,
        save_selection,
        start_sync,
    )
    from app.services.wiki.source_sync.ima.report import build_status, list_items

_EXPORTS: dict[str, tuple[str, str]] = {
    "ImaAuthError": ("app.services.wiki.source_sync.ima.errors", "ImaAuthError"),
    "ImaError": ("app.services.wiki.source_sync.ima.errors", "ImaError"),
    "ImaJobOutcome": ("app.services.wiki.source_sync.ima.job_runner", "ImaJobOutcome"),
    "ImaOperationError": ("app.services.wiki.source_sync.ima.operations", "ImaOperationError"),
    "ImaPageUnavailableError": ("app.services.wiki.source_sync.ima.errors", "ImaPageUnavailableError"),
    "ImaPermanentError": ("app.services.wiki.source_sync.ima.errors", "ImaPermanentError"),
    "ImaRateLimitError": ("app.services.wiki.source_sync.ima.errors", "ImaRateLimitError"),
    "ImaTooLargeError": ("app.services.wiki.source_sync.ima.errors", "ImaTooLargeError"),
    "ImaTransientError": ("app.services.wiki.source_sync.ima.errors", "ImaTransientError"),
    "build_status": ("app.services.wiki.source_sync.ima.report", "build_status"),
    "compile_imported": ("app.services.wiki.source_sync.ima.operations", "compile_imported"),
    "connect": ("app.services.wiki.source_sync.ima.operations", "connect"),
    "disconnect": ("app.services.wiki.source_sync.ima.operations", "disconnect"),
    "list_items": ("app.services.wiki.source_sync.ima.report", "list_items"),
    "list_libraries": ("app.services.wiki.source_sync.ima.operations", "list_libraries"),
    "pause_sync": ("app.services.wiki.source_sync.ima.operations", "pause_sync"),
    "resume_sync": ("app.services.wiki.source_sync.ima.operations", "resume_sync"),
    "retry_failed": ("app.services.wiki.source_sync.ima.operations", "retry_failed"),
    "run_ima_sync_job": ("app.services.wiki.source_sync.ima.job_runner", "run_ima_sync_job"),
    "save_selection": ("app.services.wiki.source_sync.ima.operations", "save_selection"),
    "start_sync": ("app.services.wiki.source_sync.ima.operations", "start_sync"),
}

__all__ = [
    "ImaAuthError",
    "ImaError",
    "ImaJobOutcome",
    "ImaOperationError",
    "ImaPageUnavailableError",
    "ImaPermanentError",
    "ImaRateLimitError",
    "ImaTooLargeError",
    "ImaTransientError",
    "build_status",
    "compile_imported",
    "connect",
    "disconnect",
    "list_items",
    "list_libraries",
    "pause_sync",
    "resume_sync",
    "retry_failed",
    "run_ima_sync_job",
    "save_selection",
    "start_sync",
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
