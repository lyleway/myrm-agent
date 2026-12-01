"""Linux backend: failing input tools surface as errors, and text entry follows the ASCII/non-ASCII routes.

Uses real subprocesses: an empty PATH makes every tool missing, and stand-in xdotool/xclip scripts record
what the backend sends them (arguments, stdin) and emulate a clipboard with genuine exit codes and the
foreground owner's stderr reports.
"""

from __future__ import annotations

import asyncio
import os
import stat
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.linux import text_io as linux_text_io
from myrm_agent_harness.toolkits.computer_use.backends.linux.backend import LinuxBackend
from myrm_agent_harness.toolkits.computer_use.types import ActionResult

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="relies on /bin/sh and POSIX PATH lookup")

# XDOTOOL_RC fails every call; XDOTOOL_FAIL_ON_CALL fails only that call number; XDOTOOL_HANG blocks typing;
# KEY_DELAY slows the paste keystroke so overlapping pastes interleave; READ_DELAY makes the application read the
# clipboard that long after the keystroke returned (a read is one line in REQUESTS, which the owner reports).
_FAKE_XDOTOOL = """#!/bin/sh
echo "$*" >> "$ARGV"
call=$(wc -l < "$ARGV" | tr -d ' ')
case "$*" in
  *--file*) [ -n "$XDOTOOL_HANG" ] && { echo $$ >> "$PIDS"; exec sleep 30; }; cat >> "$STDIN";;
  "key ctrl+v")
    sleep "${KEY_DELAY:-0}"
    if [ -n "$READ_DELAY" ]; then
      ( sleep "$READ_DELAY"; cat "$CLIPBOARD" >> "$PASTED"; echo "--" >> "$PASTED"; echo r >> "$REQUESTS" ) >/dev/null 2>&1 &
    else
      cat "$CLIPBOARD" >> "$PASTED"; echo "--" >> "$PASTED"; echo r >> "$REQUESTS"
    fi;;
  "key -- bogus") echo "(symbol) No such key name 'bogus'. Ignoring it." >&2;;
  *getwindowname*) echo "Title"; echo "$DISPLAY" >> "$DISPLAY_SEEN";;
  *getmouselocation*) echo "x:7 y:9 screen:0 window:1"; echo "$DISPLAY" >> "$DISPLAY_SEEN";;
esac
[ "$call" = "$XDOTOOL_FAIL_ON_CALL" ] && exit 1
exit "${XDOTOOL_RC:-0}"
"""

# Prints a resolution only for the display the backend was told to use.
_FAKE_XDPYINFO = """#!/bin/sh
[ "$DISPLAY" = ":5" ] && echo "  dimensions:    800x600 pixels (211x159 millimeters)"
exit 0
"""

