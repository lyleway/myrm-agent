"""User-level system service for the local Myrm backend.

[INPUT]
- service_owner.json under the configured data directory (POS: live service identity)

[OUTPUT]
- ServiceManager: install/start/stop/restart/status/uninstall the OS user service

[POS]
Single entry point for the headless 7x24 companion service; unit rendering and identity contracts live in sibling
modules, platform commands run only through the injected command runner so tests never touch the real OS manager.
"""

from __future__ import annotations

from .context import (
    ServiceContext,
    ServiceError,
    detect_platform,
    resolve_service_context,
)
from .manager import ServiceManager

__all__ = [
    "ServiceContext",
    "ServiceError",
    "ServiceManager",
    "detect_platform",
    "resolve_service_context",
]
