"""Stand-ins for the X11 tools the Linux backend runs (xdotool, xdpyinfo, xclip): scripts that record what they are
sent and behave the way a test asks."""

from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

import pytest

# XDOTOOL_RC fails every call; XDOTOOL_FAIL_ON_CALL fails only that call number; XDOTOOL_HANG blocks typing;
# UNKNOWN_KEY makes a `key` call report that name as unknown and still exit 0, like the real tool;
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
  "key -- "*) [ -n "$UNKNOWN_KEY" ] && echo "(symbol) No such key name '$UNKNOWN_KEY'. Ignoring it." >&2;;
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


def install_fake_x_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Put the stand-ins first on PATH; the returned paths hold everything they recorded."""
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


def pasted(fake_x_tools: dict[str, Path]) -> list[str]:
    """What the focused application would have received for each Ctrl+V."""
    return [chunk for chunk in fake_x_tools["pasted"].read_text().split("--\n") if chunk]


async def process_ends(pid: int) -> bool:
    """Whether `pid` is gone within five seconds."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        await asyncio.sleep(0.05)
    return False


def owner_pid(fake_x_tools: dict[str, Path]) -> int:
    """The stand-in xclip owner (`-quiet`) records its pid."""
    return int(fake_x_tools["pids"].read_text().split()[0])
