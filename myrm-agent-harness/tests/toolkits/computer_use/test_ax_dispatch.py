"""Integration tests for perception.ax_dispatch platform routing.

Exercises the REAL dispatch logic (no mocks of dispatch itself): scope/app_name
are routed verbatim to the matching platform perception module, and unsupported
backends fail with a clear RuntimeError. Only the leaf perception calls are mocked.
run_ax_call is exercised with real threads: where a blocking call runs, and that the loop keeps ticking meanwhile.
read_foreground_identity is exercised the same way: which platforms have a cheap identity read, and that it runs off
the loop thread.
"""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from myrm_agent_harness.toolkits.computer_use.dref.errors import AXTreeEmptyError
from myrm_agent_harness.toolkits.computer_use.dref.types import SnapshotMeta
from myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch import (
    capture_snapshot,
    inspect_backend,
    invoke_element,
    read_foreground_identity,
    run_ax_call,
)
from myrm_agent_harness.toolkits.computer_use.types import ActionResult

_DISPATCH = "myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch"


def _backend_named(name: str) -> MagicMock:
    backend = MagicMock()
    backend.__class__.__name__ = name
    return backend


@pytest.mark.parametrize(
    "platform,module",
    [
        ("MacOSBackend", "macos_ax"),
        ("WindowsBackend", "windows_ax"),
        ("LinuxBackend", "linux_ax"),
    ],
)
def test_capture_snapshot_routes_scope_and_app_name(platform: str, module: str) -> None:
    meta = SnapshotMeta(ref_count=1, app_name="Mail", window_title="Inbox", scope="target")
    snapshot = MagicMock(meta=meta, refs={"d0": MagicMock()})
    backend = _backend_named(platform)

    with patch(
        f"myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch.{module}.capture_ax_snapshot",
        return_value=snapshot,
    ) as mock_capture:
        out_meta, out_refs = capture_snapshot(backend, "target", "Mail")

    mock_capture.assert_called_once_with("target", app_name="Mail", query=None, role=None)
    assert out_meta is meta
    assert out_refs is snapshot.refs


@pytest.mark.parametrize(
    "platform,module",
    [
        ("MacOSBackend", "macos_ax"),
        ("WindowsBackend", "windows_ax"),
        ("LinuxBackend", "linux_ax"),
    ],
)
def test_capture_snapshot_routes_foreground_without_app(platform: str, module: str) -> None:
    meta = SnapshotMeta(ref_count=0, app_name="Finder", window_title="", scope="foreground")
    snapshot = MagicMock(meta=meta, refs={})
    backend = _backend_named(platform)

    with patch(
        f"myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch.{module}.capture_ax_snapshot",
        return_value=snapshot,
    ) as mock_capture:
        out_meta, out_refs = capture_snapshot(backend, "foreground", None)

    mock_capture.assert_called_once_with("foreground", app_name=None, query=None, role=None)
    assert out_meta is meta
    assert out_refs is snapshot.refs


def test_capture_snapshot_unsupported_backend_raises() -> None:
    with pytest.raises(RuntimeError, match="Unsupported backend"):
        capture_snapshot(_backend_named("UnsupportedBackend"), "foreground", None)


@pytest.mark.parametrize(
    "platform,module",
    [
        ("MacOSBackend", "macos_ax"),
        ("WindowsBackend", "windows_ax"),
        ("LinuxBackend", "linux_ax"),
    ],
)
def test_inspect_backend_routes(platform: str, module: str) -> None:
    expected = {"app_name": "Mail", "window_title": "Inbox", "app_id": "com.apple.mail"}
    with patch(
        f"myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch.{module}.inspect_foreground",
        return_value=expected,
    ) as mock_inspect:
        result = inspect_backend(_backend_named(platform))

    mock_inspect.assert_called_once_with()
    assert result == expected


def test_inspect_backend_unsupported_returns_fallback() -> None:
    assert inspect_backend(_backend_named("UnsupportedBackend")) == {"app_name": "", "window_title": "", "app_id": ""}


@pytest.mark.parametrize(
    "platform,module",
    [
        ("MacOSBackend", "macos_ax"),
        ("WindowsBackend", "windows_ax"),
        ("LinuxBackend", "linux_ax"),
    ],
)
def test_invoke_element_routes(platform: str, module: str) -> None:
    element = MagicMock()
    element.backend_key = "0"
    expected = ActionResult(success=True)
    with patch(
        f"myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch.{module}.invoke_ax_element",
        return_value=expected,
    ) as mock_invoke:
        result = invoke_element(_backend_named(platform), element, "click")

    if module == "linux_ax":
        # A Linux backend_key names its own application instance, so no app name is passed; role and name let
        # the invoke confirm the element is still the one the snapshot listed.
        mock_invoke.assert_called_once_with("0", "click", "", role=element.role, name=element.name)
    elif module == "macos_ax":
        # A macOS backend_key is a position in a list the script counts again: role and name let the script confirm
        # that the element it finds there is the one the snapshot listed.
        mock_invoke.assert_called_once_with("0", "click", "", app_name=None, role=element.role, name=element.name)
    else:
        mock_invoke.assert_called_once_with("0", "click", "", app_name=None)
    assert result.success is True


