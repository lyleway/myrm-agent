"""ServiceManager command sequences, status parsing and platform boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.system_service.identity import publish_service_identity
from app.services.system_service.manager import (
    ServiceError,
    ServiceManager,
    detect_platform,
    resolve_service_context,
)
from app.services.system_service.models import SERVICE_LABEL, SERVICE_UNIT

from .conftest import FakeRunner, completed, make_context


def _healthy_fetcher(port: int) -> dict[str, object]:
    from app.services.system_service.identity import current_service_identity_summary

    return {"status": "healthy", "service_identity": current_service_identity_summary()}


def test_macos_install_start_restart_stop_uninstall_sequences(tmp_path: Path) -> None:
    context = make_context(tmp_path, "macos")
    runner = FakeRunner()
    manager = ServiceManager(context, runner=runner, health_fetcher=_healthy_fetcher)

    outcome = manager.install()
    assert outcome.status.installed is True
    unit = context.unit_path()
    assert unit.is_file()
    assert str(unit) == str(context.home / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist")
    assert any(call == ["launchctl", "bootstrap", "gui/501", str(unit)] for call in runner.calls)
    assert ["launchctl", "enable", f"gui/501/{SERVICE_LABEL}"] in runner.calls

    runner.calls.clear()
    publish_service_identity(data_dir=context.data_dir, host="127.0.0.1", port=context.port)
    status = manager.status()
    assert status.installed and status.loaded and status.running and status.healthy
    assert status.pid == 123

    runner.calls.clear()
    manager.start()
    assert ["launchctl", "print", f"gui/501/{SERVICE_LABEL}"] in runner.calls
    assert not any(call[:2] == ["launchctl", "kickstart"] for call in runner.calls)
    runner.calls.clear()
    manager.restart()
    assert ["launchctl", "kickstart", "-k", f"gui/501/{SERVICE_LABEL}"] in runner.calls
    runner.calls.clear()
    manager.stop()
    assert ["launchctl", "bootout", f"gui/501/{SERVICE_LABEL}"] in runner.calls
    runner.calls.clear()
    manager.uninstall()
    assert not unit.exists()


def test_macos_failures_surface_not_installed_and_command_errors(tmp_path: Path) -> None:
    context = make_context(tmp_path, "macos")
    manager = ServiceManager(context, runner=FakeRunner(), health_fetcher=_healthy_fetcher)
    with pytest.raises(ServiceError, match="not installed"):
        manager.start()

    failing = FakeRunner({("launchctl", "bootstrap", "gui/501", str(context.unit_path())): completed([], 5, "", "denied")})
    failing_manager = ServiceManager(context, runner=failing, health_fetcher=_healthy_fetcher)
    with pytest.raises(ServiceError, match="launchctl bootstrap failed"):
        failing_manager.install()


def test_linux_install_checks_linger_and_uses_user_systemd(tmp_path: Path) -> None:
    context = make_context(tmp_path, "linux")
    runner = FakeRunner({("loginctl", "show-user", "tester", "-p", "Linger", "--value"): completed([], 0, "no\n")})
    manager = ServiceManager(context, runner=runner, health_fetcher=_healthy_fetcher)

    outcome = manager.install()
    assert outcome.status.installed is True
    assert context.unit_path() == context.home / ".config" / "systemd" / "user" / f"{SERVICE_UNIT}.service"
    assert ["systemctl", "--user", "daemon-reload"] in runner.calls
    assert ["systemctl", "--user", "enable", SERVICE_UNIT] in runner.calls
    assert ["systemctl", "--user", "restart", SERVICE_UNIT] in runner.calls
    assert any("enable-linger tester" in message for message in outcome.messages)

    runner.calls.clear()
    manager.restart()
    assert ["systemctl", "--user", "restart", SERVICE_UNIT] in runner.calls
    runner.calls.clear()
    manager.stop()
    assert ["systemctl", "--user", "stop", SERVICE_UNIT] in runner.calls
    runner.calls.clear()
    manager.uninstall()
    assert ["systemctl", "--user", "disable", "--now", SERVICE_UNIT] in runner.calls
    assert not context.unit_path().exists()


def test_install_requires_launcher_and_frontend_dist(tmp_path: Path) -> None:
    context = make_context(tmp_path, "macos")
    context.project_root.joinpath("myrm-agent-frontend", "dist", "index.html").unlink()
    manager = ServiceManager(context, runner=FakeRunner(), health_fetcher=_healthy_fetcher)
    with pytest.raises(ServiceError, match="Frontend build not found"):
        manager.install()

    context2 = make_context(tmp_path / "b", "macos")
    context2.script_path.unlink()
    manager2 = ServiceManager(context2, runner=FakeRunner(), health_fetcher=_healthy_fetcher)
    with pytest.raises(ServiceError, match="Service launcher not found"):
        manager2.install()


def test_stop_clears_a_stale_service_owner_record(tmp_path: Path) -> None:
    import json

    from app.services.system_service.models import SERVICE_KIND, SERVICE_OWNER_FILE, SERVICE_SCHEMA

    context = make_context(tmp_path, "macos")
    context.data_dir.mkdir(parents=True, exist_ok=True)
    owner = context.data_dir / SERVICE_OWNER_FILE
    owner.write_text(
        json.dumps(
            {
                "schema": SERVICE_SCHEMA,
                "kind": SERVICE_KIND,
                "pid": 999_999_999,
                "boot": 1.0,
                "started": 1.0,
                "host": "127.0.0.1",
                "port": context.port,
                "data_dir": str(context.data_dir.resolve()),
                "instance_id": "stale",
            }
        ),
        encoding="utf-8",
    )
    manager = ServiceManager(context, runner=FakeRunner(), health_fetcher=_healthy_fetcher)
    manager.stop()
    assert not owner.exists()


def test_start_fails_when_service_exits_immediately(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.system_service import manager as manager_module

    monkeypatch.setattr(manager_module, "STARTUP_PROBE_SECONDS", 0.15)
    monkeypatch.setattr(manager_module, "STARTUP_STABILITY_SECONDS", 0.01)
    context = make_context(tmp_path, "macos")
    unit = context.unit_path()
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("plist", encoding="utf-8")
    runner = FakeRunner(
        {
            ("launchctl", "print", f"gui/501/{SERVICE_LABEL}"): completed(
                [], 0, "state = not running\n", ""
            )
        }
    )
    manager = ServiceManager(context, runner=runner, health_fetcher=_healthy_fetcher)
    with pytest.raises(ServiceError, match="exited during startup"):
        manager.start()
    assert ["launchctl", "kickstart", f"gui/501/{SERVICE_LABEL}"] in runner.calls


def test_platform_resolution_and_unsupported_platform(tmp_path: Path) -> None:
    assert detect_platform() in {"macos", "linux"}
    context = resolve_service_context(data_dir=str(tmp_path / "data"), port=25808, home=tmp_path / "home", platform="macos")
    assert context.platform == "macos"
    assert context.data_dir == (tmp_path / "data").resolve()
    with pytest.raises(ServiceError, match="only supported on macOS and Linux"):
        resolve_service_context(platform="windows")
    with pytest.raises(ServiceError, match="Invalid service port"):
        resolve_service_context(data_dir=str(tmp_path / "data"), port=70000, platform="macos")
