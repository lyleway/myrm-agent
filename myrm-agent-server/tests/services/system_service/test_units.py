"""Unit rendering and configured-port parsing for macOS/local units."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.system_service.models import DESKTOP_FRONTEND_PORT, SERVICE_LABEL, SERVICE_UNIT
from app.services.system_service.units import (
    ServiceSpec,
    parse_unit_data_dir,
    parse_unit_port,
    render_launchd_plist,
    render_systemd_unit,
    service_unit_path,
)


def _spec(tmp_path: Path, platform: str) -> ServiceSpec:
    return ServiceSpec(
        platform=platform,
        home=tmp_path / "home",
        project_root=tmp_path / "repo",
        script_path=tmp_path / "repo" / "scripts" / "myrm",
        data_dir=tmp_path / "data",
        port=25809,
    )


def test_launchd_is_user_level_foreground_wrapper_with_clean_exit_stop(tmp_path: Path) -> None:
    rendered = render_launchd_plist(_spec(tmp_path, "macos"))
    assert SERVICE_LABEL in rendered
    assert str(tmp_path / "repo" / "scripts" / "myrm") in rendered
    assert "_service-run" in rendered
    assert "MYRM_SERVICE_MODE" in rendered
    assert "MYRM_SERVICE_LAUNCHD" in rendered
    assert str(tmp_path / "data") in rendered
    assert "25809" in rendered
    assert str(DESKTOP_FRONTEND_PORT) in rendered
    assert "<key>KeepAlive</key>" in rendered
    assert "<key>SuccessfulExit</key>" in rendered
    assert "<false/>" in rendered
    assert "<key>ThrottleInterval</key>" in rendered
    assert "<integer>10</integer>" in rendered
    assert "/bin/bash" in rendered
    assert "StandardOutPath" in rendered
    assert service_unit_path("macos", tmp_path / "home") == tmp_path / "home" / "Library" / "LaunchAgents" / "com.myrm.agent.plist"


def test_systemd_is_user_unit_with_restart_policy_and_config_exit_stop(tmp_path: Path) -> None:
    rendered = render_systemd_unit(_spec(tmp_path, "linux"))
    assert "[Unit]" in rendered and "[Service]" in rendered and "[Install]" in rendered
    assert "_service-run" in rendered
    assert "MYRM_SERVICE_SYSTEMD=1" in rendered
    assert "Restart=on-failure" in rendered
    assert "RestartSec=5" in rendered
    assert "RestartPreventExitStatus=78" in rendered
    assert "KillMode=mixed" in rendered
    assert "WantedBy=default.target" in rendered
    assert "User=" not in rendered
    assert "sudo" not in rendered
    assert service_unit_path("linux", tmp_path / "home") == tmp_path / "home" / ".config" / "systemd" / "user" / f"{SERVICE_UNIT}.service"


def test_unit_paths_refuse_unsupported_platforms() -> None:
    with pytest.raises(ValueError):
        service_unit_path("windows", Path("/tmp"))
    with pytest.raises(ValueError):
        render_launchd_plist(_spec(Path("/tmp"), "linux"))
    with pytest.raises(ValueError):
        render_systemd_unit(_spec(Path("/tmp"), "macos"))


def test_parse_unit_port_reads_rendered_unit_and_rejects_missing(tmp_path: Path) -> None:
    for platform in ("macos", "linux"):
        spec = _spec(tmp_path, platform)
        unit_path = tmp_path / f"{platform}.unit"
        unit_path.write_text(
            render_launchd_plist(spec) if platform == "macos" else render_systemd_unit(spec),
            encoding="utf-8",
        )
        assert parse_unit_port(unit_path, platform) == 25809
        assert parse_unit_data_dir(unit_path, platform) == (tmp_path / "data")

    missing = tmp_path / "missing"
    assert parse_unit_port(missing, "linux") is None
    assert parse_unit_port(missing, "windows") is None
    assert parse_unit_data_dir(missing, "linux") is None
