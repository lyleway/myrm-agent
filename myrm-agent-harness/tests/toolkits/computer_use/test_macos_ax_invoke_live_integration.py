"""The macOS AX invoke against a window this test builds and owns (real osascript, no mock).

The window belongs to a throw-away accessory app compiled from `fixtures/ax_fixture_app.m`, placed off every display
and never frontmost. Every read and every invoke names that process, and a read the system answers with an empty tree
is retried rather than handed to the application in front, which is what `capture_ax_snapshot` does for a target it
cannot read: nothing on the user's desktop is read or touched. What is checked is the delivery itself: a click that
reaches a control is counted by the app, and one that must not reach any control leaves the count at zero.

Marked ``integration``: run on purpose with ``-m integration``. Skipped off macOS, without ``clang``, and when the
host has not granted macOS Accessibility.
"""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.computer_use.dref.errors import AXPermissionRequiredError, AXTreeEmptyError
from myrm_agent_harness.toolkits.computer_use.dref.types import ElementRef
from myrm_agent_harness.toolkits.computer_use.perception.ax_result import AxFailure, AxInvokeResult
from myrm_agent_harness.toolkits.computer_use.perception.macos_ax import invoke_ax_element
from myrm_agent_harness.toolkits.computer_use.perception.macos_ax.capture import _parse_ax_output, _run_ax_snapshot
from myrm_agent_harness.toolkits.computer_use.perception.macos_ax.scripts import _build_ax_snapshot_script

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "darwin", reason="drives the macOS accessibility stack"),
    pytest.mark.skipif(shutil.which("clang") is None, reason="the fixture app is compiled with clang"),
]

_SOURCE = Path(__file__).parent / "fixtures" / "ax_fixture_app.m"
_STARTUP_SECONDS = 15
# Under load the system answers a read with an empty tree for a moment; the window has not gone anywhere.
_EMPTY_READ_SECONDS = 15
_SETTLE_SECONDS = 0.4