# A clipboard in a file. Reading an empty clipboard exits 1 like the real tool; XCLIP_HANG makes the read block.
# `-quiet` is the foreground owner: like the real one it reports on stderr that it owns the clipboard and then every
# read it answers, until another write replaces it (the OWNER file names the current owner). The owner misbehaves on
# request: OWNER_FAILS fails at start, OWNER_DEAF never reads its input, OWNER_SILENT holds the text without ever
# reporting, OWNER_REPLACED loses the clipboard to another owner at once. A plain write is the restore: RESTORE_FAILS
# makes it fail, RESTORE_LATE makes it take the clipboard that many seconds after the command has returned (the real
# one forks a child that asserts ownership once it runs).
_FAKE_XCLIP = """#!/bin/sh
echo "$*" >> "$XCLIP_USED"
case "$*" in
  *-o*) [ -n "$XCLIP_HANG" ] && exec sleep 30; [ -s "$CLIPBOARD" ] || exit 1; cat "$CLIPBOARD";;
  *-quiet*)
    [ -n "$OWNER_FAILS" ] && { echo "Error: Can't open display" >&2; exit 1; }
    [ -n "$OWNER_DEAF" ] && { echo $$ >> "$PIDS"; exec sleep 30; }
    cat > "$CLIPBOARD"; echo $$ > "$OWNER"; echo $$ >> "$PIDS"
    [ -n "$OWNER_SILENT" ] && exec sleep 30
    echo "Waiting for selection requests, Control-C to quit" >&2
    echo "  Waiting for selection request number 1" >&2
    [ -n "$OWNER_REPLACED" ] && exit 0
    served=0
    while [ "$(cat "$OWNER")" = "$$" ]; do
      reads=$(wc -l < "$REQUESTS" | tr -d ' ')
      while [ "$served" -lt "$reads" ]; do
        served=$((served + 1)); echo "  Waiting for selection request number $((served + 1))" >&2
      done
      sleep 0.02
    done;;
  *)
    [ -n "$RESTORE_FAILS" ] && { echo "xclip: write failed" >&2; exit 1; }
    if [ -n "$RESTORE_LATE" ]; then
      data=$(cat; echo x)
      ( sleep "$RESTORE_LATE"; printf '%s' "${data%x}" > "$CLIPBOARD"; echo "late-$$" > "$OWNER" ) >/dev/null 2>&1 &
    else
      cat > "$CLIPBOARD"; echo $$ > "$OWNER"
    fi;;
esac
"""

_FILES = ("argv", "stdin", "display_seen", "xclip_used", "clipboard", "pasted", "pids", "requests", "owner")


@pytest.fixture
def backend() -> LinuxBackend:
    return LinuxBackend(display_num=1)


@pytest.fixture
def empty_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))


@pytest.fixture
def fake_x_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Stand-ins for xdotool, xdpyinfo and xclip; the returned paths hold everything they recorded."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("xdotool", _FAKE_XDOTOOL), ("xdpyinfo", _FAKE_XDPYINFO), ("xclip", _FAKE_XCLIP)):
        script = bin_dir / name
        script.write_text(body)
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    paths = {name: tmp_path / name for name in _FILES}
    for path in paths.values():
        path.write_text("")
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    for name, path in paths.items():
        monkeypatch.setenv(name.upper(), str(path))
    return paths


_ACTIONS: dict[str, tuple[str, Callable[[LinuxBackend], Awaitable[ActionResult]]]] = {
    "type_text_ascii": ("xdotool", lambda b: b.type_text("abc")),
    "type_text_non_ascii": ("xclip", lambda b: b.type_text("你好")),
    "key": ("xdotool", lambda b: b.key("ctrl+c")),
    "mouse_move": ("xdotool", lambda b: b.mouse_move(1, 2)),
    "click": ("xdotool", lambda b: b.click(1, 2)),
    "click_with_modifier": ("xdotool", lambda b: b.click(1, 2, modifiers=["ctrl"])),
    "scroll": ("xdotool", lambda b: b.scroll(1, 2, "down")),
    "drag": ("xdotool", lambda b: b.drag(1, 2, 3, 4)),
}


class TestMissingTools:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("action", sorted(_ACTIONS))
    async def test_input_action_fails_naming_the_missing_tool(
        self, backend: LinuxBackend, empty_path: None, action: str
    ) -> None:
        tool, run = _ACTIONS[action]

        result = await run(backend)

        assert result.success is False
        assert tool in (result.error or "")


