"""Service context, operation outcome and platform resolution.

[INPUT]
- explicit --data-dir / --port, MYRM_DATA_DIR / MYRM_SERVICE_PORT, Path.home()

[OUTPUT]
- ServiceContext: validated platform/home/repo/data/port tuple and unit path
- ServiceError: user-facing failure with permanent flag
- OperationOutcome / detect_platform / resolve_service_context

[POS]
Pure configuration layer for the system service CLI/manager; no filesystem writes and no OS commands.
"""

from __future__ import annotations

import getpass
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .identity import resolve_data_dir
from .models import DEFAULT_SERVICE_HOST, DEFAULT_SERVICE_PORT, ServiceStatus
from .units import SUPPORTED_PLATFORMS, ServiceSpec, service_unit_path


class ServiceError(RuntimeError):
    """User-facing service operation failure. Permanent failures map to EX_CONFIG in run.py."""

    def __init__(self, message: str, *, permanent: bool = True) -> None:
        super().__init__(message)
        self.permanent = permanent


@dataclass(frozen=True, slots=True)
class OperationOutcome:
    status: ServiceStatus
    messages: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ServiceContext:
    platform: str
    home: Path
    project_root: Path
    script_path: Path
    data_dir: Path
    port: int = DEFAULT_SERVICE_PORT
    host: str = DEFAULT_SERVICE_HOST
    user: str = field(default_factory=lambda: getpass.getuser())
    uid: int = field(default_factory=lambda: os.getuid() if hasattr(os, "getuid") else 0)

    def spec(self) -> ServiceSpec:
        return ServiceSpec(
            platform=self.platform,
            home=self.home,
            project_root=self.project_root,
            script_path=self.script_path,
            data_dir=self.data_dir,
            port=self.port,
            host=self.host,
        )

    def unit_path(self) -> Path:
        return service_unit_path(self.platform, self.home)


def detect_platform() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return "unsupported"


def _resolve_home(home: Path | None) -> Path:
    return (home or Path.home()).expanduser().resolve()


def resolve_service_context(
    *,
    data_dir: str | None = None,
    port: int | None = None,
    home: Path | None = None,
    platform: str | None = None,
) -> ServiceContext:
    resolved_platform = platform or detect_platform()
    if resolved_platform not in SUPPORTED_PLATFORMS:
        raise ServiceError(
            "The Myrm service is only supported on macOS and Linux; Windows service support is not offered."
        )
    resolved_home = _resolve_home(home)
    project_root = Path(__file__).resolve().parents[4]
    script_path = project_root / "scripts" / "myrm"
    resolved_data_dir = resolve_data_dir(data_dir)
    if port is None:
        raw_port = os.getenv("MYRM_SERVICE_PORT", "").strip()
        try:
            resolved_port = int(raw_port) if raw_port else DEFAULT_SERVICE_PORT
        except ValueError as exc:
            raise ServiceError(f"Invalid MYRM_SERVICE_PORT: {raw_port!r}") from exc
    else:
        resolved_port = port
    if not 1 <= resolved_port <= 65535:
        raise ServiceError(f"Invalid service port: {resolved_port}")
    return ServiceContext(
        platform=resolved_platform,
        home=resolved_home,
        project_root=project_root,
        script_path=script_path,
        data_dir=resolved_data_dir,
        port=resolved_port,
        host=DEFAULT_SERVICE_HOST,
    )


__all__ = [
    "OperationOutcome",
    "ServiceContext",
    "ServiceError",
    "detect_platform",
    "resolve_service_context",
]
