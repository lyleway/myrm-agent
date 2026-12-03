"""Linux backend: a paste gives the user's clipboard back only once the application has read the pasted text, and every
way that goes wrong ends with the clipboard kept and xclip stopped. The tools are the stand-ins of
``_linux_x_fakes.py``."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.linux import text_io as linux_text_io
from myrm_agent_harness.toolkits.computer_use.backends.linux.backend import LinuxBackend

from ._linux_x_fakes import install_fake_x_tools, owner_pid, pasted, process_ends

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="relies on /bin/sh and POSIX PATH lookup")


@pytest.fixture
def backend() -> LinuxBackend:
    return LinuxBackend(display_num=1)


@pytest.fixture
def fake_x_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Stand-ins for xdotool, xdpyinfo and xclip; the returned paths hold everything they recorded."""
    return install_fake_x_tools(tmp_path, monkeypatch)


class TestPasteWaitsForTheRead:
    """The user's clipboard goes back only once the application has read the pasted text."""

    @pytest.mark.asyncio
    async def test_an_application_that_reads_late_still_gets_the_text(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("what the user copied")
        monkeypatch.setenv("READ_DELAY", "0.5")

        result = await backend.type_text("你好")

        assert result.success is True
        assert pasted(fake_x_tools) == ["你好"]
        assert fake_x_tools["clipboard"].read_text() == "what the user copied"

    @pytest.mark.asyncio
    async def test_an_application_that_never_reads_costs_a_bounded_wait(
        self,
        backend: LinuxBackend,
        fake_x_tools: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setattr(linux_text_io, "_PASTE_READ_TIMEOUT_S", 0.3)
        monkeypatch.setenv("READ_DELAY", "3")

        result = await asyncio.wait_for(backend.type_text("你好"), 2.5)

        assert result.success is True
        assert fake_x_tools["clipboard"].read_text() == "keep me"
        assert "No application read the pasted text" in caplog.text

    @pytest.mark.asyncio
    async def test_a_read_that_already_happened_ends_the_paste_at_the_fixed_pause(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(linux_text_io, "_PASTE_READ_TIMEOUT_S", 30)

        result = await asyncio.wait_for(backend.type_text("你好"), 5)

        assert result.success is True
        assert pasted(fake_x_tools) == ["你好"]

    @pytest.mark.asyncio
    async def test_another_owner_taking_the_clipboard_leaves_only_the_fixed_pause(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A clipboard manager that takes over serves the reads from then on, out of sight: the paste can neither
        # see them nor wait out the whole bound on every paste, so the fixed pause is what protects the read.
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setattr(linux_text_io, "_PASTE_SETTLE_S", 0.6)
        monkeypatch.setattr(linux_text_io, "_PASTE_READ_TIMEOUT_S", 30)
        monkeypatch.setenv("READ_DELAY", "0.3")
        monkeypatch.setenv("OWNER_REPLACED", "1")

        result = await asyncio.wait_for(backend.type_text("你好"), 5)

        assert result.success is True
        assert pasted(fake_x_tools) == ["你好"]
        assert fake_x_tools["clipboard"].read_text() == "keep me"

    @pytest.mark.asyncio
    async def test_the_original_is_back_when_the_paste_returns_even_if_the_restore_lands_late(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The restoring xclip returns before its child has taken the clipboard; a takeover that late would land in the
        # middle of the next paste and steal the clipboard from it.
        fake_x_tools["clipboard"].write_text("what the user copied")
        monkeypatch.setenv("RESTORE_LATE", "0.4")

        result = await backend.type_text("你好")

        assert result.success is True
        assert fake_x_tools["clipboard"].read_text() == "what the user copied"

    @pytest.mark.asyncio
    async def test_a_restore_that_never_lands_costs_a_bounded_wait_and_is_logged(
        self,
        backend: LinuxBackend,
        fake_x_tools: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(linux_text_io, "_RESTORE_CONFIRM_TIMEOUT_S", 0.3)
        monkeypatch.setenv("RESTORE_LATE", "3")

        result = await asyncio.wait_for(backend.type_text("你好"), 2.5)

        assert result.success is True
        assert "The restored X11 clipboard was not confirmed" in caplog.text
        assert await process_ends(owner_pid(fake_x_tools)), "xclip kept serving the pasted text"

    @pytest.mark.asyncio
    async def test_a_failed_restore_is_logged_and_xclip_stops_serving_the_text(
        self,
        backend: LinuxBackend,
        fake_x_tools: dict[str, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # With the restore failing, nothing replaces the owner: only stopping it keeps the pasted text (a credential,
        # say) from being served to whoever asks next.
        monkeypatch.setenv("RESTORE_FAILS", "1")

        result = await backend.type_text("你好")

        assert result.success is True
        assert pasted(fake_x_tools) == ["你好"]
        assert "Failed to restore the X11 clipboard" in caplog.text
        assert await process_ends(owner_pid(fake_x_tools)), "xclip kept serving the pasted text"

    @pytest.mark.asyncio
    async def test_a_failing_xclip_is_reported_with_its_message_and_the_clipboard_kept(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setenv("OWNER_FAILS", "1")

        result = await backend.type_text("你好")

        assert result.success is False
        assert "xclip failed (exit 1): Error: Can't open display" in (result.error or "")
        assert fake_x_tools["clipboard"].read_text() == "keep me"
        assert pasted(fake_x_tools) == []

    @pytest.mark.asyncio
    async def test_an_xclip_that_never_reports_ownership_is_stopped_and_reported(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setattr(linux_text_io, "_OWNER_READY_TIMEOUT_S", 0.3)
        monkeypatch.setenv("OWNER_SILENT", "1")

        result = await asyncio.wait_for(backend.type_text("你好"), 5)

        assert result.success is False
        assert "xclip did not take the clipboard within 0.3s" in (result.error or "")
        assert await process_ends(owner_pid(fake_x_tools)), "the silent xclip kept running"
        assert fake_x_tools["clipboard"].read_text() == "keep me"
        assert pasted(fake_x_tools) == []

    @pytest.mark.asyncio
    async def test_cancelling_while_the_text_is_being_handed_over_stops_xclip(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setenv("OWNER_DEAF", "1")
        # Far more than a pipe holds, so the hand-over blocks on an xclip that never reads.
        task = asyncio.create_task(backend.type_text("你" * 2_000_000))
        for _ in range(100):
            if fake_x_tools["pids"].read_text().strip():
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert await process_ends(owner_pid(fake_x_tools)), "xclip kept running after its caller was cancelled"
        assert fake_x_tools["clipboard"].read_text() == "keep me"

    @pytest.mark.asyncio
    async def test_cancelled_paste_restores_the_clipboard_and_stops_xclip(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setenv("READ_DELAY", "3")
        task = asyncio.create_task(backend.type_text("你好"))
        for _ in range(100):
            if "key ctrl+v" in fake_x_tools["argv"].read_text():
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)  # past the fixed pause: the paste is now waiting for the read

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert fake_x_tools["clipboard"].read_text() == "keep me"
        assert await process_ends(owner_pid(fake_x_tools)), "xclip kept serving after its caller was cancelled"

    @pytest.mark.asyncio
    async def test_cancelling_while_the_restore_is_awaited_still_stops_xclip(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The restore lands only after the test is over, so nothing but stopping xclip ends the owner in time.
        monkeypatch.setenv("RESTORE_LATE", "10")
        task = asyncio.create_task(backend.type_text("你好"))
        for _ in range(100):
            if pasted(fake_x_tools):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)  # the text is read: the paste is now waiting for the restore to land

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert await process_ends(owner_pid(fake_x_tools)), "xclip kept serving after its caller was cancelled"