def test_invoke_element_unsupported_returns_error() -> None:
    element = MagicMock()
    result = invoke_element(_backend_named("UnsupportedBackend"), element, "click")
    assert result.success is False
    assert "Unsupported backend" in (result.error or "")


def test_desktop_snapshot_tool_schema_exposes_target_scope_and_app_name() -> None:
    """The real desktop_snapshot_tool must advertise scope='target' and app_name to the LLM."""
    from unittest.mock import AsyncMock

    from myrm_agent_harness.toolkits.computer_use.desktop_agent_tools import (
        create_desktop_tools,
    )
    from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession

    backend = MagicMock()
    backend.is_browser_active = AsyncMock(return_value=False)
    session = DesktopSession(backend=backend, config=MagicMock())
    tools = create_desktop_tools(session)
    snapshot_tool = next(t for t in tools if t.name == "desktop_snapshot_tool")

    args_schema = snapshot_tool.args_schema
    assert isinstance(args_schema, type)
    assert issubclass(args_schema, BaseModel)
    schema = args_schema.model_json_schema()
    props = schema["properties"]
    assert "scope" in props
    assert "app_name" in props

    scope_schema = props["scope"]
    assert "target" in scope_schema.get("enum", [])
    assert "foreground" in scope_schema.get("enum", [])

    app_desc = props["app_name"].get("description", "")
    assert "app name" in app_desc
    assert "target" in app_desc


class TestRunAxCall:
    """A blocking AX call leaves the event loop thread on macOS and stays inline everywhere else."""

    async def test_macos_runs_the_call_on_a_worker_thread(self) -> None:
        threads: list[int] = []

        def read(scope: str, *, app: str) -> tuple[str, str]:
            threads.append(threading.get_ident())
            return scope, app

        result = await run_ax_call(_backend_named("MacOSBackend"), read, "target", app="Mail")

        assert result == ("target", "Mail")
        assert threads
        assert threads[0] != threading.get_ident()

    @pytest.mark.parametrize("platform", ["WindowsBackend", "LinuxBackend", "UnsupportedBackend"])
    async def test_other_platforms_run_the_call_on_the_loop_thread(self, platform: str) -> None:
        threads: list[int] = []

        def read() -> str:
            threads.append(threading.get_ident())
            return "read"

        assert await run_ax_call(_backend_named(platform), read) == "read"
        assert threads == [threading.get_ident()]

    @pytest.mark.parametrize("platform", ["MacOSBackend", "WindowsBackend"])
    async def test_the_error_of_the_call_reaches_the_caller(self, platform: str) -> None:
        def read() -> None:
            raise AXTreeEmptyError("no window")

        with pytest.raises(AXTreeEmptyError, match="no window"):
            await run_ax_call(_backend_named(platform), read)

    async def test_the_loop_keeps_running_while_a_macos_call_blocks(self) -> None:
        loop_ticked = threading.Event()

        async def heartbeat() -> None:
            for _ in range(3):
                await asyncio.sleep(0)
            loop_ticked.set()

        def blocks_until_the_loop_has_ticked() -> str:
            # Run on the loop thread this would wait out the timeout: the heartbeat could not run until it returned.
            assert loop_ticked.wait(timeout=5), "the event loop did not run while the call blocked"
            return "read"

        beat = asyncio.create_task(heartbeat())
        result = await run_ax_call(_backend_named("MacOSBackend"), blocks_until_the_loop_has_ticked)
        await beat

        assert result == "read"


class TestReadForegroundIdentity:
    """The foreground window's identity from one subprocess read: macOS and Linux have one, on a worker thread."""

    async def test_macos_reads_the_osascript_identity_on_a_worker_thread(self) -> None:
        threads: list[int] = []

        def read() -> tuple[str, str, str]:
            threads.append(threading.get_ident())
            return "Google Chrome", "Chase - Sign in", "com.google.Chrome"

        with patch(f"{_DISPATCH}.macos_ax.read_foreground_meta", side_effect=read):
            identity = await read_foreground_identity(_backend_named("MacOSBackend"))

        assert identity == ("Google Chrome", "Chase - Sign in", "com.google.Chrome")
        assert threads
        assert threads[0] != threading.get_ident()

    async def test_linux_reads_the_x11_window_on_a_worker_thread(self) -> None:
        threads: list[int] = []

        def read() -> tuple[str, str]:
            threads.append(threading.get_ident())
            return "Alacritty", "sudo -i"

        with patch(f"{_DISPATCH}.linux_x11.read_foreground_meta", side_effect=read):
            identity = await read_foreground_identity(_backend_named("LinuxBackend"))

        assert identity == ("Alacritty", "sudo -i", "")
        assert threads
        assert threads[0] != threading.get_ident()

    @pytest.mark.parametrize("platform", ["WindowsBackend", "UnsupportedBackend"])
    async def test_a_platform_without_a_cheap_read_answers_an_unknown_identity(self, platform: str) -> None:
        with (
            patch(f"{_DISPATCH}.macos_ax.read_foreground_meta") as macos_read,
            patch(f"{_DISPATCH}.linux_x11.read_foreground_meta") as linux_read,
        ):
            identity = await read_foreground_identity(_backend_named(platform))

        assert identity == ("", "", "")
        macos_read.assert_not_called()
        linux_read.assert_not_called()
