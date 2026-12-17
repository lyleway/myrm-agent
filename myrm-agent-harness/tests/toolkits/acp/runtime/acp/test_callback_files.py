"""Tests for the ACP callback handler's file writes: the workspace, the turn's extra folders and writes the host never approved."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from acp import RequestError
from acp.schema import (
    AllowedOutcome,
    PermissionOption,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)

from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler
from myrm_agent_harness.toolkits.acp.status_updates import UNAPPROVED_WRITE_STATUS
from myrm_agent_harness.toolkits.acp.types import (
    PermissionMode,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEventType,
)
from tests.support.windows_text_mode import emulate_windows_text_mode
from tests.toolkits.acp.runtime.acp._callback_support import _handler, _queued


class TestAcpCallbackHandlerFileOps:
    @staticmethod
    def _handler(workspace: Path, mode: PermissionMode = "allow_all") -> AcpCallbackHandler:
        return AcpCallbackHandler(
            RuntimeConfig(backend_type="acp", command="dummy", permission_mode=mode),
            agent="mock",
            workspace=str(workspace),
        )

    @pytest.mark.asyncio
    async def test_write_text_file_allow_all(self, tmp_path: Path) -> None:
        target = tmp_path / "sub" / "output.txt"

        await self._handler(tmp_path).write_text_file("s1", str(target), "content")

        assert target.read_text() == "content"

    @pytest.mark.asyncio
    async def test_write_text_file_safe_mode_without_a_broker_is_a_permission_error(self, tmp_path: Path) -> None:
        with pytest.raises(RequestError) as error:
            await self._handler(tmp_path, "safe").write_text_file("s1", str(tmp_path / "out.txt"), "content")

        assert error.value.code == -32001
        assert not (tmp_path / "out.txt").exists()

    @pytest.mark.asyncio
    async def test_write_text_file_outside_cwd_is_an_invalid_params_error(self, tmp_path: Path) -> None:
        with pytest.raises(RequestError) as error:
            await self._handler(tmp_path).write_text_file("s1", "/tmp/evil.txt", "content")

        assert error.value.code == -32602

    @pytest.mark.asyncio
    async def test_write_text_file_that_cannot_be_written_is_an_internal_error(self, tmp_path: Path) -> None:
        # A path whose parent is an existing file forces mkdir → FileExistsError/OSError.
        blocker = tmp_path / "blocker"
        blocker.write_text("i am a file")

        with pytest.raises(RequestError) as error:
            await self._handler(tmp_path).write_text_file("s1", str(blocker / "sub" / "out.txt"), "content")

        assert error.value.code == -32603

    @pytest.mark.asyncio
    async def test_a_text_is_written_as_the_bytes_it_holds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Where text mode translates newlines (Windows), a text with CRLF and a lone CR must still land unchanged."""
        emulate_windows_text_mode(monkeypatch)
        text = "crlf\r\nlone\rcr\nunix\ncafé\n"
        target = tmp_path / "written.txt"

        await self._handler(tmp_path).write_text_file("s1", str(target), text)

        assert target.read_bytes() == text.encode()


class _Broker:
    """A person who allows every request and remembers what was asked."""

    def __init__(self) -> None:
        self.asked: list[PermissionRequest] = []

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked.append(request)
        return PermissionVerdict(allowed=True)