class TestDisplaySelection:
    """The display number the backend was given must reach the programs that read the screen state."""

    def test_screen_context_queries_the_selected_display(self, fake_x_tools: dict[str, Path]) -> None:
        context = LinuxBackend(display_num=5).screen_context()

        assert (context.active_window, context.mouse_x, context.mouse_y) == ("Title", 7, 9)
        assert set(fake_x_tools["display_seen"].read_text().split()) == {":5"}

    def test_resolution_is_read_from_the_selected_display(
        self, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("WIDTH", raising=False)
        monkeypatch.delenv("HEIGHT", raising=False)

        info = LinuxBackend(display_num=5).screen_info()

        assert (info.width, info.height) == (800, 600)


class TestKey:
    @pytest.mark.asyncio
    async def test_key_names_are_arguments_not_shell_code(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], tmp_path: Path
    ) -> None:
        marker = tmp_path / "injected"

        result = await backend.key(f"a; touch {marker}")

        assert result.success is True
        assert not marker.exists()
        # The whole text arrived as xdotool arguments (the fake joins argv with spaces).
        assert fake_x_tools["argv"].read_text().split("\n")[0] == f"key -- a; touch {marker}"

    @pytest.mark.asyncio
    async def test_unknown_key_name_is_a_failure_although_xdotool_exits_zero(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path]
    ) -> None:
        result = await backend.key("bogus")

        assert result.success is False
        assert "No such key name" in (result.error or "")


def _pasted(fake_x_tools: dict[str, Path]) -> list[str]:
    """What the focused application would have received for each Ctrl+V."""
    return [chunk for chunk in fake_x_tools["pasted"].read_text().split("--\n") if chunk]


