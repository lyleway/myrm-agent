"""LinuxBackend against a real X server, the real xdotool/xclip and a real Tk text widget.

The fake-tool suites cannot show what the genuine binaries do, and a key-event log cannot show whether text
arrived intact: xdotool reported success for characters the application never received. So the ruler is a
Tk `Text` widget whose content is compared character for character with what was sent.

CI runs this file under `xvfb-run`. It moves the pointer, types and borrows the clipboard, so it only runs when
MYRM_REAL_X11_TESTS=1 is set: never on a developer's own desktop session.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.linux.backend import LinuxBackend
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import KEY_EXITS

# The system interpreter carries python3-tk; a managed interpreter may not.
_TK_PYTHON = "/usr/bin/python3"


def _tk_available() -> bool:
    if not os.path.exists(_TK_PYTHON):
        return False
    probe = subprocess.run([_TK_PYTHON, "-c", "import tkinter"], capture_output=True, timeout=30, check=False)
    return probe.returncode == 0


pytestmark = pytest.mark.skipif(
    not (
        sys.platform.startswith("linux")
        and os.environ.get("MYRM_REAL_X11_TESTS") == "1"
        and os.environ.get("DISPLAY")
        and shutil.which("xdotool")
        and shutil.which("xclip")
        and _tk_available()
    ),
    reason="needs MYRM_REAL_X11_TESTS=1, a DISPLAY (xvfb-run), xdotool, xclip and python3-tk",
)

_UNREACHABLE_DISPLAY = 987
_WINDOW_NAME = "TkRuler"

# Dumps the Text content to a file every 50 ms; the test reads it back.
_TK_APP = """
import os, sys, tkinter
out = sys.argv[1]
root = tkinter.Tk()
root.title("TkRuler")
root.geometry("600x300+0+0")
text = tkinter.Text(root, wrap="word")
text.pack(fill="both", expand=True)
text.focus_force()
def dump():
    with open(out + ".tmp", "w", encoding="utf-8") as sink:
        sink.write(text.get("1.0", "end-1c"))
    os.replace(out + ".tmp", out)
    root.after(50, dump)
