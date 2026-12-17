"""Plugin teardown (``_uninstall``).

Covers the cron cascade (pause only, whole-word name matching), the bundled-file failure paths and the server-name
guard.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.cron.types import JobStatus

from app.services.plugins._uninstall import _compile_name_matcher, _plugin_dir_exists, uninstall_plugin

_PLUGIN = "demo-plugin"
_SERVER = "pdf-server"


def _job(job_id: str, name: str, prompt: str | None, status: JobStatus = JobStatus.ACTIVE) -> SimpleNamespace:
    return SimpleNamespace(id=job_id, name=name, prompt=prompt, status=status)


def _cron_manager(jobs: list[SimpleNamespace]) -> SimpleNamespace:
    return SimpleNamespace(
        list_jobs=AsyncMock(return_value=jobs),
        delete_job=AsyncMock(return_value=True),
        update_job=AsyncMock(return_value=None),
    )


@contextmanager
def _installed_plugin(
    tmp_path: Path,
    cron: SimpleNamespace,
    *,
    server: str = _SERVER,
    unbind: AsyncMock | None = None,
    remove_files: MagicMock | None = None,
) -> Iterator[None]:
    """One installed plugin with one MCP server, every collaborator of the teardown replaced."""
    stored = SimpleNamespace(
        value={"mcpConfigs": [{"name": server, "extra_params": {"plugin_name": _PLUGIN}}]},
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


async def test_cron_cascade_pauses_active_jobs_that_mention_the_plugin_and_deletes_none(tmp_path: Path) -> None:
    cron = _cron_manager(
        [
            _job("by-plugin-name", "Demo-Plugin nightly", "run"),
            _job("by-server-name", f"{_SERVER} cleanup", "run"),
            _job("by-prompt", "report", f"call a tool of {_SERVER}"),
            _job("already-paused", "digest", f"summarise {_PLUGIN}", JobStatus.PAUSED),
            _job("finished", f"{_PLUGIN} one-off", "run", JobStatus.COMPLETED),
            _job("unrelated", "backup", None),
        ]
    )

    with _installed_plugin(tmp_path, cron):
        result = await uninstall_plugin(_PLUGIN)

    cron.delete_job.assert_not_awaited()
    paused = [(call.args[0], call.args[1].status) for call in cron.update_job.await_args_list]
    assert paused == [(job_id, JobStatus.PAUSED) for job_id in ("by-plugin-name", "by-server-name", "by-prompt")]
    assert result["paused_cron_jobs"] == ["Demo-Plugin nightly", f"{_SERVER} cleanup", "report"]


async def test_a_pause_that_fails_midway_still_reports_the_jobs_already_paused(tmp_path: Path) -> None:
    cron = _cron_manager([_job("first", "Demo-Plugin one", None), _job("second", "Demo-Plugin two", None)])
    cron.update_job.side_effect = [None, RuntimeError("store locked")]
    remove_files = MagicMock(return_value=True)

    with _installed_plugin(tmp_path, cron, remove_files=remove_files):
        result = await uninstall_plugin(_PLUGIN)

    assert result["paused_cron_jobs"] == ["Demo-Plugin one"]
    assert result["removed_files"] is True


@pytest.mark.parametrize(
    ("server", "jobs"),
    [
        (
            "ai",
            [
                _job("weather", "Daily weather digest", None),
                _job("mail", "Email triage", None),
                _job("notes", "Standup notes", "summarise the main topics"),
            ],
        ),
        ("time", [_job("bed", "Bedtime reminder", None)]),
    ],
)
async def test_a_server_name_inside_other_words_touches_no_job(tmp_path: Path, server: str, jobs: list[SimpleNamespace]) -> None:
    cron = _cron_manager(jobs)

    with _installed_plugin(tmp_path, cron, server=server):
        result = await uninstall_plugin(_PLUGIN)

    cron.delete_job.assert_not_awaited()
    cron.update_job.assert_not_awaited()
    assert result["paused_cron_jobs"] == []


@pytest.mark.parametrize(
    ("server", "name", "prompt"),
    [
        ("ai", "ai nightly", None),
        ("ai", "report", "call a tool of ai"),
        ("pdf-server", "pdf-server cleanup", None),
        ("microsoft_learn", "report", "ask Microsoft_Learn for the docs"),
        ("高德地图", "每日高德地图签到", None),
        ("高德地图", "report", "用高德地图查路线"),
    ],
)
async def test_ascii_names_match_whole_words_and_non_ascii_names_match_substrings(
    tmp_path: Path, server: str, name: str, prompt: str | None
) -> None:
    cron = _cron_manager([_job("job", name, prompt)])

    with _installed_plugin(tmp_path, cron, server=server):
        result = await uninstall_plugin(_PLUGIN)

    assert result["paused_cron_jobs"] == [name]


def test_an_empty_server_name_matches_no_job() -> None:
    matcher = _compile_name_matcher(_PLUGIN, [""])

    assert matcher.search("Email triage") is None
    assert matcher.search("Demo-Plugin nightly sync") is not None


async def test_a_failing_cron_manager_does_not_stop_the_file_removal(tmp_path: Path) -> None:
    cron = _cron_manager([])
    cron.list_jobs.side_effect = RuntimeError("scheduler down")

    with _installed_plugin(tmp_path, cron, remove_files=MagicMock(return_value=True)):
        result = await uninstall_plugin(_PLUGIN)

    assert result["paused_cron_jobs"] == []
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
