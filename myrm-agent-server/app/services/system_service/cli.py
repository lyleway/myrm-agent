"""Command-line entry for `myrm service ...` and `myrm doctor`.

[INPUT]
- argv from scripts/myrm (POS: service install/start/stop/restart/status/uninstall/access and doctor)

[OUTPUT]
- Process exit code: 0 success/all checks green, non-zero on failure or any failed doctor item

[POS]
Thin CLI over ServiceManager and doctor; never shells out from itself and never prints credentials in normal service
commands. `access` is the explicit local authorized operation for retrieving the local WebUI URL (and pending setup
link if one exists), replacing credentials in daemon logs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

from .doctor import run_doctor
from .identity import read_service_record, record_is_live
from .manager import (
    OperationOutcome,
    ServiceContext,
    ServiceError,
    ServiceManager,
    resolve_service_context,
)
from .models import ServiceStatus
from .units import parse_unit_data_dir, parse_unit_port


def _format_status(status: ServiceStatus) -> str:
    lines = [
        f"Platform: {status.platform}",
        f"Unit: {status.unit_path}",
        f"Installed: {'yes' if status.installed else 'no'}",
        f"Running: {'yes' if status.running else 'no'}",
        f"PID: {status.pid if status.pid is not None else '-'}",
        f"Port: {status.port}",
        f"Data dir: {status.data_dir}",
        f"Identity live: {'yes' if status.identity_live else 'no'}",
        f"Healthy: {'yes' if status.healthy else 'no'}",
        f"Detail: {status.detail}",
    ]
    return "\n".join(lines)


def _print_outcome(outcome: OperationOutcome) -> None:
    for message in outcome.messages:
        print(message)
    print(_format_status(outcome.status))


def _access_url(context: ServiceContext) -> str:
    data_dir = parse_unit_data_dir(context.unit_path(), context.platform) or context.data_dir
    record = read_service_record(data_dir)
    if record is not None and record_is_live(record):
        port = record.port
    else:
        port = parse_unit_port(context.unit_path(), context.platform) or context.port
    base = f"http://127.0.0.1:{port}/"
    pending = data_dir / "webui" / "pending_setup.json"
    try:
        raw = json.loads(pending.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base
    token = raw.get("token")
    expires_at = raw.get("expires_at")
    if not isinstance(token, str) or not token:
        return base
    if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)) or float(expires_at) <= time.time():
        return base
    admin = data_dir / "webui" / "admin.json"
    page = "login" if admin.is_file() and admin.stat().st_size > 0 else "setup"
    return f"{base}auth/{page}?token={token}"


def _add_data_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Data directory of the instance (defaults to MYRM_DATA_DIR or ~/.myrm)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="myrm service", description="Manage the Myrm local 7x24 user service")
    sub = parser.add_subparsers(dest="command", required=True)

    install = sub.add_parser("install", help="Install and start the user service unit")
    _add_data_dir(install)
    install.add_argument("--port", type=int, default=None, help="Fixed loopback port (default 25808)")

    for name, help_text in (
        ("start", "Start the installed service"),
        ("stop", "Stop the installed service"),
        ("restart", "Restart the installed service"),
        ("status", "Show service unit, process and health status"),
        ("uninstall", "Stop and remove the service unit"),
        ("access", "Print the local WebUI URL (and pending setup link if present)"),
    ):
        sub_parser = sub.add_parser(name, help=help_text)
        _add_data_dir(sub_parser)

    doctor = sub.add_parser("doctor", help="Aggregate browser, service, readiness, remote, backup and disk checks")
    _add_data_dir(doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    data_dir = getattr(args, "data_dir", None)
    if args.command == "doctor":
        try:
            context = resolve_service_context(data_dir=data_dir)
        except ServiceError as exc:
            print(f"❌ {exc}", file=sys.stderr)
            return 1
        return asyncio.run(run_doctor(context))

    try:
        context = resolve_service_context(
            data_dir=data_dir,
            port=getattr(args, "port", None),
        )
        manager = ServiceManager(context)
        if args.command == "install":
            outcome = manager.install()
            _print_outcome(outcome)
            return 0
        if args.command == "uninstall":
            outcome = manager.uninstall()
            _print_outcome(outcome)
            return 0
        if args.command == "start":
            outcome = manager.start()
            _print_outcome(outcome)
            return 0
        if args.command == "stop":
            outcome = manager.stop()
            _print_outcome(outcome)
            return 0
        if args.command == "restart":
            outcome = manager.restart()
            _print_outcome(outcome)
            return 0
        if args.command == "status":
            status = manager.status()
            print(_format_status(status))
            return 0 if status.running else 1
        if args.command == "access":
            print(_access_url(context))
            return 0
    except ServiceError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    parser.print_help()
    return 2


__all__ = ["main"]