class FixtureApp:
    """One running instance: stdin commands change its window, stdout lines report what its controls received."""

    def __init__(self, binary: Path) -> None:
        self.name = binary.name
        self._process = subprocess.Popen(
            [str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8", bufsize=1
        )
        self._lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def wait_until_visible(self) -> None:
        self._wait_for("ready")
        self._wait_for_window()

    def _pump(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            self._lines.put(line.strip())

    def _wait_for(self, line: str) -> None:
        deadline = time.monotonic() + _STARTUP_SECONDS
        while time.monotonic() < deadline:
            try:
                if self._lines.get(timeout=0.1) == line:
                    return
            except queue.Empty:
                continue
        raise AssertionError(f"the fixture app never said {line!r}")

    def _wait_for_system_events(self, expression: str, expected: str) -> None:
        """System Events follows the process by a moment: it lists the window after the app says it is ready and keeps
        listing the process after it has exited."""
        script = f'tell application "System Events" to return {expression}'
        deadline = time.monotonic() + _STARTUP_SECONDS
        while time.monotonic() < deadline:
            shown = subprocess.run(["osascript", "-e", script], capture_output=True, encoding="utf-8", timeout=20)
            if shown.returncode == 0 and shown.stdout.strip() == expected:
                return
            time.sleep(0.2)
        raise AssertionError(f"System Events never answered {expected!r} to: {expression}")

    def _wait_for_window(self) -> None:
        self._wait_for_system_events(f'count of windows of process "{self.name}"', "1")

    def wait_until_gone(self) -> None:
        self._wait_for_system_events(f'exists process "{self.name}"', "false")

    def command(self, *words: str) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write(" ".join(words) + "\n")
        self._process.stdin.flush()
        self._wait_for("ok")
        time.sleep(_SETTLE_SECONDS)

    def snapshot(self) -> dict[str, ElementRef]:
        """What the fixture window shows now.

        `capture_ax_snapshot` answers a target it cannot read with the application in front; this read only runs the
        script that names the fixture process, so an empty answer is retried and in the end fails.
        """
        script = _build_ax_snapshot_script(target_app=self.name)
        deadline = time.monotonic() + _EMPTY_READ_SECONDS
        while True:
            try:
                snapshot = _parse_ax_output(_run_ax_snapshot(script), effective_scope="target")
            except AXTreeEmptyError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)
            else:
                assert snapshot.meta.app_name == self.name, "the snapshot is not of the fixture app"
                return snapshot.refs

    def element(self, role: str, name: str) -> ElementRef:
        return next(ref for ref in self.snapshot().values() if (ref.role, ref.name) == (role, name))

    def invoke(self, ref: ElementRef, action: str = "click", text: str = "") -> AxInvokeResult:
        return invoke_ax_element(ref.backend_key, action, text, app_name=self.name, role=ref.role, name=ref.name)

    def received(self) -> list[str]:
        """What the controls reported since the last call."""
        time.sleep(_SETTLE_SECONDS)
        reported = []
        while not self._lines.empty():
            reported.append(self._lines.get_nowait())
        return reported

    def close(self) -> None:
        if self._process.poll() is not None:
            return  # a test that ended the app has nothing left to quit
        try:
            assert self._process.stdin is not None
            self._process.stdin.write("quit\n")
            self._process.stdin.flush()
            self._process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self._process.kill()


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # The process name is the file name: one per run keeps a leftover instance from being read instead.
    built = tmp_path_factory.mktemp("ax_fixture") / f"SdcAxFixture{os.getpid()}"
    subprocess.run(
        ["clang", "-fobjc-arc", "-framework", "AppKit", str(_SOURCE), "-o", str(built)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return built


@pytest.fixture
def app(binary: Path) -> Iterator[FixtureApp]:
    running = FixtureApp(binary)
    try:
        running.wait_until_visible()
        try:
            running.snapshot()
        except AXPermissionRequiredError as exc:
            pytest.skip(f"macOS Accessibility permission not granted: {exc}")
        yield running
    finally:
        running.close()


def test_a_click_on_an_unchanged_control_reaches_it_every_time(app: FixtureApp) -> None:
    send = app.element("AXButton", "Send")

    results = [app.invoke(send) for _ in range(5)]

    assert [result.success for result in results] == [True] * 5
    assert app.received() == ["click Send"] * 5


def test_a_control_that_moved_in_the_tree_is_not_clicked_in_its_place(app: FixtureApp) -> None:
    send = app.element("AXButton", "Send")
    app.command("insert", "Notification")

    result = app.invoke(send)

    assert result.failure is AxFailure.STALE
    assert app.received() == []
    assert app.invoke(app.element("AXButton", "Send")).success
    assert app.received() == ["click Send"]


def test_a_renamed_control_is_not_clicked(app: FixtureApp) -> None:
    cancel = app.element("AXButton", "Cancel")
    app.command("rename", "Cancel", "Dismiss")

    result = app.invoke(cancel)

    assert result.failure is AxFailure.STALE
    assert app.received() == []


def test_a_removed_control_and_the_ones_that_shifted_up_are_not_clicked(app: FixtureApp) -> None:
    send = app.element("AXButton", "Send")
    cancel = app.element("AXButton", "Cancel")
    app.command("remove", "Send")

    results = [app.invoke(send), app.invoke(cancel)]

    assert [result.failure for result in results] == [AxFailure.STALE, AxFailure.STALE]
    assert app.received() == []


def test_a_field_whose_value_changed_is_not_written(app: FixtureApp) -> None:
    draft = app.element("AXTextField", "draft")
    app.command("draft", "draft2")

    result = app.invoke(draft, "fill", "hello")

    assert result.failure is AxFailure.STALE
    assert app.element("AXTextField", "draft2").name == "draft2"


def test_a_fill_on_an_unchanged_field_is_written(app: FixtureApp) -> None:
    draft = app.element("AXTextField", "draft")

    result = app.invoke(draft, "fill", "hello")

    assert result.success
    assert app.element("AXTextField", "hello").role == "AXTextField"


def test_a_title_with_a_separator_and_non_ascii_text_is_still_found(app: FixtureApp) -> None:
    """The snapshot row escapes the title; the check applies the same escape to the live control."""
    app.command("rename", "Cancel", "A|B发送")
    renamed = app.element("AXButton", "A/B发送")

    result = app.invoke(renamed)

    assert result.success
    assert app.received() == ["click A|B发送"]


# What real applications write into a title: none holds an ASCII space, which the fixture's commands split on.
_TITLES = [
    "\U0001f44d",  # an emoji, two UTF-16 units
    "Save\u2026",  # the ellipsis macOS puts after a command that asks for more
    "Don\u2019t",  # the curly apostrophe of the system dialogs
    "A\u00a0B",  # a no-break space
    "Cafe\u0301",  # an accent written as a combining mark, not as a precomposed letter
    'say"hi"\\',  # the two characters a script literal has to escape
]


def test_a_title_in_any_script_is_found_again_exactly(app: FixtureApp) -> None:
    """The check reads a title back the way the snapshot did: one it could not would leave its control stale for good."""
    current = "Cancel"
    for title in _TITLES:
        app.command("rename", current, title)
        current = title

        result = app.invoke(app.element("AXButton", title))

        assert result.success, title
        assert app.received() == [f"click {title}"], title


def test_a_title_that_differs_only_by_case_is_another_control(app: FixtureApp) -> None:
    """AppleScript ignores case unless told to consider it, and the identity check tells it to."""
    cancel = app.element("AXButton", "Cancel")
    app.command("rename", "Cancel", "CANCEL")

    result = app.invoke(cancel)

    assert result.failure is AxFailure.STALE
    assert app.received() == []


def test_a_field_that_holds_a_document_is_still_found(app: FixtureApp) -> None:
    """An unnamed field is named by its value, so a field holding a document is named by the whole document."""
    document = "A" * 200_000
    assert app.invoke(app.element("AXTextField", "draft"), "fill", document).success

    result = app.invoke(app.element("AXTextField", document), "fill", "x")

    assert result.success


def test_an_application_that_has_quit_is_stale(app: FixtureApp) -> None:
    """The system names a process that is gone only by an error number, and the number alone gives the class."""
    send = app.element("AXButton", "Send")
    app.close()
    app.wait_until_gone()

    result = app.invoke(send)

    assert result.failure is AxFailure.STALE


def test_a_secure_field_has_no_press_action_and_is_not_clicked(app: FixtureApp) -> None:
    password = app.element("AXSecureTextField", "Password")

    result = app.invoke(password)

    assert result.failure is AxFailure.UNSUPPORTED
    assert app.received() == []


def test_every_row_of_a_fresh_snapshot_passes_the_identity_check(app: FixtureApp) -> None:
    """A row that failed the check straight after it was read would make every action on that control stale."""
    refs = app.snapshot().values()

    failures = {ref.name: app.invoke(ref).failure for ref in refs}

    assert AxFailure.STALE not in failures.values(), failures
