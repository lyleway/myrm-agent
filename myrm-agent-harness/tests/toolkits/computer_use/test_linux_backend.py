from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.linux.backend import (
    LinuxBackend,
    _parse_display_num,
)
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo


@pytest.fixture
def backend():
    return LinuxBackend(display_num=1)


def test_parse_display_num():
    with patch("os.getenv", return_value=":99.0"):
        assert _parse_display_num() == 99
    with patch("os.getenv", return_value=""):
        assert _parse_display_num() is None


@pytest.mark.asyncio
async def test_run_cmd(backend):
    mock_proc = AsyncMock()
    mock_proc.communicate.return_value = (b"out", b"err")
    mock_proc.returncode = 0
    with patch("asyncio.create_subprocess_exec", return_value=mock_proc) as spawn:
        out, err, code = await backend._run_cmd("xdotool key 'a b'")
        assert (out, err, code) == ("out", "err", 0)
        # No shell: the command is split once into argv, and the display travels in the environment.
        assert spawn.call_args.args == ("xdotool", "key", "a b")
        assert spawn.call_args.kwargs["env"]["DISPLAY"] == ":1"


@pytest.mark.asyncio
async def test_window_target_is_unresolvable(backend):
    assert await backend.resolve_window_target("gedit") is None


@pytest.mark.asyncio
async def test_screenshot(backend):
    with (
        patch("shutil.which", return_value=True),
        patch.object(backend, "_run_cmd", return_value=("", "", 0)),
        patch("pathlib.Path.read_bytes", return_value=b"png"),
    ):
        res = await backend.screenshot()
        assert res == b"png"


@pytest.mark.asyncio
async def test_click(backend):
    with patch.object(backend, "_run_cmd", return_value=("", "", 0)):
        res = await backend.click(10, 20, modifiers=["ctrl"])
        assert res.success is True


@pytest.mark.asyncio
async def test_type_text_ascii(backend):
    with patch.object(backend, "_run_cmd", return_value=("", "", 0)):
        res = await backend.type_text("hello")
        assert res.success is True


# How non-ASCII text reaches the application (clipboard, restore, error cases) is covered end to end against real
# subprocesses in test_linux_exit_codes.py; here only the backend's own part is checked.
@pytest.mark.asyncio
async def test_type_text_hands_the_text_to_the_text_bridge(backend):
    with patch.object(backend._text_input, "enter", new=AsyncMock()) as enter:
        res = await backend.type_text("你好", delay_ms=5, chunk_size=7)
    assert res.success is True
    enter.assert_awaited_once_with("你好", 5, 7)


@pytest.mark.asyncio
async def test_type_text_reports_a_failing_text_bridge(backend):
    with patch.object(backend._text_input, "enter", new=AsyncMock(side_effect=RuntimeError("xclip failed"))):
        res = await backend.type_text("你好")
    assert (res.success, res.error) == (False, "xclip failed")


@pytest.mark.asyncio
async def test_key(backend):
    with patch.object(backend, "_run_cmd", return_value=("", "", 0)) as run_cmd:
        res = await backend.key(KeyCombo(frozenset({"ctrl"}), "c"))
        assert res.success is True
        run_cmd.assert_called_once_with("xdotool key -- ctrl+c", None, capture=True)


@pytest.mark.asyncio
async def test_mouse_move(backend):
    with patch.object(backend, "_run_cmd", return_value=("", "", 0)):
        res = await backend.mouse_move(10, 20)
        assert res.success is True


@pytest.mark.asyncio
async def test_scroll(backend):
    with patch.object(backend, "_run_cmd", return_value=("", "", 0)):
        res = await backend.scroll(10, 20, "down", modifiers=["ctrl"])
        assert res.success is True


@pytest.mark.asyncio
async def test_drag(backend):
    with patch.object(backend, "_run_cmd", return_value=("", "", 0)):
        res = await backend.drag(10, 20, 30, 40, modifiers=["ctrl"])
        assert res.success is True


@pytest.mark.asyncio
async def test_wait(backend):
    with patch("asyncio.sleep"):
        res = await backend.wait(1.0)
        assert res.success is True


def test_screen_info(backend):
    with patch("os.getenv", side_effect=["1920", "1080"]):
        info = backend.screen_info()
        assert info.width == 1920
        assert info.height == 1080


def test_screen_context(backend):
    with patch("subprocess.run") as mock_run:
        mock_run.side_effect = [MagicMock(returncode=0, stdout="Title"), MagicMock(returncode=0, stdout="x:10 y:20")]
        ctx = backend.screen_context()
        assert ctx.active_window == "Title"
        assert ctx.mouse_x == 10
        assert ctx.mouse_y == 20


@pytest.mark.asyncio
async def test_is_browser_active_true(backend):
    with patch.object(
        backend,
        "_run_cmd",
        side_effect=[
            ("12345", "", 0),
            ("google-chrome", "", 0),
        ],
    ):
        result = await backend.is_browser_active()
        assert result is True


@pytest.mark.asyncio
async def test_is_browser_active_false_no_window(backend):
    with patch.object(
        backend,
        "_run_cmd",
        side_effect=[
            ("", "", 0),
        ],
    ):
        result = await backend.is_browser_active()
        assert result is False


@pytest.mark.asyncio
async def test_is_browser_active_false_wrong_app(backend):
    with patch.object(
        backend,
        "_run_cmd",
        side_effect=[
            ("12345", "", 0),
            ("gnome-terminal", "", 0),
        ],
    ):
        result = await backend.is_browser_active()
        assert result is False


@pytest.mark.asyncio
async def test_is_browser_active_exception(backend):
    with patch.object(backend, "_run_cmd", side_effect=Exception("error")):
        result = await backend.is_browser_active()
        assert result is False


def _tools_on_path(monkeypatch, *present: str) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}" if name in present else None)


@pytest.mark.asyncio
async def test_check_permissions_ready_with_tools_and_display(backend, monkeypatch):
    _tools_on_path(monkeypatch, "xdotool", "scrot")
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    status = await backend.check_permissions()

    assert (status.accessibility, status.screen_recording) == (True, True)
    assert status.screen_recording_capturable is None
    assert status.settings_deeplinks == {}


@pytest.mark.asyncio
async def test_check_permissions_reports_missing_input_tool(backend, monkeypatch):
    _tools_on_path(monkeypatch, "scrot")
    monkeypatch.setenv("DISPLAY", ":1")

    status = await backend.check_permissions()

    assert status.accessibility is False
    assert status.screen_recording is True
    assert "accessibility" in status.settings_deeplinks


@pytest.mark.asyncio
async def test_check_permissions_without_any_display_points_at_xvfb(backend, monkeypatch):
    _tools_on_path(monkeypatch, "xdotool", "scrot")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    status = await backend.check_permissions()

    assert (status.accessibility, status.screen_recording) == (False, False)
    assert {"display", "xvfb"} <= set(status.settings_deeplinks)


@pytest.mark.asyncio
async def test_check_permissions_capture_probe_only_runs_when_capture_is_possible(backend, monkeypatch):
    monkeypatch.setenv("DISPLAY", ":1")
    probe = MagicMock(return_value=True)
    monkeypatch.setattr("myrm_agent_harness.toolkits.computer_use.backends.linux.probes.probe_linux_capturable", probe)

    _tools_on_path(monkeypatch, "xdotool", "scrot")
    assert (await backend.check_permissions(probe_capture=True)).screen_recording_capturable is True

    probe.reset_mock()
    _tools_on_path(monkeypatch, "xdotool")
    assert (await backend.check_permissions(probe_capture=True)).screen_recording_capturable is False
    probe.assert_not_called()
