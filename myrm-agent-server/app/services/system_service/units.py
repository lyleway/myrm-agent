"""Platform unit rendering and filesystem paths for the user-level service.

[INPUT]
- ServiceSpec (POS: validated platform/home/repo/data/port tuple)

[OUTPUT]
- launch_agent_path / systemd_unit_path / service_log_dir
- render_launchd_plist / render_systemd_unit: deterministic unit content for tests and install
- parse_unit_port: read the configured port back from an installed unit

[POS]
Pure rendering layer: no filesystem writes and no OS commands. macOS uses KeepAlive.SuccessfulExit=false so crashes
(non-zero) restart while a clean exit after a permanent error stops retrying; Linux uses Restart=on-failure with
RestartPreventExitStatus=78 for the same split.
"""

from __future__ import annotations

import plistlib
import re
from dataclasses import dataclass
from pathlib import Path

from .models import (
    DEFAULT_SERVICE_HOST,
    DEFAULT_SERVICE_PORT,
    DESKTOP_FRONTEND_PORT,
    SERVICE_LABEL,
    SERVICE_UNIT,
)

SUPPORTED_PLATFORMS = frozenset({"macos", "linux"})


@dataclass(frozen=True, slots=True)
class ServiceSpec:
    platform: str
    home: Path
    project_root: Path
    script_path: Path
    data_dir: Path
    port: int = DEFAULT_SERVICE_PORT
    host: str = DEFAULT_SERVICE_HOST

    def __post_init__(self) -> None:
        if self.platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"Unsupported service platform: {self.platform}")
        if not 1 <= self.port <= 65535:
            raise ValueError(f"Invalid service port: {self.port}")
        if self.host not in {"127.0.0.1", "localhost"}:
            raise ValueError("The managed service must bind a loopback host")
        if not self.data_dir.is_absolute() or not self.project_root.is_absolute():
            raise ValueError("Service paths must be absolute")


def service_unit_path(platform: str, home: Path) -> Path:
    if platform == "macos":
        return home / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"
    if platform == "linux":
        return home / ".config" / "systemd" / "user" / f"{SERVICE_UNIT}.service"
    raise ValueError(f"Unsupported service platform: {platform}")


def service_log_dir(platform: str, home: Path) -> Path | None:
    if platform == "macos":
        return home / "Library" / "Logs" / "MyrmAgent"
    return None


def _unit_env(spec: ServiceSpec, *, launcher_marker: tuple[str, str]) -> dict[str, str]:
    return {
        "MYRM_SERVICE_MODE": "1",
        launcher_marker[0]: launcher_marker[1],
        "MYRM_DATA_DIR": str(spec.data_dir),
        "MYRM_SERVICE_PORT": str(spec.port),
        "MYRM_DESKTOP_FRONTEND_PORT": str(DESKTOP_FRONTEND_PORT),
        "PYTHONUNBUFFERED": "1",
    }


def render_launchd_plist(spec: ServiceSpec) -> str:
    if spec.platform != "macos":
        raise ValueError("launchd plist is only valid on macOS")
    log_dir = service_log_dir("macos", spec.home)
    assert log_dir is not None
    env = _unit_env(spec, launcher_marker=("MYRM_SERVICE_LAUNCHD", "1"))
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    payload: dict[str, object] = {
        "Label": SERVICE_LABEL,
        "ProgramArguments": ["/bin/bash", str(spec.script_path), "_service-run"],
        "WorkingDirectory": str(spec.project_root),
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        # launchd has no RestartPreventExitStatus: restart only on non-zero exits; permanent errors exit cleanly
        # under MYRM_SERVICE_LAUNCHD so the job stops retrying instead of looping every ThrottleInterval.
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "ProcessType": "Background",
        "StandardOutPath": str(log_dir / "service.out.log"),
        "StandardErrorPath": str(log_dir / "service.err.log"),
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML).decode("utf-8")


def _systemd_quote(value: str) -> str:
    if "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError("Service values must not contain control characters")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def _systemd_exec_arg(value: str) -> str:
    if "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError("ExecStart arguments must not contain control characters")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if any(ch.isspace() for ch in escaped):
        return f'"{escaped}"'
    return escaped


def render_systemd_unit(spec: ServiceSpec) -> str:
    if spec.platform != "linux":
        raise ValueError("systemd unit is only valid on Linux")
    env = _unit_env(spec, launcher_marker=("MYRM_SERVICE_SYSTEMD", "1"))
    env_lines = "\n".join(f"Environment={_systemd_quote(f'{key}={value}')}" for key, value in env.items())
    exec_start = " ".join(_systemd_exec_arg(arg) for arg in ("/bin/bash", str(spec.script_path), "_service-run"))
    working_path = str(spec.project_root)
    working_directory = _systemd_quote(working_path) if any(ch.isspace() for ch in working_path) else working_path
    return (
        "[Unit]\n"
        "Description=Myrm Agent local 7x24 service\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={exec_start}\n"
        f"WorkingDirectory={working_directory}\n"
        f"{env_lines}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "RestartPreventExitStatus=78\n"
        "KillMode=mixed\n"
        "TimeoutStopSec=150\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def render_unit(spec: ServiceSpec) -> str:
    if spec.platform == "macos":
        return render_launchd_plist(spec)
    if spec.platform == "linux":
        return render_systemd_unit(spec)
    raise ValueError(f"Unsupported service platform: {spec.platform}")


def parse_unit_data_dir(unit_path: Path, platform: str) -> Path | None:
    try:
        raw = unit_path.read_bytes()
    except OSError:
        return None
    value: str | None = None
    if platform == "macos":
        try:
            payload = plistlib.loads(raw)
        except (ValueError, plistlib.InvalidFileException):
            return None
        if not isinstance(payload, dict):
            return None
        env = payload.get("EnvironmentVariables")
        if isinstance(env, dict):
            candidate = env.get("MYRM_DATA_DIR")
            if isinstance(candidate, str):
                value = candidate
    elif platform == "linux":
        text = raw.decode("utf-8", errors="replace")
        match = re.search(r'Environment="MYRM_DATA_DIR=((?:[^"\\]|\\.)*)"', text)
        if match is not None:
            value = match.group(1).replace("%%", "%").replace('\\"', '"').replace("\\\\", "\\")
    if not value or not value.strip():
        return None
    candidate_path = Path(value)
    return candidate_path if candidate_path.is_absolute() else None


def parse_unit_port(unit_path: Path, platform: str) -> int | None:
    try:
        text = unit_path.read_text(encoding="utf-8")
    except OSError:
        return None
    if platform == "macos":
        match = re.search(
            r"<key>MYRM_SERVICE_PORT</key>\s*<string>(\d+)</string>",
            text,
        )
    elif platform == "linux":
        match = re.search(r'MYRM_SERVICE_PORT=(\d+)', text)
    else:
        return None
    if match is None:
        return None
    port = int(match.group(1))
    return port if 1 <= port <= 65535 else None


__all__ = [
    "SUPPORTED_PLATFORMS",
    "ServiceSpec",
    "parse_unit_data_dir",
    "parse_unit_port",
    "render_launchd_plist",
    "render_systemd_unit",
    "render_unit",
    "service_log_dir",
    "service_unit_path",
]