dump()
root.mainloop()
"""

# 120 distinct CJK characters: a dropped or substituted one cannot hide behind a repeating pattern.
_CJK = "".join(chr(0x4E00 + 37 * i) for i in range(120))
_CJK_ROUNDS = 40
_ASCII_MIX = "Hello, World! @#$%^&*()_+-=[]{}|;':\",./<>?`~ 0123456789 \\ end"


@pytest.fixture
def backend() -> LinuxBackend:
    return LinuxBackend()


def _focus(window: str) -> bool:
    try:
        return subprocess.run(["xdotool", "windowfocus", "--sync", window], timeout=5, check=False).returncode == 0
    except subprocess.TimeoutExpired:
        return False


class _Ruler:
    """The focused Tk window: calling it reads the content; `pid` lets a test stop and resume the application."""

    def __init__(self, out: Path, pid: int) -> None:
        self._out = out
        self.pid = pid

    def __call__(self) -> str:
        return self._out.read_text(encoding="utf-8")


@pytest.fixture
def ruler(tmp_path: Path) -> Iterator[_Ruler]:
    """A focused Tk text window."""
    out = tmp_path / "content.txt"
    out.write_text("")
    app = subprocess.Popen([_TK_PYTHON, "-c", _TK_APP, str(out)])
    try:
        # A window that is found but not yet mapped refuses the focus request; retry until it takes it.
        for _ in range(200):
            found = subprocess.run(
                ["xdotool", "search", "--onlyvisible", "--name", _WINDOW_NAME],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            window = found.stdout.split()[0] if found.stdout.split() else ""
            if window and _focus(window):
                break
            time.sleep(0.1)
        else:
            pytest.fail("the Tk window never appeared or never took the focus")
        yield _Ruler(out, app.pid)
    finally:
        app.terminate()
        app.wait(timeout=5)


async def _content_after(ruler: Callable[[], str], expected: str) -> str:
    """The widget updates asynchronously: wait for the expected content, return whatever is there at the end."""
    for _ in range(200):
        if ruler() == expected:
            break
        await asyncio.sleep(0.05)
    return ruler()


def _set_clipboard(text: str) -> None:
    # xclip forks a selection owner that keeps its inherited pipes open, so nothing may be captured.
    subprocess.run(
        ["xclip", "-selection", "clipboard"],
        input=text.encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=True,
    )


def _clipboard() -> str:
    read = subprocess.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, timeout=10, check=False)
    return read.stdout.decode()


class TestRealTextEntry:
    @pytest.mark.asyncio
    async def test_ascii_with_punctuation_arrives_exactly(
        self, backend: LinuxBackend, ruler: Callable[[], str]
    ) -> None:
        result = await backend.type_text(_ASCII_MIX)

        assert result.success is True
        assert await _content_after(ruler, _ASCII_MIX) == _ASCII_MIX

    @pytest.mark.asyncio
    async def test_cjk_arrives_exactly_every_round(self, backend: LinuxBackend, ruler: Callable[[], str]) -> None:
        # Per-character typing loses a character in roughly one 120-character round out of ten here, so a single
        # round would let that regression through half the time; this many rounds make it near-certain to show.
        expected = ""
        for _ in range(_CJK_ROUNDS):
            expected += _CJK

            result = await backend.type_text(_CJK)

            assert result.success is True
            assert await _content_after(ruler, expected) == expected

    @pytest.mark.asyncio
    async def test_multiline_mixed_text_arrives_exactly(self, backend: LinuxBackend, ruler: Callable[[], str]) -> None:
        text = "第一行 first\n第二行 café\n\n  最后一行, with punctuation!"

        result = await backend.type_text(text)

        assert result.success is True
        assert await _content_after(ruler, text) == text

    @pytest.mark.asyncio
    async def test_ascii_arrives_exactly_under_a_host_pinned_c_locale(
        self, backend: LinuxBackend, ruler: Callable[[], str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LC_ALL", "C")

        result = await backend.type_text(_ASCII_MIX)

        assert result.success is True
        assert await _content_after(ruler, _ASCII_MIX) == _ASCII_MIX

    @pytest.mark.asyncio
    async def test_the_users_clipboard_survives_a_paste(self, backend: LinuxBackend, ruler: Callable[[], str]) -> None:
        _set_clipboard("what the user copied")

        result = await backend.type_text(_CJK)

        assert result.success is True
        assert await _content_after(ruler, _CJK) == _CJK
        assert _clipboard() == "what the user copied"

    @pytest.mark.asyncio
    async def test_an_application_that_handles_ctrl_v_late_still_gets_the_text(
        self, backend: LinuxBackend, ruler: _Ruler
    ) -> None:
        # A loaded machine can delay the application's handling of Ctrl+V past any fixed pause; stopping the
        # application makes that delay exact. A clipboard restored on a timer would hand it the user's old text.
        _set_clipboard("what the user copied")
        os.kill(ruler.pid, signal.SIGSTOP)
        paste = asyncio.create_task(backend.type_text(_CJK))
        try:
            await asyncio.sleep(0.5)
            assert not paste.done()
        finally:
            os.kill(ruler.pid, signal.SIGCONT)

        result = await paste

        assert result.success is True
        assert await _content_after(ruler, _CJK) == _CJK
        assert _clipboard() == "what the user copied"


class TestRealXdotool:
    @pytest.mark.asyncio
    async def test_mouse_move_lands_on_the_requested_point(
        self, backend: LinuxBackend, ruler: Callable[[], str]
    ) -> None:
        result = await backend.mouse_move(120, 80)

        located = subprocess.run(
            ["xdotool", "getmouselocation"], capture_output=True, text=True, timeout=5, check=False
        )
        assert result.success is True
        assert located.stdout.startswith("x:120 y:80 ")

    @pytest.mark.asyncio
    async def test_unknown_key_name_is_reported_although_xdotool_exits_zero(self, backend: LinuxBackend) -> None:
        with pytest.raises(RuntimeError, match="notakeyname"):
            await backend._run_input("xdotool key -- notakeyname")

    @pytest.mark.asyncio
    async def test_every_name_of_the_key_vocabulary_is_a_key_xdotool_knows(self, backend: LinuxBackend) -> None:
        # xdotool exits 0 for a name it does not know, so the backend's `No such key name` check is what tells
        # them apart. No window is focused here: the presses reach nothing.
        unknown: dict[str, str] = {}
        for canonical, exits in sorted(KEY_EXITS.items()):
            if exits.linux is None:
                continue
            result = await backend.key(KeyCombo(frozenset(), canonical))
            if not result.success:
                unknown[exits.linux] = result.error or ""
            if exits.linux == "Caps_Lock":
                # A toggle: press it back so the tests after this one type in the layout's own case.
                await backend.key(KeyCombo(frozenset(), canonical))

        assert not unknown, f"names xdotool does not know: {unknown}"


class TestRealKeyCombinations:
    """A combination is delivered whole: the focused application sees the keys go down together."""

    @pytest.mark.asyncio
    async def test_a_combination_is_one_chord_not_one_key_after_another(
        self, backend: LinuxBackend, ruler: Callable[[], str]
    ) -> None:
        # Ctrl+V pastes only while Ctrl is held; Ctrl tapped and then `v` typed would leave a "v" in the widget.
        _set_clipboard("pasted")

        result = await backend.key(KeyCombo(frozenset({"ctrl"}), "v"))

        assert result.success is True
        assert await _content_after(ruler, "pasted") == "pasted"

    @pytest.mark.asyncio
    async def test_a_modifier_with_a_key_gives_the_shifted_character(
        self, backend: LinuxBackend, ruler: Callable[[], str]
    ) -> None:
        result = await backend.key(KeyCombo(frozenset({"shift"}), "a"))

        assert result.success is True
        assert await _content_after(ruler, "A") == "A"

    @pytest.mark.asyncio
    async def test_the_punctuation_keys_and_the_plus_key_type_their_character(
        self, backend: LinuxBackend, ruler: Callable[[], str]
    ) -> None:
        typed = "`-=+[]\\;',./"

        for character in typed:
            result = await backend.key(KeyCombo(frozenset(), character))
            assert result.success is True, character

        assert await _content_after(ruler, typed) == typed

    @pytest.mark.asyncio
    async def test_unreachable_display_is_reported_as_a_failure(self) -> None:
        result = await LinuxBackend(display_num=_UNREACHABLE_DISPLAY).mouse_move(1, 1)

        assert result.success is False
        assert "xdotool" in (result.error or "")