async def _process_ends(pid: int) -> bool:
    """Whether `pid` is gone within five seconds."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        await asyncio.sleep(0.05)
    return False


class TestTypeText:
    @pytest.mark.asyncio
    async def test_ascii_goes_over_stdin_and_never_touches_the_clipboard(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path]
    ) -> None:
        result = await backend.type_text("hello world")

        assert result.success is True
        assert fake_x_tools["stdin"].read_text() == "hello world"
        assert fake_x_tools["argv"].read_text().split("\n")[0] == "type --delay 12 --file -"
        assert "hello world" not in fake_x_tools["argv"].read_text()
        assert fake_x_tools["xclip_used"].read_text() == ""

    @pytest.mark.asyncio
    async def test_long_ascii_is_typed_in_chunks_and_arrives_whole(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path]
    ) -> None:
        text = "abcdefghij" * 12

        result = await backend.type_text(text)

        assert result.success is True
        assert len(fake_x_tools["argv"].read_text().splitlines()) == 3
        assert fake_x_tools["stdin"].read_text() == text

    @pytest.mark.asyncio
    async def test_failing_chunk_reports_how_far_typing_got_without_the_text(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XDOTOOL_FAIL_ON_CALL", "2")
        text = "s3cret" * 20

        result = await backend.type_text(text)

        assert result.success is False
        assert "typed 50 of 120 characters" in (result.error or "")
        assert text not in (result.error or "")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("text", ["你好 world", "x" * 70 + "é", "line1\n你好\nline3"])
    async def test_any_non_ascii_text_is_pasted_whole_and_never_typed(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], text: str
    ) -> None:
        result = await backend.type_text(text)

        assert result.success is True
        assert _pasted(fake_x_tools) == [text]
        assert "type" not in fake_x_tools["argv"].read_text().split()
        assert text not in fake_x_tools["argv"].read_text()

    @pytest.mark.asyncio
    async def test_original_clipboard_comes_back_after_the_paste(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path]
    ) -> None:
        fake_x_tools["clipboard"].write_text("what the user copied")

        await backend.type_text("你好")

        assert fake_x_tools["clipboard"].read_text() == "what the user copied"

    @pytest.mark.asyncio
    async def test_empty_clipboard_is_left_empty_after_the_paste(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path]
    ) -> None:
        await backend.type_text("你好")

        assert _pasted(fake_x_tools) == ["你好"]
        assert fake_x_tools["clipboard"].read_text() == ""

    @pytest.mark.asyncio
    async def test_failed_paste_keystroke_is_reported_and_the_clipboard_still_restored(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("keep me")
        monkeypatch.setenv("XDOTOOL_RC", "1")

        result = await backend.type_text("你好")

        assert result.success is False
        assert "xdotool" in (result.error or "")
        assert fake_x_tools["clipboard"].read_text() == "keep me"

    @pytest.mark.asyncio
    async def test_overlapping_pastes_each_restore_the_users_clipboard(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_x_tools["clipboard"].write_text("what the user copied")
        monkeypatch.setenv("KEY_DELAY", "1")

        first = asyncio.create_task(backend.type_text("你好"))
        # The second paste starts once the first one's text is on the clipboard: unserialized, it would save that
        # temporary text as the user's original and put it back.
        for _ in range(100):
            if fake_x_tools["clipboard"].read_text() == "你好":
                break
            await asyncio.sleep(0.05)
        second = await backend.type_text("世界")

        assert (await first).success and second.success
        assert sorted(_pasted(fake_x_tools)) == ["世界", "你好"]
        assert fake_x_tools["clipboard"].read_text() == "what the user copied"

    @pytest.mark.asyncio
    async def test_stuck_clipboard_owner_does_not_stall_the_paste(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(linux_text_io, "_CLIPBOARD_READ_TIMEOUT_S", 0.3)
        monkeypatch.setenv("XCLIP_HANG", "1")

        result = await asyncio.wait_for(backend.type_text("你好"), 5)

        assert result.success is True
        assert _pasted(fake_x_tools) == ["你好"]

    @pytest.mark.asyncio
    async def test_cancelled_typing_kills_the_running_xdotool(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # asyncio kills a still-running child when its Process object is garbage-collected; keeping the objects
        # alive leaves the explicit kill as the only thing that can stop it.
        spawned: list[asyncio.subprocess.Process] = []
        spawn = asyncio.create_subprocess_exec

        async def keep_alive(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
            proc = await spawn(*args, **kwargs)  # type: ignore[arg-type]
            spawned.append(proc)
            return proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", keep_alive)
        monkeypatch.setenv("XDOTOOL_HANG", "1")
        task = asyncio.create_task(backend.type_text("abc"))
        for _ in range(100):
            if fake_x_tools["pids"].read_text().strip():
                break
            await asyncio.sleep(0.05)
        pid = int(fake_x_tools["pids"].read_text().split()[0])

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert await _process_ends(pid), "xdotool kept running after its caller was cancelled"


def _owner_pid(fake_x_tools: dict[str, Path]) -> int:
    """The stand-in xclip owner (`-quiet`) records its pid."""
    return int(fake_x_tools["pids"].read_text().split()[0])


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
        assert _pasted(fake_x_tools) == ["你好"]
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
        assert _pasted(fake_x_tools) == ["你好"]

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
        assert _pasted(fake_x_tools) == ["你好"]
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
        assert await _process_ends(_owner_pid(fake_x_tools)), "xclip kept serving the pasted text"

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
        assert _pasted(fake_x_tools) == ["你好"]
        assert "Failed to restore the X11 clipboard" in caplog.text
        assert await _process_ends(_owner_pid(fake_x_tools)), "xclip kept serving the pasted text"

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
        assert _pasted(fake_x_tools) == []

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
        assert await _process_ends(_owner_pid(fake_x_tools)), "the silent xclip kept running"
        assert fake_x_tools["clipboard"].read_text() == "keep me"
        assert _pasted(fake_x_tools) == []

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

        assert await _process_ends(_owner_pid(fake_x_tools)), "xclip kept running after its caller was cancelled"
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
        assert await _process_ends(_owner_pid(fake_x_tools)), "xclip kept serving after its caller was cancelled"

    @pytest.mark.asyncio
    async def test_cancelling_while_the_restore_is_awaited_still_stops_xclip(
        self, backend: LinuxBackend, fake_x_tools: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The restore lands only after the test is over, so nothing but stopping xclip ends the owner in time.
        monkeypatch.setenv("RESTORE_LATE", "10")
        task = asyncio.create_task(backend.type_text("你好"))
        for _ in range(100):
            if _pasted(fake_x_tools):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)  # the text is read: the paste is now waiting for the restore to land

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert await _process_ends(_owner_pid(fake_x_tools)), "xclip kept serving after its caller was cancelled"
