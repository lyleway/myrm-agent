"""Platform service manager for the user-level Myrm backend service.

[INPUT]
- ServiceContext: platform, home, repo paths, absolute data directory and fixed loopback port
- command runner (default subprocess.run, injected in tests)
- health fetcher (default loopback HTTP GET /api/v1/health, injected in tests)

[OUTPUT]
- ServiceManager.install/start/stop/restart/status/uninstall -> OperationOutcome
- resolve_service_context / detect_platform

[POS]
Only layer that changes OS state; all commands are explicit argv lists without shell=True and all paths come from the
validated ServiceSpec. Never runs sudo, never prints or stores credentials, and never kills a process directly.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .context import (
    OperationOutcome,
    ServiceContext,
    ServiceError,
    detect_platform,
    resolve_service_context,
)
from .identity import clear_service_identity, read_service_record, record_is_live
from .models import SERVICE_LABEL, SERVICE_UNIT, ServiceRecord, ServiceStatus
from .units import parse_unit_data_dir, parse_unit_port, render_unit, service_log_dir

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]
HealthFetcher = Callable[[int], dict[str, object] | None]
STOP_WAIT_SECONDS = 30.0
STARTUP_PROBE_SECONDS = 3.0
STARTUP_STABILITY_SECONDS = 0.2


def _default_runner(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, capture_output=True, text=True, check=False)
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def _fetch_health(port: int) -> dict[str, object] | None:
    url = f"http://127.0.0.1:{port}/api/v1/health"
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 - loopback URL
        with urllib.request.urlopen(request, timeout=1.5) as response:  # noqa: S310 - loopback URL
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return payload if isinstance(payload, dict) else None


def _write_unit_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


class ServiceManager:
    def __init__(
        self,
        context: ServiceContext,
        *,
        runner: Runner = _default_runner,
        health_fetcher: HealthFetcher = _fetch_health,
    ) -> None:
        self.context = context
        self._runner = runner
        self._health_fetcher = health_fetcher

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._runner(list(args))

    def _require_success(self, result: subprocess.CompletedProcess[str], action: str) -> None:
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise ServiceError(f"{action} failed (exit {result.returncode}): {detail or 'no output'}")

    def _require_installed(self) -> None:
        if not self.context.unit_path().is_file():
            raise ServiceError("The Myrm service is not installed. Run: myrm service install")

    def _validate_install(self) -> None:
        if not self.context.script_path.is_file():
            raise ServiceError(f"Service launcher not found: {self.context.script_path}")
        frontend_index = self.context.project_root / "myrm-agent-frontend" / "dist" / "index.html"
        if not frontend_index.is_file():
            raise ServiceError(
                f"Frontend build not found: {frontend_index}. Build it with: bun run build (in myrm-agent-frontend)"
            )

    def _service_target(self) -> str:
        return f"gui/{self.context.uid}/{SERVICE_LABEL}"

    def _is_loaded(self) -> bool:
        if self.context.platform != "macos":
            raise ValueError("_is_loaded is macOS-only")
        return self._run("launchctl", "print", self._service_target()).returncode == 0

    def _wait_until_unloaded(self, timeout_seconds: float = STOP_WAIT_SECONDS) -> bool:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if not self._is_loaded():
                return True
            time.sleep(0.2)
        return not self._is_loaded()

    def _linger_messages(self) -> tuple[str, ...]:
        if self.context.platform != "linux":
            return ()
        result = self._run("loginctl", "show-user", self.context.user, "-p", "Linger", "--value")
        value = result.stdout.strip().lower()
        if result.returncode == 0 and value == "yes":
            return ()
        if result.returncode != 0:
            return (
                "Could not read loginctl Linger status. For boot without an active login session run: "
                f"sudo loginctl enable-linger {self.context.user}",
            )
        return (
            "User lingering is disabled; the service may stop at logout. Run: "
            f"sudo loginctl enable-linger {self.context.user}",
        )

    def _parse_macos_pid(self, output: str) -> int | None:
        match = re.search(r"^\s*pid\s*=\s*(\d+)\s*$", output, re.MULTILINE)
        return int(match.group(1)) if match else None

    def _platform_state(self, installed: bool) -> tuple[bool, bool, int | None]:
        if self.context.platform == "macos":
            if not installed:
                return False, False, None
            result = self._run("launchctl", "print", self._service_target())
            if result.returncode != 0:
                return False, False, None
            pid = self._parse_macos_pid(result.stdout)
            running = pid is not None or "state = running" in result.stdout
            return True, running, pid
        if self.context.platform == "linux":
            if not installed:
                return False, False, None
            active = self._run("systemctl", "--user", "is-active", SERVICE_UNIT)
            state = active.stdout.strip()
            running = active.returncode == 0 and state == "active"
            loaded = running or state in {"activating", "reloading"}
            pid = None
            if running:
                show = self._run("systemctl", "--user", "show", "-p", "MainPID", "--value", SERVICE_UNIT)
                raw_pid = show.stdout.strip()
                if raw_pid.isdigit() and int(raw_pid) > 0:
                    pid = int(raw_pid)
            return loaded, running, pid
        raise ServiceError(f"Unsupported platform: {self.context.platform}")

    def _require_started_alive(self) -> None:
        deadline = time.monotonic() + STARTUP_PROBE_SECONDS
        running_since: float | None = None
        while time.monotonic() < deadline:
            _, running, _ = self._platform_state(self.context.unit_path().is_file())
            if running:
                if running_since is None:
                    running_since = time.monotonic()
                elif time.monotonic() - running_since >= STARTUP_STABILITY_SECONDS:
                    return
            else:
                running_since = None
            time.sleep(0.05)
        raise ServiceError(
            "The service exited during startup instead of staying alive; "
            "check the unit logs and configuration (permanent errors stop retrying)"
        )

    def _healthy_identity(self, record: ServiceRecord | None) -> tuple[bool, dict[str, object] | None]:
        if record is None or not record_is_live(record):
            return False, None
        payload = self._health_fetcher(record.port)
        if not isinstance(payload, dict) or payload.get("status") != "healthy":
            return False, payload
        identity = payload.get("service_identity")
        if not isinstance(identity, dict):
            return False, payload
        return identity == record.identity_payload(), payload

    def status(self) -> ServiceStatus:
        installed = self.context.unit_path().is_file()
        loaded, running, pid = self._platform_state(installed)

        data_dir = self._configured_data_dir()
        configured_port = self._configured_port()
        record = read_service_record(data_dir)
        identity_live = record_is_live(record)
        if pid is None and identity_live and record is not None:
            pid = record.pid
        healthy, _ = self._healthy_identity(record)

        if not installed:
            detail = "not installed"
        elif running and healthy:
            detail = f"running (pid={pid}, port={record.port if record else configured_port}) and healthy"
        elif running:
            detail = "running but identity or health verification failed"
        elif loaded:
            detail = "loaded but not running"
        else:
            detail = "installed but not running"
        return ServiceStatus(
            platform=self.context.platform,
            installed=installed,
            loaded=loaded,
            running=running,
            unit_path=str(self.context.unit_path()),
            port=record.port if record is not None and identity_live else configured_port,
            data_dir=str(data_dir),
            pid=pid,
            identity_live=identity_live,
            healthy=healthy,
            detail=detail,
        )

    def _configured_port(self) -> int:
        parsed = parse_unit_port(self.context.unit_path(), self.context.platform)
        return parsed if parsed is not None else self.context.port

    def _configured_data_dir(self) -> Path:
        parsed = parse_unit_data_dir(self.context.unit_path(), self.context.platform)
        return parsed if parsed is not None else self.context.data_dir

    def _clear_stale_service_identity(self, data_dir: Path | None = None) -> None:
        target = data_dir if data_dir is not None else self._configured_data_dir()
        record = read_service_record(target)
        if record is not None and not record_is_live(record):
            clear_service_identity(record.instance_id, data_dir=target)

    def install(self) -> OperationOutcome:
        self._validate_install()
        spec = self.context.spec()
        unit_path = self.context.unit_path()
        self.context.data_dir.mkdir(parents=True, exist_ok=True)
        log_dir = service_log_dir(self.context.platform, self.context.home)
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
        messages: list[str] = []

        if self.context.platform == "macos":
            if self._is_loaded():
                self._require_success(
                    self._run("launchctl", "bootout", self._service_target()),
                    "launchctl bootout",
                )
                if not self._wait_until_unloaded():
                    raise ServiceError(f"Service {SERVICE_LABEL} is still loaded; stop it before reinstalling")
            _write_unit_atomic(unit_path, render_unit(spec))
            self._require_success(
                self._run("launchctl", "bootstrap", f"gui/{self.context.uid}", str(unit_path)),
                "launchctl bootstrap",
            )
            self._require_success(
                self._run("launchctl", "enable", self._service_target()),
                "launchctl enable",
            )
            self._require_started_alive()
        else:
            _write_unit_atomic(unit_path, render_unit(spec))
            self._require_success(
                self._run("systemctl", "--user", "daemon-reload"),
                "systemctl --user daemon-reload",
            )
            self._require_success(
                self._run("systemctl", "--user", "enable", SERVICE_UNIT),
                "systemctl --user enable",
            )
            self._run("systemctl", "--user", "reset-failed", SERVICE_UNIT)
            self._require_success(
                self._run("systemctl", "--user", "restart", SERVICE_UNIT),
                "systemctl --user restart",
            )
            self._require_started_alive()
            messages.extend(self._linger_messages())
        messages.append(f"Installed {unit_path}")
        return OperationOutcome(self.status(), tuple(messages))

    def uninstall(self) -> OperationOutcome:
        unit_path = self.context.unit_path()
        was_installed = unit_path.is_file()
        configured_data_dir = self._configured_data_dir()
        messages: list[str] = []
        if self.context.platform == "macos":
            if self._is_loaded():
                self._require_success(
                    self._run("launchctl", "bootout", self._service_target()),
                    "launchctl bootout",
                )
            unit_path.unlink(missing_ok=True)
            if self._is_loaded():
                self._run("launchctl", "bootout", self._service_target())
            if not self._wait_until_unloaded():
                raise ServiceError(f"Service {SERVICE_LABEL} is still loaded after uninstall")
        else:
            if was_installed:
                self._require_success(
                    self._run("systemctl", "--user", "disable", "--now", SERVICE_UNIT),
                    "systemctl --user disable --now",
                )
            unit_path.unlink(missing_ok=True)
            self._require_success(
                self._run("systemctl", "--user", "daemon-reload"),
                "systemctl --user daemon-reload",
            )
            self._run("systemctl", "--user", "reset-failed", SERVICE_UNIT)
        self._clear_stale_service_identity(configured_data_dir)
        messages.append(f"Uninstalled {unit_path}" if was_installed else "Service was not installed")
        return OperationOutcome(self.status(), tuple(messages))

    def start(self) -> OperationOutcome:
        self._require_installed()
        if self.context.platform == "macos":
            if self._is_loaded():
                info = self._run("launchctl", "print", self._service_target())
                if self._parse_macos_pid(info.stdout) is not None or "state = running" in info.stdout:
                    return OperationOutcome(self.status())
                self._require_success(
                    self._run("launchctl", "kickstart", self._service_target()),
                    "launchctl kickstart",
                )
            else:
                self._require_success(
                    self._run("launchctl", "bootstrap", f"gui/{self.context.uid}", str(self.context.unit_path())),
                    "launchctl bootstrap",
                )
        else:
            self._require_success(
                self._run("systemctl", "--user", "start", SERVICE_UNIT),
                "systemctl --user start",
            )
        self._require_started_alive()
        return OperationOutcome(self.status())

    def stop(self) -> OperationOutcome:
        if self.context.platform == "macos":
            if self._is_loaded():
                self._require_success(
                    self._run("launchctl", "bootout", self._service_target()),
                    "launchctl bootout",
                )
                if not self._wait_until_unloaded():
                    raise ServiceError(f"Service {SERVICE_LABEL} did not stop within {STOP_WAIT_SECONDS:.0f}s")
        elif self.context.unit_path().is_file():
            self._require_success(
                self._run("systemctl", "--user", "stop", SERVICE_UNIT),
                "systemctl --user stop",
            )
        self._clear_stale_service_identity()
        return OperationOutcome(self.status())

    def restart(self) -> OperationOutcome:
        self._require_installed()
        if self.context.platform == "macos":
            if self._is_loaded():
                self._require_success(
                    self._run("launchctl", "kickstart", "-k", self._service_target()),
                    "launchctl kickstart",
                )
            else:
                self._require_success(
                    self._run("launchctl", "bootstrap", f"gui/{self.context.uid}", str(self.context.unit_path())),
                    "launchctl bootstrap",
                )
        else:
            self._require_success(
                self._run("systemctl", "--user", "restart", SERVICE_UNIT),
                "systemctl --user restart",
            )
        self._require_started_alive()
        return OperationOutcome(self.status())


__all__ = [
    "OperationOutcome",
    "Runner",
    "ServiceContext",
    "ServiceError",
    "ServiceManager",
    "detect_platform",
    "resolve_service_context",
]
