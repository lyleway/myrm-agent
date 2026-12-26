"""Tests for uncovered manage.py branches: network, dialog, session, recording, download, domain tools."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.browser.session.download import DownloadError
from myrm_agent_harness.toolkits.browser.tools.manage import create_manage_tool


def _make_session() -> MagicMock:
    session = MagicMock()
    session.get_network_detail = AsyncMock(return_value="detail result")
    session.replay_network_request = AsyncMock(return_value="replayed")
    session.set_dialog_response = AsyncMock(return_value="dialog set")
    session.save_session = AsyncMock(return_value="saved")
    session.restore_session = AsyncMock(return_value="restored")
    session.list_sessions = AsyncMock(return_value="sessions list")
    session.delete_session = AsyncMock(return_value="deleted")
    session.start_trace = AsyncMock(return_value="trace started")
    session.stop_trace = AsyncMock(return_value="trace stopped")
    session.start_har = AsyncMock(return_value="har started")
    session.stop_har = AsyncMock(return_value="har stopped")
    session.get_recording_status = MagicMock(return_value="idle")
    session.download_url = AsyncMock()
    session.list_downloads = MagicMock(return_value=[])
    session.download_refusals = ()
    return session


@pytest.fixture
def manage_tool() -> BaseTool:
    return create_manage_tool(_make_session())


class TestNetworkActions:
    @pytest.mark.asyncio
    async def test_network_detail_success(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "network_detail", "value": "5"})
        assert "detail result" in result

    @pytest.mark.asyncio
    async def test_network_detail_empty_value(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "network_detail", "value": ""})
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_network_detail_invalid_value(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "network_detail", "value": "abc"})
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_network_replay_success(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "network_replay", "value": "3"})
        assert "replayed" in result

    @pytest.mark.asyncio
    async def test_network_replay_empty_value(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "network_replay", "value": ""})
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_network_replay_invalid_value(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "network_replay", "value": "xyz"})
        assert "Error" in result


class TestDialogActions:
    @pytest.mark.asyncio
    async def test_dialog_policy_valid(self) -> None:
        session = _make_session()

        session._dialog_manager = MagicMock()
        tool = create_manage_tool(session)
        result = await tool.ainvoke({"action": "dialog_policy", "value": "smart"})
        assert "changed to" in result.lower() or "smart" in result.lower()

    @pytest.mark.asyncio
    async def test_dialog_policy_invalid(self) -> None:
        session = _make_session()
        session._dialog_manager = MagicMock()
        tool = create_manage_tool(session)
        result = await tool.ainvoke({"action": "dialog_policy", "value": "invalid_policy"})
        assert "Invalid" in result or "invalid" in result


class TestSessionVaultActions:
    @pytest.mark.asyncio
    async def test_save_session_success(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "save_session", "value": "github.com"})
        assert "saved" in result

    @pytest.mark.asyncio
    async def test_save_session_empty(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "save_session", "value": ""})
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_restore_session_success(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "restore_session", "value": "github.com"})
        assert "restored" in result

    @pytest.mark.asyncio
    async def test_restore_session_empty(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "restore_session", "value": ""})
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_list_sessions(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "list_sessions"})
        assert "sessions list" in result

    @pytest.mark.asyncio
    async def test_delete_session_success(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "delete_session", "value": "github.com"})
        assert "deleted" in result

    @pytest.mark.asyncio
    async def test_delete_session_empty(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "delete_session", "value": ""})
        assert "Error" in result


class TestRecordingActions:
    @pytest.mark.asyncio
    async def test_trace_start(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "trace_start"})
        assert "trace started" in result

    @pytest.mark.asyncio
    async def test_trace_stop(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "trace_stop"})
        assert "trace stopped" in result

    @pytest.mark.asyncio
    async def test_har_start(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "har_start"})
        assert "har started" in result

    @pytest.mark.asyncio
    async def test_har_stop(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "har_stop"})
        assert "har stopped" in result

    @pytest.mark.asyncio
    async def test_recording_status(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "recording_status"})
        assert "idle" in result


class TestWebVitalsAction:
    @pytest.mark.asyncio
    async def test_web_vitals_returns_report(self) -> None:
        session = _make_session()
        session.get_web_vitals = AsyncMock(return_value="Web Vitals for https://example.com")
        tool = create_manage_tool(session)
        result = await tool.ainvoke({"action": "web_vitals"})
        assert "Web Vitals for https://example.com" in result
        session.get_web_vitals.assert_awaited_once()


class TestDownloadActions:
    @pytest.mark.asyncio
    async def test_download_url_success(self) -> None:
        session = _make_session()
        download_result = MagicMock()
        download_result.file_name = "test.pdf"
        download_result.file_size = 1024
        download_result.path = "/tmp/test.pdf"
        download_result.file_type = "application/pdf"
        session.download_url = AsyncMock(return_value=download_result)
        tool = create_manage_tool(session)
        result = await tool.ainvoke({"action": "download_url", "value": "https://example.com/test.pdf"})
        assert "test.pdf" in result
        assert "1024" in result

    @pytest.mark.asyncio
    async def test_download_url_failure(self) -> None:
        session = _make_session()
        session.download_url = AsyncMock(side_effect=DownloadError("no download started within 60 s"))
        tool = create_manage_tool(session)
        result = await tool.ainvoke({"action": "download_url", "value": "https://example.com/bad"})
        assert "Download failed: no download started within 60 s" in result

    @pytest.mark.asyncio
    async def test_download_url_empty(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "download_url", "value": ""})
        assert "Error" in result

    @pytest.mark.asyncio
    async def test_list_downloads_empty(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "list_downloads"})
        assert "No files" in result

    @pytest.mark.asyncio
    async def test_list_downloads_with_files(self) -> None:
        session = _make_session()
        dl1 = MagicMock()
        dl1.file_name = "a.pdf"
        dl1.file_size = 512
        dl1.path = "/tmp/a.pdf"
        dl2 = MagicMock()
        dl2.file_name = "b.zip"
        dl2.file_size = 2048
        dl2.path = "/tmp/b.zip"
        session.list_downloads = MagicMock(return_value=[dl1, dl2])
        tool = create_manage_tool(session)
        result = await tool.ainvoke({"action": "list_downloads"})
        assert " - a.pdf (512 bytes): /tmp/a.pdf" in result
        assert " - b.zip (2048 bytes): /tmp/b.zip" in result


class TestUnknownAction:
    @pytest.mark.asyncio
    async def test_unknown_action(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "nonexistent_action"})
        assert "Unknown action" in result


class TestRunSiteTool:
    @pytest.mark.asyncio
    async def test_run_site_tool_surfaces_execution_error(self) -> None:
        session = MagicMock()
        session.get_all_refs.side_effect = RuntimeError("boom")
        tool = create_manage_tool(session)
        result = await tool.ainvoke(
            {
                "action": "run_site_tool",
                "value": 'x-com:get_timeline_posts:{"max_posts": 1}',
            }
        )
        assert "Error executing domain tool 'x-com:get_timeline_posts'" in result
        assert "boom" in result

    @pytest.mark.asyncio
    async def test_list_site_tools_includes_x_com(self, manage_tool: BaseTool) -> None:
        result = await manage_tool.ainvoke({"action": "list_site_tools"})
        assert "x-com" in result
        assert "get_timeline_posts" in result


class TestEmulateAction:
    @pytest.mark.asyncio
    async def test_emulate_success(self) -> None:
        session = MagicMock()
        session.emulate_device = AsyncMock(return_value="Emulated 'iPhone 15 Pro' (393x659 @ 3.0x, mobile UA + touch).")
        tool = create_manage_tool(session)

        result = await tool.ainvoke({"action": "emulate", "value": "iPhone 15 Pro"})
        assert "Emulated 'iPhone 15 Pro'" in result

    @pytest.mark.asyncio
    async def test_emulate_empty_value_lists_devices(self) -> None:
        session = MagicMock()
        session.list_emulatable_devices = MagicMock(return_value=["iPhone 15 Pro", "Pixel 8"])
        tool = create_manage_tool(session)

        result = await tool.ainvoke({"action": "emulate", "value": ""})
        assert "must be a device name" in result
        assert "iPhone 15 Pro" in result
        assert "Pixel 8" in result

    @pytest.mark.asyncio
    async def test_emulate_unknown_device_message(self) -> None:
        session = MagicMock()
        session.list_emulatable_devices = MagicMock(return_value=["iPhone 15 Pro"])
        session.emulate_device = AsyncMock(
            return_value=(
                "Unknown device 'Nokia 3310'. Available devices: iPhone 15 Pro. "
                "Use 'desktop' to restore the native viewport."
            )
        )
        tool = create_manage_tool(session)

        result = await tool.ainvoke({"action": "emulate", "value": "Nokia 3310"})
        assert "Unknown device 'Nokia 3310'" in result