class TestFilesInTheTurnsExtraFolders:
    """A write is served in the workspace and in the folders the turn's session runs with, and nowhere else."""

    @staticmethod
    def _handler(workspace: Path, mode: PermissionMode = "allow_all") -> AcpCallbackHandler:
        return AcpCallbackHandler(
            RuntimeConfig(backend_type="acp", command="dummy", permission_mode=mode),
            agent="mock",
            workspace=str(workspace),
        )

    @staticmethod
    def _dirs(tmp_path: Path) -> tuple[Path, Path]:
        workspace, folder = tmp_path / "ws", tmp_path / "other"
        workspace.mkdir()
        folder.mkdir()
        return workspace, folder

    @pytest.mark.asyncio
    async def test_a_file_in_an_extra_folder_is_written_like_one_in_the_workspace(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        handler = self._handler(workspace)
        handler.begin_turn(None, "s1", roots=[str(folder)])

        await handler.write_text_file("s1", str(folder / "sub" / "out.txt"), "content")

        assert (folder / "sub" / "out.txt").read_text() == "content"

    @pytest.mark.asyncio
    async def test_a_folder_is_not_served_once_the_turn_that_ran_with_it_has_ended(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        handler = self._handler(workspace)
        handler.begin_turn(None, "s1", roots=[str(folder)])
        handler.end_turn()

        with pytest.raises(RequestError) as error:
            await handler.write_text_file("s1", str(folder / "out.txt"), "content")

        assert error.value.code == -32602
        assert not (folder / "out.txt").exists()

    @pytest.mark.asyncio
    async def test_a_folder_is_not_served_to_the_next_turn_that_does_not_run_with_it(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        handler = self._handler(workspace)
        handler.begin_turn(None, "s1", roots=[str(folder)])
        handler.begin_turn(None, "s2")

        with pytest.raises(RequestError) as error:
            await handler.write_text_file("s2", str(folder / "out.txt"), "content")

        assert error.value.code == -32602
        assert not (folder / "out.txt").exists()

    @pytest.mark.asyncio
    async def test_a_path_that_only_starts_like_an_extra_folder_is_outside_it(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        sibling = tmp_path / "other-evil"
        sibling.mkdir()
        handler = self._handler(workspace)
        handler.begin_turn(None, "s1", roots=[str(folder)])

        with pytest.raises(RequestError) as error:
            await handler.write_text_file("s1", str(sibling / "out.txt"), "content")

        assert error.value.code == -32602
        assert not (sibling / "out.txt").exists()

    @pytest.mark.skipif(sys.platform == "win32", reason="making a link needs a privilege on Windows")
    @pytest.mark.asyncio
    async def test_a_link_inside_an_extra_folder_does_not_lead_out_of_it(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        outside = tmp_path / "outside"
        outside.mkdir()
        (folder / "link").symlink_to(outside, target_is_directory=True)
        handler = self._handler(workspace)
        handler.begin_turn(None, "s1", roots=[str(folder)])

        with pytest.raises(RequestError) as error:
            await handler.write_text_file("s1", str(folder / "link" / "out.txt"), "content")

        assert error.value.code == -32602
        assert not (outside / "out.txt").exists()

    @pytest.mark.asyncio
    async def test_a_relative_path_is_the_workspaces_even_when_the_turn_has_extra_folders(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        handler = self._handler(workspace)
        handler.begin_turn(None, "s1", roots=[str(folder)])

        await handler.write_text_file("s1", "sub/out.txt", "content")

        assert (workspace / "sub" / "out.txt").read_text() == "content"
        assert not (folder / "sub").exists()

    @pytest.mark.asyncio
    async def test_safe_mode_asks_before_the_first_write_in_an_extra_folder(self, tmp_path: Path) -> None:
        workspace, folder = self._dirs(tmp_path)
        broker = _Broker()
        handler = self._handler(workspace, "safe")
        handler.begin_turn(broker, "s1", roots=[str(folder)])
        target = folder / "out.txt"

        await handler.write_text_file("s1", str(target), "content")

        assert [request.paths for request in broker.asked] == [(str(target.resolve()),)]
        assert target.read_text() == "content"


_OPTIONS = [
    PermissionOption(option_id="allow", name="Allow", kind="allow_once"),
    PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
]


class TestUnapprovedWritesAndTheRequestSnapshot:
    """A write that completes without the host's allowing it is reported; a request is judged by what its call said."""

    async def test_a_write_that_completes_without_a_request_is_reported(self) -> None:
        handler = _handler()

        await handler.session_update("agent-session", ToolCallStart(tool_call_id="w1", title="write", kind="edit"))
        await handler.session_update("agent-session", ToolCallProgress(tool_call_id="w1", status="completed"))

        events = _queued(handler)
        assert events[-1].type is RuntimeEventType.STATUS_UPDATE
        assert (events[-1].data["status"], events[-1].data["tool_call_id"]) == (UNAPPROVED_WRITE_STATUS, "w1")

    async def test_a_write_the_host_allowed_is_not_reported(self) -> None:
        handler = _handler()
        handler.begin_turn(_Broker(), "s1")
        await handler.session_update("agent-session", ToolCallStart(tool_call_id="w1", title="write", kind="edit"))
        await handler.request_permission("agent-session", ToolCallUpdate(tool_call_id="w1"), _OPTIONS)

        await handler.session_update("agent-session", ToolCallProgress(tool_call_id="w1", status="completed"))

        assert UNAPPROVED_WRITE_STATUS not in [event.data.get("status") for event in _queued(handler)]

    async def test_a_request_that_omits_its_call_is_judged_by_what_the_call_said(self) -> None:
        broker = _Broker()
        handler = _handler()
        handler.begin_turn(broker, "s1")
        await handler.session_update("agent-session", ToolCallStart(tool_call_id="r1", title="read", kind="read"))

        response = await handler.request_permission("agent-session", ToolCallUpdate(tool_call_id="r1"), _OPTIONS)

        assert broker.asked == []
        assert response.outcome == AllowedOutcome(outcome="selected", option_id="allow")
