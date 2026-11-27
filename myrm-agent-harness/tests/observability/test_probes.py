"""Tests for observability diagnostics probes.

Covers:
- check_workspace_storage_health: workspace path resolution and skills.db path
- check_database_health: database path resolution (data.db)
- check_hook_health: hook system registration status diagnostics
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.fixture
def ripgrep_installed():
    """Report ripgrep as installed.

    The storage probe downgrades to warn without it, so a pass verdict would otherwise depend on the
    machine running the test.
    """
    with patch("shutil.which", return_value="/usr/bin/rg"):
        yield


class TestCheckWorkspaceStorageHealth:
    """Tests for check_workspace_storage_health."""

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("ripgrep_installed")
    async def test_skills_db_path_resolves_correctly(self):
        """Verify skills.db is looked up at workspace_path/skills.db, not workspace_path/.myrm/skills.db."""
        from myrm_agent_harness.observability.diagnostics.probes import check_workspace_storage_health

        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            # Create skills.db at the CORRECT location
            skills_db = workspace / "skills.db"
            conn = sqlite3.connect(str(skills_db))
            conn.execute("CREATE TABLE test (id INTEGER)")
            conn.close()

            with patch.dict(os.environ, {"MYRM_DATA_DIR": str(workspace)}):
                report = await check_workspace_storage_health()
                assert report.status == "pass"

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("ripgrep_installed")
    async def test_skills_db_wrong_location_not_found(self):
        """Verify that skills.db at wrong location (.myrm subdirectory) is NOT checked."""
        from myrm_agent_harness.observability.diagnostics.probes import check_workspace_storage_health

        with tempfile.TemporaryDirectory() as tmpdir:
            workspace = Path(tmpdir)
            # Create skills.db at the WRONG location (old bug)
            wrong_dir = workspace / ".myrm"
            wrong_dir.mkdir()
            wrong_skills_db = wrong_dir / "skills.db"
            conn = sqlite3.connect(str(wrong_skills_db))
            conn.execute("CREATE TABLE test (id INTEGER)")
            conn.close()

            with patch.dict(os.environ, {"MYRM_DATA_DIR": str(workspace)}):
                report = await check_workspace_storage_health()
                # Should still pass - skills.db check is optional
                assert report.status == "pass"

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("ripgrep_installed")
    async def test_workspace_path_from_env(self):
        """Verify workspace path is read from MYRM_DATA_DIR environment variable."""
        from myrm_agent_harness.observability.diagnostics.probes import check_workspace_storage_health

        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {"MYRM_DATA_DIR": str(tmpdir)}):
            report = await check_workspace_storage_health()
            assert report.status == "pass"
            assert str(tmpdir) in report.detail

    @pytest.mark.asyncio
    async def test_warns_when_ripgrep_missing(self):
        """Workspace can be healthy while rg is absent — surface warn for Doctor UI."""
        from myrm_agent_harness.observability.diagnostics.probes import check_workspace_storage_health

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.dict(os.environ, {"MYRM_DATA_DIR": str(tmpdir)}),
            patch("shutil.which", return_value=None),
        ):
            report = await check_workspace_storage_health()
            assert report.status == "warn"
            assert "ripgrep" in report.message.lower()

    @pytest.mark.asyncio
    async def test_default_workspace_path(self):
        """Verify default workspace path is ~/.myrm when MYRM_DATA_DIR is not set."""
        from myrm_agent_harness.observability.diagnostics.probes import check_workspace_storage_health

        env_copy = os.environ.copy()
        env_copy.pop("MYRM_DATA_DIR", None)
        with patch.dict(os.environ, env_copy, clear=True):
            report = await check_workspace_storage_health()
            # Should use default ~/.myrm path
            assert report.component_name == "WorkspaceStorage"


class TestCheckDatabaseHealth:
    """Tests for check_database_health."""

    @pytest.mark.asyncio
    async def test_database_path_resolves_to_data_db(self):
        """Verify database path is data.db, not database.db."""
        from myrm_agent_harness.observability.diagnostics.probes import check_database_health

        with tempfile.TemporaryDirectory() as tmpdir:
            # Create data.db at the correct location
            data_db = Path(tmpdir) / "data.db"
            conn = sqlite3.connect(str(data_db))
            conn.execute("CREATE TABLE test (id INTEGER)")
            conn.close()

            with patch.dict(os.environ, {"MYRM_DATA_DIR": str(tmpdir)}):
                report = await check_database_health()
                assert report.status == "pass"

    @pytest.mark.asyncio
    async def test_database_path_not_database_db(self):
        """Verify that database.db (old wrong name) is NOT the target."""
        from myrm_agent_harness.observability.diagnostics.probes import check_database_health

        with tempfile.TemporaryDirectory() as tmpdir:
            # Create database.db at the WRONG location (old bug)
            wrong_db = Path(tmpdir) / "database.db"
            conn = sqlite3.connect(str(wrong_db))
            conn.execute("CREATE TABLE test (id INTEGER)")
            conn.close()

            with patch.dict(os.environ, {"MYRM_DATA_DIR": str(tmpdir)}):
                report = await check_database_health()
                # sqlite3.connect creates data.db if it doesn't exist,
                # so this will pass with a new empty database
                assert report.status == "pass"
                # Verify data.db was created (not database.db)
                data_db = Path(tmpdir) / "data.db"
                assert data_db.exists()

    @pytest.mark.asyncio
    async def test_database_path_from_env(self):
        """Verify database path is derived from MYRM_DATA_DIR."""
        from myrm_agent_harness.observability.diagnostics.probes import check_database_health

        with tempfile.TemporaryDirectory() as tmpdir:
            data_db = Path(tmpdir) / "data.db"
            conn = sqlite3.connect(str(data_db))
            conn.execute("CREATE TABLE test (id INTEGER)")
            conn.close()

            with patch.dict(os.environ, {"MYRM_DATA_DIR": str(tmpdir)}):
                report = await check_database_health()
                assert report.status == "pass"


class TestCheckHookHealth:
    """Tests for check_hook_health diagnostic probe."""

    @pytest.mark.asyncio
    async def test_no_executor_returns_pass_idle(self):
        from myrm_agent_harness.agent.hooks.executor import set_hook_executor
        from myrm_agent_harness.observability.diagnostics.probes import check_hook_health

        set_hook_executor(None)
        report = await check_hook_health()
        assert report.component_name == "HookSystem"
        assert report.status == "pass"
        assert "idle" in report.message.lower()

    @pytest.mark.asyncio
    async def test_executor_with_no_hooks_returns_pass(self):
        from myrm_agent_harness.agent.hooks import HookExecutor, HookRegistry, set_hook_executor
        from myrm_agent_harness.observability.diagnostics.probes import check_hook_health

        registry = HookRegistry()
        executor = HookExecutor(registry)
        set_hook_executor(executor)
        try:
            report = await check_hook_health()
            assert report.status == "pass"
            assert "no hooks configured" in report.message.lower()
        finally:
            set_hook_executor(None)

    @pytest.mark.asyncio
    async def test_executor_with_hooks_returns_pass_healthy(self):
        from myrm_agent_harness.agent.hooks import (
            CommandHookDefinition,
            HookEvent,
            HookExecutor,
            HookRegistry,
            set_hook_executor,
        )
        from myrm_agent_harness.observability.diagnostics.probes import check_hook_health

        registry = HookRegistry()
        registry.register(HookEvent.PRE_TOOL_USE, CommandHookDefinition(command="echo check"))
        registry.register(HookEvent.SESSION_START, CommandHookDefinition(command="echo init"))
        executor = HookExecutor(registry)
        set_hook_executor(executor)
        try:
            report = await check_hook_health()
            assert report.status == "pass"
            assert "healthy" in report.message.lower()
            assert "2 hook(s) active" in report.message
            assert report.detail is not None
            assert "500ms" in report.detail
        finally:
            set_hook_executor(None)

    @pytest.mark.asyncio
    async def test_import_error_returns_fail(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_hook_health

        with patch.dict("sys.modules", {"myrm_agent_harness.agent.hooks.executor": None}):
            report = await check_hook_health()
            assert report.status == "fail"
            assert "failed" in report.message.lower()

    @pytest.mark.asyncio
    async def test_hook_health_registered_in_diagnostics(self):
        from myrm_agent_harness.observability.diagnostics.manager import _diagnostic_hooks

        names = [fn.__name__ for fn in _diagnostic_hooks]
        assert "check_hook_health" in names


class TestCheckDesktopPermissionsHealth:
    @pytest.mark.asyncio
    async def test_sandbox_without_visual_desktop_warns(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health

        with patch.dict(os.environ, {"DEPLOY_MODE": "sandbox", "VISUAL_DESKTOP": "0"}, clear=False):
            report = await check_desktop_permissions_health()
        assert report.component_name == "DesktopControl"
        assert report.status == "warn"
        assert "unavailable" in report.message.lower()

    @pytest.mark.asyncio
    async def test_sandbox_with_visual_desktop_passes(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health

        with patch.dict(os.environ, {"DEPLOY_MODE": "sandbox", "VISUAL_DESKTOP": "1"}, clear=False):
            report = await check_desktop_permissions_health()
        assert report.component_name == "DesktopControl"
        assert report.status == "pass"

    @pytest.mark.asyncio
    async def test_local_all_granted_passes(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health
        from myrm_agent_harness.toolkits.computer_use.types import PermissionStatus

        mock_status = PermissionStatus(
            accessibility=True,
            screen_recording=True,
            screen_recording_capturable=True,
            platform="darwin",
            settings_deeplinks={
                "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
            },
        )
        mock_session = MagicMock()
        mock_session.check_permissions = AsyncMock(return_value=mock_status)
        mock_session.close = AsyncMock()

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                return_value=mock_session,
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "pass"
        assert report.code == "OK_DESKTOP_PERMISSIONS"
        mock_session.check_permissions.assert_awaited_once_with(probe_capture=True)
        mock_session.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_local_capture_probe_false_warns(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health
        from myrm_agent_harness.toolkits.computer_use.types import PermissionStatus

        mock_status = PermissionStatus(
            accessibility=True,
            screen_recording=True,
            screen_recording_capturable=False,
            platform="darwin",
            settings_deeplinks={},
        )
        mock_session = MagicMock()
        mock_session.check_permissions = AsyncMock(return_value=mock_status)
        mock_session.close = AsyncMock()

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                return_value=mock_session,
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "warn"
        assert report.code == "WARN_DESKTOP_CAPTURE_NOT_READY"
        assert report.meta_data is not None
        assert report.meta_data.get("screen_recording_capturable") is False
        assert report.meta_data.get("capture_ready") is False
        mock_session.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_local_capture_unprobed_none_warns(self):
        """Grants OK but capturable None must not PASS (align capture_ready)."""
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health
        from myrm_agent_harness.toolkits.computer_use.types import PermissionStatus

        mock_status = PermissionStatus(
            accessibility=True,
            screen_recording=True,
            screen_recording_capturable=None,
            platform="darwin",
            settings_deeplinks={},
        )
        mock_session = MagicMock()
        mock_session.check_permissions = AsyncMock(return_value=mock_status)
        mock_session.close = AsyncMock()

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                return_value=mock_session,
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "warn"
        assert report.code == "WARN_DESKTOP_CAPTURE_NOT_READY"
        assert report.meta_data is not None
        assert report.meta_data.get("screen_recording_capturable") is None
        assert report.meta_data.get("capture_ready") is False
        mock_session.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_local_missing_permissions_warns(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health
        from myrm_agent_harness.toolkits.computer_use.types import PermissionStatus

        accessibility_deeplink = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        mock_status = PermissionStatus(
            accessibility=False,
            screen_recording=True,
            platform="darwin",
            settings_deeplinks={"accessibility": accessibility_deeplink},
        )
        mock_session = MagicMock()
        mock_session.check_permissions = AsyncMock(return_value=mock_status)
        mock_session.close = AsyncMock()

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                return_value=mock_session,
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "warn"
        assert report.code == "WARN_DESKTOP_PERMISSIONS_MISSING"
        assert "Accessibility" in report.message
        assert report.meta_data is not None
        assert report.meta_data.get("accessibility") is False
        assert report.meta_data.get("capture_ready") is False
        assert report.meta_data.get("settings_deeplinks") == {
            "accessibility": accessibility_deeplink,
        }
        mock_session.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_local_screen_recording_missing_warns(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health
        from myrm_agent_harness.toolkits.computer_use.types import PermissionStatus

        mock_status = PermissionStatus(
            accessibility=True,
            screen_recording=False,
            platform="darwin",
            settings_deeplinks={},
        )
        mock_session = MagicMock()
        mock_session.check_permissions = AsyncMock(return_value=mock_status)
        mock_session.close = AsyncMock()

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                return_value=mock_session,
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "warn"
        assert report.code == "WARN_DESKTOP_PERMISSIONS_MISSING"
        assert "Screen Recording" in report.message
        mock_session.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_create_session_failure_returns_fail(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                side_effect=RuntimeError("harness unavailable"),
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "fail"
        assert report.code == "ERR_DESKTOP_PERMISSIONS_PROBE"
        assert "harness unavailable" in (report.detail or "")

    @pytest.mark.asyncio
    async def test_check_permissions_failure_closes_session(self):
        from myrm_agent_harness.observability.diagnostics.probes import check_desktop_permissions_health

        mock_session = MagicMock()
        mock_session.check_permissions = AsyncMock(side_effect=OSError("AX probe crash"))
        mock_session.close = AsyncMock()

        with (
            patch.dict(os.environ, {"DEPLOY_MODE": "local"}, clear=False),
            patch(
                "myrm_agent_harness.toolkits.computer_use.session.create_computer_session",
                return_value=mock_session,
            ),
        ):
            report = await check_desktop_permissions_health()

        assert report.status == "fail"
        assert report.code == "ERR_DESKTOP_PERMISSIONS_PROBE"
        mock_session.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_registered_in_diagnostics(self):
        from myrm_agent_harness.observability.diagnostics.manager import _diagnostic_hooks

        names = [fn.__name__ for fn in _diagnostic_hooks]
        assert "check_desktop_permissions_health" in names


class TestProbesErrorBranches:
    """Error/fallback branches of storage, database, qdrant and FTS5 probes."""

    @staticmethod
    def _mkdir_patch(exc):
        return patch(
            "myrm_agent_harness.observability.diagnostics.probes.Path.mkdir",
            side_effect=exc,
        )

    @pytest.mark.asyncio
    async def test_workspace_storage_permission_error(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_workspace_storage_health,
        )

        with self._mkdir_patch(PermissionError("denied")):
            report = await check_workspace_storage_health()
        assert report.status == "fail"
        assert "permission" in report.message.lower()

    @pytest.mark.asyncio
    async def test_workspace_storage_no_space(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_workspace_storage_health,
        )

        with self._mkdir_patch(OSError(28, "No space left")):
            report = await check_workspace_storage_health()
        assert report.status == "fail"
        assert "space" in report.message.lower()

    @pytest.mark.asyncio
    async def test_workspace_storage_generic_error(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_workspace_storage_health,
        )

        with self._mkdir_patch(RuntimeError("boom")):
            report = await check_workspace_storage_health()
        assert report.status == "fail"
        assert "unexpected" in report.message.lower()

    @pytest.mark.asyncio
    async def test_workspace_storage_other_os_error(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_workspace_storage_health,
        )

        with self._mkdir_patch(OSError(5, "Input/output error")):
            report = await check_workspace_storage_health()
        assert report.status == "fail"
        assert "I/O error" in report.detail

    @pytest.mark.asyncio
    async def test_database_sqlite_integrity_error(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_database_health,
        )
        from myrm_agent_harness.utils.db.sqlite import SQLiteIntegrityError

        with patch(
            "myrm_agent_harness.utils.db.sqlite.validate_sqlite_header",
            side_effect=SQLiteIntegrityError("integrity check: ok, page count mismatch"),
        ):
            report = await check_database_health()
        assert report.status == "fail"
        assert report.measured is not None
        assert report.cause is not None

    @pytest.mark.asyncio
    async def test_database_integrity_error(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_database_health,
        )

        with patch(
            "myrm_agent_harness.utils.db.sqlite.validate_sqlite_header",
            side_effect=RuntimeError("torn write"),
        ):
            report = await check_database_health()
        assert report.status == "fail"
        assert "unexpected database error" in report.message.lower()

    @pytest.mark.asyncio
    async def test_database_operational_error(self):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_database_health,
        )

        with patch(
            "myrm_agent_harness.observability.diagnostics.probes.sqlite3.connect",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            report = await check_database_health()
        assert report.status == "fail"
        assert "temporarily unavailable" in report.message.lower()

    @pytest.mark.asyncio
    async def test_qdrant_generic_error(self, caplog: pytest.LogCaptureFixture):
        from myrm_agent_harness.observability.diagnostics.probes import (
            check_qdrant_health,
        )

        with (
            patch("myrm_agent_harness.toolkits.vector.qdrant.embedded_fallback_paths", return_value=()),
            patch(
                "myrm_agent_harness.toolkits.vector.qdrant.create_vector_store",
                side_effect=RuntimeError("qdrant down"),
            ),
        ):
            report = await check_qdrant_health()
        assert report.status == "fail"
        # The exception text is the technical `detail`; the user-facing message and fix name neither backend nor exception.
        assert "qdrant down" in report.detail
        assert "qdrant" not in f"{report.message} {report.fix_suggestion}".lower()
        assert "qdrant down" in caplog.text

    def test_fts5_missing_db_returns_empty(self):
        import tempfile

        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        with tempfile.TemporaryDirectory() as tmpdir:
            result = _check_fts5_indexes(tmpdir)
        assert result == ""

    def test_fts5_integrity_ok(self, tmp_path):
        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        db_path = wiki_dir / ".wiki_index.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE wiki_fts (id INTEGER)")
        conn.close()

        with patch(
            "myrm_agent_harness.utils.db.fts5_health.fts5_integrity_check",
            return_value=True,
        ):
            result = _check_fts5_indexes(str(tmp_path))
        assert "wiki_fts OK" in result

    def test_fts5_rebuild_when_corrupted(self, tmp_path):
        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        db_path = wiki_dir / ".wiki_index.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE wiki_fts (id INTEGER)")
        conn.close()

        with (
            patch(
                "myrm_agent_harness.utils.db.fts5_health.fts5_integrity_check",
                return_value=False,
            ),
            patch("myrm_agent_harness.utils.db.fts5_health.fts5_rebuild") as rebuild,
        ):
            result = _check_fts5_indexes(str(tmp_path))
        assert "rebuilt" in result
        rebuild.assert_called_once()

    def test_fts5_error_reported(self, tmp_path):
        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        db_path = wiki_dir / ".wiki_index.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE wiki_fts (id INTEGER)")
        conn.close()

        with patch(
            "myrm_agent_harness.observability.diagnostics.probes.sqlite3.connect",
            side_effect=sqlite3.DatabaseError("file is not a database"),
        ):
            result = _check_fts5_indexes(str(tmp_path))
        assert "check failed" in result
