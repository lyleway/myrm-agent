"""Host doctor checks: readiness contract, optional components, backup age and disk watermarks."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.instance_archive.auto_backup.destination import destination_path
from app.services.instance_archive.auto_backup.models import Frequency
from app.services.instance_archive.auto_backup.retention import backup_name
from app.services.instance_archive.auto_backup.store import AutoBackupStore
from app.services.instance_archive.models import ArchivePaths
from app.services.system_service import doctor
from app.services.system_service.models import CheckStatus, ServiceStatus

from .conftest import make_context


def test_readiness_requires_ready_true_and_all_checks_true() -> None:
    ok = doctor.evaluate_readiness(200, {"ready": True, "checks": {"database": True, "qdrant": True}}, "")
    assert ok.status is CheckStatus.OK

    not_ready = doctor.evaluate_readiness(200, {"ready": False, "checks": {"database": True, "qdrant": False}}, "")
    assert not_ready.status is CheckStatus.FAIL
    assert "qdrant" in not_ready.detail

    mismatch = doctor.evaluate_readiness(200, {"ready": True, "checks": {"database": False}}, "")
    assert mismatch.status is CheckStatus.FAIL
    assert "database" in mismatch.detail

    malformed = doctor.evaluate_readiness(200, {"ready": True}, "")
    assert malformed.status is CheckStatus.FAIL
    assert "malformed" in malformed.detail

    unreachable = doctor.evaluate_readiness(0, None, "connection refused")
    assert unreachable.status is CheckStatus.FAIL
    assert "not reachable" in unreachable.detail


def test_tailscale_optional_states_and_running_detail() -> None:
    absent = doctor.evaluate_tailscale(SimpleNamespace(installed=False, running=False), "")
    assert absent.status is CheckStatus.OK
    assert "optional" in absent.detail

    stopped = doctor.evaluate_tailscale(SimpleNamespace(installed=True, running=False), "")
    assert stopped.status is CheckStatus.FAIL
    assert stopped.fix is not None

    running = doctor.evaluate_tailscale(
        SimpleNamespace(installed=True, running=True, ips=("100.1.2.3",), fqdn="host.tail.ts.net", serve_url="https://host.tail.ts.net"),
        "",
    )
    assert running.status is CheckStatus.OK
    assert "100.1.2.3" in running.detail

    failed = doctor.evaluate_tailscale(None, "timeout")
    assert failed.status is CheckStatus.FAIL


def test_tunnel_status_states() -> None:
    assert doctor.evaluate_tunnel(200, {"data": {"state": "stopped"}}, "").status is CheckStatus.OK
    assert doctor.evaluate_tunnel(200, {"data": {"state": "running", "publicUrl": "https://x.trycloudflare.com"}}, "").status is CheckStatus.OK
    error = doctor.evaluate_tunnel(200, {"data": {"state": "error", "error": "boom"}}, "")
    assert error.status is CheckStatus.FAIL
    assert "boom" in error.detail
    assert doctor.evaluate_tunnel(0, None, "connection refused").status is CheckStatus.FAIL
    assert doctor.evaluate_tunnel(200, {"data": "bad"}, "").status is CheckStatus.FAIL
    assert doctor.evaluate_tunnel(500, None, "server error").status is CheckStatus.FAIL


def test_backup_age_reports_disabled_missing_healthy_stale_and_failures(tmp_path: Path) -> None:
    paths = ArchivePaths(tmp_path)
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    (paths.state_dir / "data.db").write_text("x", encoding="utf-8")
    now = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)

    assert doctor.evaluate_backup(tmp_path, now=now).status is CheckStatus.FAIL

    store = AutoBackupStore(paths)
    store.save_settings(store.load()[0].__class__(enabled=True, frequency=Frequency.DAILY))
    assert doctor.evaluate_backup(tmp_path, now=now).status is CheckStatus.FAIL

    directory = destination_path(paths, None)
    directory.mkdir(parents=True, exist_ok=True)
    tag = store.tag()
    old_name = backup_name(now - timedelta(hours=6), tag)
    (directory / old_name).write_bytes(b"backup")
    healthy = doctor.evaluate_backup(tmp_path, now=now)
    assert healthy.status is CheckStatus.OK
    assert old_name in healthy.detail

    (directory / old_name).unlink()
    stale_name = backup_name(now - timedelta(days=5), tag)
    (directory / stale_name).write_bytes(b"older")
    stale = doctor.evaluate_backup(tmp_path, now=now)
    assert stale.status is CheckStatus.FAIL
    assert "old" in stale.detail

    (directory / old_name).write_bytes(b"backup")
    settings, state = store.load()
    store.save_state(state.__class__(last_attempt_at=now, consecutive_failures=2, last_error_code="backup_write_failed"))
    failed = doctor.evaluate_backup(tmp_path, now=now)
    assert failed.status is CheckStatus.FAIL
    assert "backup_write_failed" in failed.detail
    assert settings.enabled is True


def test_disk_watermark_uses_free_space_and_percent_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    usage_ok = shutil._ntuple_diskusage(100 * 1024**3, 40 * 1024**3, 60 * 1024**3)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage_ok)
    assert doctor.evaluate_disk(tmp_path).status is CheckStatus.OK

    usage_full = shutil._ntuple_diskusage(100 * 1024**3, 95 * 1024**3, 5 * 1024**3)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage_full)
    full = doctor.evaluate_disk(tmp_path)
    assert full.status is CheckStatus.FAIL
    assert "95.0%" in full.detail

    usage_low = shutil._ntuple_diskusage(100 * 1024**3, 50 * 1024**3, 512 * 1024**2)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage_low)
    low = doctor.evaluate_disk(tmp_path)
    assert low.status is CheckStatus.FAIL
    assert "GiB free" in low.detail


@pytest.mark.asyncio
async def test_collect_host_checks_items_and_all_green(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = make_context(tmp_path, "macos")
    status = ServiceStatus(
        platform="macos",
        installed=True,
        loaded=True,
        running=True,
        unit_path=str(context.unit_path()),
        port=context.port,
        data_dir=str(context.data_dir),
        pid=123,
        identity_live=True,
        healthy=True,
        detail="running",
    )

    class FakeManager:
        def status(self) -> ServiceStatus:
            return status

    def fake_url(url: str, timeout: float = 2.0) -> tuple[int, dict[str, object] | None, str]:
        if url.endswith("/health/ready"):
            return 200, {"ready": True, "checks": {"database": True, "qdrant": True, "graph_db": True}}, ""
        return 200, {"data": {"state": "stopped"}}, ""

    async def fake_tailscale() -> tuple[object, str]:
        return SimpleNamespace(installed=False, running=False), ""

    context.data_dir.mkdir(parents=True, exist_ok=True)
    (context.data_dir / "data.db").write_text("x", encoding="utf-8")
    paths = ArchivePaths(context.data_dir)
    store = AutoBackupStore(paths)
    settings, _ = store.load()
    store.save_settings(settings.__class__(enabled=True, frequency=Frequency.DAILY))
    directory = destination_path(paths, None)
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    (directory / backup_name(now - timedelta(hours=1), store.tag())).write_bytes(b"backup")

    monkeypatch.setattr(doctor, "_read_url_json", fake_url)
    monkeypatch.setattr(doctor, "_probe_tailscale", fake_tailscale)
    usage = shutil._ntuple_diskusage(100 * 1024**3, 40 * 1024**3, 60 * 1024**3)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage)

    checks = await doctor.collect_host_checks(context, manager=FakeManager(), now=now)  # type: ignore[arg-type]
    assert [check.name for check in checks] == [
        "Service unit",
        "Backend readiness (/api/v1/health/ready)",
        "Tailscale",
        "Cloudflare tunnel",
        "Full-instance backup age",
        "Data disk",
    ]
    assert all(check.status is CheckStatus.OK for check in checks)
    assert "OK" in doctor.format_checks(checks)


@pytest.mark.asyncio
async def test_non_service_doctor_skips_strict_service_and_disabled_backup_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = make_context(tmp_path, "macos")
    status = ServiceStatus(
        platform="macos",
        installed=False,
        loaded=False,
        running=False,
        unit_path=str(context.unit_path()),
        port=context.port,
        data_dir=str(context.data_dir),
        pid=None,
        identity_live=False,
        healthy=False,
        detail="not installed",
    )

    class FakeManager:
        def status(self) -> ServiceStatus:
            return status

    def fake_url(url: str, timeout: float = 2.0) -> tuple[int, dict[str, object] | None, str]:
        return 0, None, "connection refused"

    async def fake_tailscale() -> tuple[object, str]:
        return SimpleNamespace(installed=False, running=False), ""

    monkeypatch.setattr(doctor, "_read_url_json", fake_url)
    monkeypatch.setattr(doctor, "_probe_tailscale", fake_tailscale)
    usage = shutil._ntuple_diskusage(100 * 1024**3, 40 * 1024**3, 60 * 1024**3)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage)

    checks = await doctor.collect_host_checks(context, manager=FakeManager(), strict_host=None)  # type: ignore[arg-type]
    by_name = {check.name: check for check in checks}
    assert by_name["Service unit"].status is CheckStatus.SKIP
    assert by_name["Backend readiness (/api/v1/health/ready)"].status is CheckStatus.SKIP
    assert by_name["Cloudflare tunnel"].status is CheckStatus.SKIP
    assert by_name["Full-instance backup age"].status is CheckStatus.SKIP
    assert by_name["Data disk"].status is CheckStatus.OK
    assert not any(check.status is CheckStatus.FAIL for check in checks)
    assert "[SKIP]" in doctor.format_checks(checks)

    strict_checks = await doctor.collect_host_checks(context, manager=FakeManager(), strict_host=True)  # type: ignore[arg-type]
    assert any(check.status is CheckStatus.FAIL for check in strict_checks)


@pytest.mark.asyncio
async def test_run_doctor_non_service_can_pass_with_skips(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.services.system_service.models import DoctorCheck

    context = make_context(tmp_path, "macos")

    async def fake_browser() -> tuple[bool, str]:
        return True, "browser ok"

    async def fake_host(_context: object, *, strict_host: bool | None = None) -> list[DoctorCheck]:
        assert strict_host is None
        return [DoctorCheck(name="Service unit", status=CheckStatus.SKIP, detail="not installed")]

    monkeypatch.setattr(doctor, "_browser_doctor", fake_browser)
    monkeypatch.setattr(doctor, "collect_host_checks", fake_host)
    assert await doctor.run_doctor(context, strict_host=None) == 0
