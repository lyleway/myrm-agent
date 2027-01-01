"""Aggregate host doctor for the 7x24 companion host.

[INPUT]
- ServiceContext / ServiceManager (POS: unit state and fixed loopback port)
- loopback HTTP probes for readiness and tunnel status
- tailscale_service.probe_tailscale_status (POS: read-only Tailscale probe)
- instance_archive.auto_backup store/destination/retention (POS: latest full-instance backup age)
- shutil.disk_usage for the data directory

[OUTPUT]
- collect_host_checks: itemized DoctorCheck list (service unit, backend readiness, Tailscale, tunnel, backup age, disk)
- format_checks: human-readable [OK]/[FAIL] lines with fixes
- run_doctor: browser/environment doctor plus host checks; prints both and returns process exit code

[POS]
Sister command of myrm service install. Readiness is judged from the /api/v1/health/ready JSON contract (ready and
checks), never from HTTP 200 alone; optional remote components report not-configured as OK only when their binary is
absent, while broken or failed components turn red.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from app.services.instance_archive.auto_backup.destination import destination_path
from app.services.instance_archive.auto_backup.retention import last_backup, list_backups
from app.services.instance_archive.auto_backup.store import AutoBackupStore
from app.services.instance_archive.models import ArchivePaths

from .manager import ServiceContext, ServiceManager
from .models import CheckStatus, DoctorCheck

DISK_FAIL_PERCENT = 90.0
DISK_MIN_FREE_BYTES = 1024**3
BACKUP_STALE_FACTOR = 2.0


def _read_url_json(url: str, timeout: float = 2.0) -> tuple[int, dict[str, object] | None, str]:
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return 0, None, "refusing non-loopback URL"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 - loopback URL
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - loopback URL
            status = int(response.status)
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), None, str(exc)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return 0, None, str(exc)
    try:
        payload = json.loads(raw)
    except ValueError:
        return status, None, "response was not valid JSON"
    if not isinstance(payload, dict):
        return status, None, "response was not a JSON object"
    return status, payload, ""


def evaluate_readiness(status_code: int, payload: dict[str, object] | None, error: str) -> DoctorCheck:
    name = "Backend readiness (/api/v1/health/ready)"
    if status_code == 0:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"backend is not reachable: {error}",
            fix="Start the service: myrm service start",
        )
    if status_code != 200:
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail=f"HTTP {status_code}: {error or 'request failed'}")
    if payload is None:
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail=f"malformed readiness payload: {error}")
    ready = payload.get("ready")
    checks = payload.get("checks")
    if not isinstance(ready, bool) or not isinstance(checks, dict) or not checks:
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail="malformed readiness payload: missing ready/checks")
    failed = sorted(str(key) for key, value in checks.items() if value is not True)
    rendered = ", ".join(f"{key}={'ok' if value is True else 'fail'}" for key, value in sorted(checks.items()))
    if ready is not True or failed:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"not ready (ready={ready}; failed: {', '.join(failed) or 'none'}; {rendered})",
            fix="Inspect the backend log for the failed readiness checks",
        )
    return DoctorCheck(name=name, status=CheckStatus.OK, detail=f"ready ({rendered})")


def evaluate_tailscale(info: object, error: str) -> DoctorCheck:
    name = "Tailscale"
    if error:
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail=f"probe failed: {error}")
    installed = bool(getattr(info, "installed", False))
    running = bool(getattr(info, "running", False))
    if not installed:
        return DoctorCheck(name=name, status=CheckStatus.OK, detail="not installed (optional)")
    if not running:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail="installed but not running",
            fix="Start Tailscale or run: tailscale up",
        )
    ips = tuple(getattr(info, "ips", ()) or ())
    fqdn = getattr(info, "fqdn", None)
    serve_url = getattr(info, "serve_url", None)
    detail = f"running (ip={ips[0] if ips else 'unknown'}"
    if fqdn:
        detail += f", fqdn={fqdn}"
    if serve_url:
        detail += f", serve={serve_url}"
    detail += ")"
    return DoctorCheck(name=name, status=CheckStatus.OK, detail=detail)


def evaluate_tunnel(status_code: int, payload: dict[str, object] | None, error: str) -> DoctorCheck:
    name = "Cloudflare tunnel"
    if status_code == 0:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"status endpoint unreachable: {error}",
            fix="Ensure the service is running: myrm service status",
        )
    if status_code != 200 or payload is None:
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail=f"status request failed (HTTP {status_code}): {error}")
    data = payload.get("data")
    if not isinstance(data, dict):
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail="malformed tunnel status payload")
    state = str(data.get("state", "unknown"))
    if state == "error":
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"tunnel error: {str(data.get('error') or 'unknown error')}",
            fix="Stop and restart the tunnel after fixing cloudflared",
        )
    if state in {"running", "starting"}:
        return DoctorCheck(
            name=name,
            status=CheckStatus.OK,
            detail=f"{state} ({str(data.get('publicUrl') or 'no public URL yet')})",
        )
    return DoctorCheck(name=name, status=CheckStatus.OK, detail="not enabled (optional)")


def evaluate_backup(data_dir: Path, *, now: datetime) -> DoctorCheck:
    name = "Full-instance backup age"
    paths = ArchivePaths(data_dir)
    if not (paths.state_dir / "data.db").is_file() and not paths.root.is_dir():
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"data directory is not initialized: {data_dir}",
            fix="Start the service once before running doctor",
        )
    store = AutoBackupStore(paths)
    settings, state = store.load()
    if not settings.enabled:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail="scheduled full-instance backup is disabled",
            fix="Enable scheduled backup in Settings or run a full-instance export",
        )
    directory = destination_path(paths, settings.directory)
    try:
        backups = list_backups(directory, store.tag())
    except OSError as exc:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"backup folder is unreadable ({directory}): {exc}",
            fix="Reconnect the backup folder or choose another folder in Settings",
        )
    last = last_backup(backups, now)
    if last is None:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"no complete backup found in {directory}",
            fix="Run a full-instance backup now or wait for the next scheduled run",
        )
    age = now - last.created_at
    max_age = settings.frequency.interval * BACKUP_STALE_FACTOR
    age_text = _format_age(age.total_seconds())
    if state.consecutive_failures > 0:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=(
                f"latest backup is {age_text} old but the last {state.consecutive_failures} "
                f"scheduled attempt(s) failed ({state.last_error_code or 'unknown'})"
            ),
            fix="Inspect auto-backup settings and the destination folder",
        )
    if age > max_age:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=f"latest backup is {age_text} old (limit {_format_age(max_age.total_seconds())})",
            fix="Check the scheduler and backup folder, then run a backup",
        )
    return DoctorCheck(name=name, status=CheckStatus.OK, detail=f"latest backup is {age_text} old ({last.name})")


def evaluate_disk(data_dir: Path) -> DoctorCheck:
    name = "Data disk"
    target = data_dir if data_dir.exists() else data_dir.parent
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        return DoctorCheck(name=name, status=CheckStatus.FAIL, detail=f"cannot read disk usage for {target}: {exc}")
    used_percent = (usage.used / usage.total * 100.0) if usage.total else 100.0
    free_gib = usage.free / 1024**3
    detail = f"{used_percent:.1f}% used on {target} ({free_gib:.1f} GiB free)"
    if used_percent >= DISK_FAIL_PERCENT or usage.free < DISK_MIN_FREE_BYTES:
        return DoctorCheck(
            name=name,
            status=CheckStatus.FAIL,
            detail=detail,
            fix="Free disk space or relocate the data directory",
        )
    return DoctorCheck(name=name, status=CheckStatus.OK, detail=detail)


def _format_age(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / 86400:.1f}d"


async def _probe_tailscale() -> tuple[object, str]:
    try:
        from app.remote_access.tailscale_service import probe_tailscale_status

        return await probe_tailscale_status(), ""
    except Exception as exc:  # probe boundary: doctor reports the failure instead of crashing
        return None, str(exc)


async def collect_host_checks(
    context: ServiceContext,
    *,
    manager: ServiceManager | None = None,
    now: datetime | None = None,
) -> list[DoctorCheck]:
    manager = manager or ServiceManager(context)
    current_time = now or datetime.now(UTC)
    status = manager.status()
    if not status.installed:
        service_check = DoctorCheck(
            name="Service unit",
            status=CheckStatus.FAIL,
            detail=f"not installed ({status.unit_path})",
            fix="myrm service install",
        )
    elif not status.running:
        service_check = DoctorCheck(
            name="Service unit",
            status=CheckStatus.FAIL,
            detail=f"installed at {status.unit_path} but not running ({status.detail})",
            fix="myrm service start",
        )
    elif not status.healthy:
        service_check = DoctorCheck(
            name="Service unit",
            status=CheckStatus.FAIL,
            detail=f"running but identity/health check failed ({status.detail})",
            fix="myrm service restart",
        )
    else:
        service_check = DoctorCheck(
            name="Service unit",
            status=CheckStatus.OK,
            detail=f"running (pid={status.pid}, port={status.port}, {status.unit_path})",
        )

    port = status.port
    data_dir = Path(status.data_dir)
    ready_url = f"http://127.0.0.1:{port}/api/v1/health/ready"
    code, ready_payload, ready_error = await asyncio.to_thread(_read_url_json, ready_url)
    readiness_check = evaluate_readiness(code, ready_payload, ready_error)

    tunnel_url = f"http://127.0.0.1:{port}/api/v1/remote-access/tunnel/status"
    tunnel_code, tunnel_payload, tunnel_error = await asyncio.to_thread(_read_url_json, tunnel_url)
    tunnel_check = evaluate_tunnel(tunnel_code, tunnel_payload, tunnel_error)

    tailscale_info, tailscale_error = await _probe_tailscale()
    tailscale_check = evaluate_tailscale(tailscale_info, tailscale_error)

    backup_check = await asyncio.to_thread(evaluate_backup, data_dir, now=current_time)
    disk_check = await asyncio.to_thread(evaluate_disk, data_dir)
    return [service_check, readiness_check, tailscale_check, tunnel_check, backup_check, disk_check]


def format_checks(checks: list[DoctorCheck]) -> str:
    lines: list[str] = []
    for check in checks:
        marker = "OK" if check.status is CheckStatus.OK else "FAIL"
        line = f"[{marker}] {check.name}: {check.detail}"
        if check.fix:
            line += f" — fix: {check.fix}"
        lines.append(line)
    return "\n".join(lines)


async def _browser_doctor() -> tuple[bool, str]:
    try:
        from myrm_agent_harness.toolkits.browser.doctor import format_report, run_doctor

        report = await run_doctor()
        return bool(report.overall_healthy), format_report(report)
    except Exception as exc:  # doctor boundary: surface the failure instead of crashing
        return False, f"Browser doctor failed: {exc}"


async def run_doctor(context: ServiceContext) -> int:
    browser_ok, browser_text = await _browser_doctor()
    print(browser_text)
    host_checks = await collect_host_checks(context)
    print("\nHost checks:")
    print(format_checks(host_checks))
    host_ok = all(check.status is CheckStatus.OK for check in host_checks)
    return 0 if browser_ok and host_ok else 1


__all__ = [
    "collect_host_checks",
    "evaluate_backup",
    "evaluate_disk",
    "evaluate_readiness",
    "evaluate_tailscale",
    "evaluate_tunnel",
    "format_checks",
    "run_doctor",
]
