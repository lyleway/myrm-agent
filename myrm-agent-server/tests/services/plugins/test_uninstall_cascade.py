"""Plugin teardown: the cron cascade, the bundled-file failure paths and the server-name guard of ``_uninstall``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from myrm_agent_harness.toolkits.cron.types import JobStatus

from app.services.plugins._uninstall import _plugin_dir_exists, uninstall_plugin

_PLUGIN = "demo-plugin"
_SERVER = "pdf-server"


def _job(job_id: str, name: str, prompt: str | None, status: JobStatus = JobStatus.ACTIVE) -> SimpleNamespace:
    return SimpleNamespace(id=job_id, name=name, prompt=prompt, status=status)


def _cron_manager(jobs: list[SimpleNamespace], *, undeletable: frozenset[str] = frozenset()) -> SimpleNamespace:
    return SimpleNamespace(
        list_jobs=AsyncMock(return_value=jobs),
        delete_job=AsyncMock(side_effect=lambda job_id: job_id not in undeletable),
        update_job=AsyncMock(return_value=None),
    )


@contextmanager
def _installed_plugin(
    tmp_path: Path,
    cron: SimpleNamespace,
    *,
    unbind: AsyncMock | None = None,
    remove_files: MagicMock | None = None,
) -> Iterator[None]:
    """One installed plugin with one MCP server, every collaborator of the teardown replaced."""
    stored = SimpleNamespace(
        value={"mcpConfigs": [{"name": _SERVER, "extra_params": {"plugin_name": _PLUGIN}}]},
        unreadable=False,
    )
    config_service = SimpleNamespace(get=AsyncMock(return_value=stored), set=AsyncMock())
    with (
        patch("app.services.config.service.config_service", config_service),
        patch("app.services.plugins._mcp_persist._unbind_plugin_from_agents", unbind or AsyncMock(return_value=0)),
        patch("app.core.cron.adapters.setup.get_cron_manager", return_value=cron),
        patch(
            "app.core.skills.store.evolution_store.get_evolution_skill_store_db_path",
            return_value=tmp_path / "skills.db",
        ),
        patch("app.services.plugins._plugin_files.remove_plugin_files", remove_files or MagicMock(return_value=False)),
    ):
        yield


async def test_cron_cascade_deletes_plugin_jobs_and_pauses_only_active_referrers(tmp_path: Path) -> None:
    cron = _cron_manager(
        [
            _job("own", "Demo-Plugin nightly", "run"),
            _job("stuck", f"{_SERVER} cleanup", "run"),
            _job("active-ref", "report", f"call a tool of {_SERVER}"),
            _job("paused-ref", "digest", f"summarise {_PLUGIN}", JobStatus.PAUSED),
            _job("unrelated", "backup", None),
        ],
        undeletable=frozenset({"stuck"}),
    )

    with _installed_plugin(tmp_path, cron):
        result = await uninstall_plugin(_PLUGIN)

    assert [call.args[0] for call in cron.delete_job.await_args_list] == ["own", "stuck"]
    assert result["purged_cron_jobs"] == 1
    cron.update_job.assert_awaited_once()
    job_id, patch_ = cron.update_job.await_args.args
    assert job_id == "active-ref"
    assert patch_.status is JobStatus.PAUSED
    assert result["paused_cron_jobs"] == 1


async def test_a_failing_cron_manager_does_not_stop_the_file_removal(tmp_path: Path) -> None:
    cron = _cron_manager([])
    cron.list_jobs.side_effect = RuntimeError("scheduler down")

    with _installed_plugin(tmp_path, cron, remove_files=MagicMock(return_value=True)):
        result = await uninstall_plugin(_PLUGIN)

    assert result["purged_cron_jobs"] == 0
    assert result["paused_cron_jobs"] == 0
    assert result["removed_files"] is True


async def test_a_failing_file_removal_is_reported_as_not_removed(tmp_path: Path) -> None:
    with _installed_plugin(tmp_path, _cron_manager([]), remove_files=MagicMock(side_effect=OSError("busy"))):
        result = await uninstall_plugin(_PLUGIN)

    assert result["removed_servers"] == 1
    assert result["removed_files"] is False


async def test_a_listing_without_a_server_list_unbinds_nothing(tmp_path: Path) -> None:
    unbind = AsyncMock(return_value=0)
    listing = [{"name": _PLUGIN, "servers": _SERVER}]

    with (
        _installed_plugin(tmp_path, _cron_manager([]), unbind=unbind),
        patch("app.services.plugins._uninstall.list_installed_plugins", AsyncMock(return_value=listing)),
    ):
        await uninstall_plugin(_PLUGIN)

    unbind.assert_awaited_once_with([])


def test_bundled_file_probe_refuses_unsafe_names() -> None:
    assert _plugin_dir_exists("../important_dir") is False


def test_bundled_file_probe_reports_a_failed_lookup_as_missing() -> None:
    failing = MagicMock(side_effect=RuntimeError("no store"))
    with patch("app.core.skills.store.evolution_store.get_evolution_skill_store_db_path", failing):
        assert _plugin_dir_exists(_PLUGIN) is False
