"""The macOS invoke script acts only on the element a capture named: what it reads, compares and does first.

A capture keys an element by its position in a list the invoke script counts again, and a position shifts whenever an
element appears above it. The script therefore reads the element it finds the way the capture did, compares its role
and name with the ones the capture reported, and sends nothing on a mismatch. The structure of the script is checked
as text, and the one comparison is run by osascript on plain values: no test here addresses an application.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from myrm_agent_harness.toolkits.computer_use.perception.macos_ax.scripts import (
    _AX_INVOKE_SCRIPT,
    _AX_SNAPSHOT_SCRIPT,
    _ELEMENT_HANDLERS,
    _ESCAPE_HANDLERS,
    _applescript_literal,
    _build_ax_invoke_script,
)

requires_osascript = pytest.mark.skipif(shutil.which("osascript") is None, reason="osascript is macOS-only")


def _before(script: str, earlier: str, later: str) -> bool:
    return script.index(earlier) < script.index(later)


def test_the_capture_and_the_invoke_read_an_element_with_the_same_handlers() -> None:
    """One definition of what an element is called: the two scripts cannot drift apart."""
    for script in (_AX_SNAPSHOT_SCRIPT, _AX_INVOKE_SCRIPT, _build_ax_invoke_script(target_app="Finder")):
        assert _ELEMENT_HANDLERS in script
    assert "my elementFields(elem, elemRole)" in _AX_SNAPSHOT_SCRIPT
    assert "my elementFields(elem, role of elem)" in _AX_INVOKE_SCRIPT


def test_the_invoke_script_compares_the_element_before_it_sends_anything() -> None:
    script = _AX_INVOKE_SCRIPT
    check = "if not my isSameElement(elemFieldList, expectedRole, expectedName) then return"
    assert check in script
    for delivery in ("set value of elem to inputText", 'perform action "AXPress" of elem'):
        assert _before(script, check, delivery), delivery


def test_an_element_that_cannot_be_read_is_not_the_element_the_capture_named() -> None:
    script = _AX_INVOKE_SCRIPT
    read = script.index("set elemFieldList to my elementFields(elem, role of elem)")
    failed_read = script.index("on error", read)
    assert script.index('return "STALE"', failed_read) < script.index("if not my isSameElement(")


def test_the_comparison_is_made_with_case_considered() -> None:
    """AppleScript ignores case unless told not to, and a name that differs only in case is another element."""
    handler = _ELEMENT_HANDLERS[_ELEMENT_HANDLERS.index("on isSameElement") :]
    assert _before(handler, "considering case", "is expectedRole and liveName is expectedName")


def test_a_control_without_a_press_action_is_reported_before_it_is_pressed() -> None:
    """`perform` ignores an action the element lacks and reports success, so the action list decides."""
    script = _AX_INVOKE_SCRIPT
    assert 'if not canPress then return "UNSUPPORTED"' in script
    assert _before(script, "name of actions of elem", 'perform action "AXPress" of elem')
    assert _before(script, 'if not canPress then return "UNSUPPORTED"', 'perform action "AXPress" of elem')


def test_the_script_presses_once_and_never_clicks_with_the_mouse() -> None:
    """A press that fails may have run: a second attempt would deliver twice, a mouse click lands on whatever is there."""
    assert "click elem" not in _AX_INVOKE_SCRIPT
    assert _AX_INVOKE_SCRIPT.count('perform action "AXPress"') == 1


_SAME_ELEMENT = {
    "same role and name": (("AXButton", "Send", ""), "AXButton", "Send", True),
    "another name": (("AXButton", "Send", ""), "AXButton", "Cancel", False),
    "another role": (("AXButton", "Send", ""), "AXLink", "Send", False),
    "another case": (("AXButton", "Send", ""), "AXButton", "send", False),
    "no name: its value names it": (("AXTextField", "", "draft"), "AXTextField", "draft", True),
    "no name: another value": (("AXTextField", "", "draft"), "AXTextField", "draft2", False),
    "no name and no value": (("AXTextField", "", ""), "AXTextField", "", True),
    "a named element is not known by its value": (("AXTextField", "Subject", "draft"), "AXTextField", "draft", False),
    "the row carries the escaped value": (("AXTextField", "", "a|b"), "AXTextField", "a/b", True),
    "the row carries the escaped name": (("AXButton", "a|b", ""), "AXButton", "a/b", True),
    "a line break is a space in the row": (("AXButton", "Two\nlines", ""), "AXButton", "Two lines", True),
    "a password field stays a password field": (
        ("AXSecureTextField", "Password", ""),
        "AXTextField",
        "Password",
        False,
    ),
}


@requires_osascript
@pytest.mark.parametrize(("fields", "role", "name", "same"), list(_SAME_ELEMENT.values()), ids=list(_SAME_ELEMENT))
def test_the_comparison_matches_what_a_snapshot_row_reports(
    fields: tuple[str, str, str], role: str, name: str, same: bool
) -> None:
    """The handlers run in osascript on plain values; the `tell` blocks inside them are never entered."""
    live = ", ".join(_applescript_literal(field) for field in fields)
    script = (
        f"{_ESCAPE_HANDLERS}\n\n{_ELEMENT_HANDLERS}\n\n"
        f"return my isSameElement({{{live}}}, {_applescript_literal(role)}, {_applescript_literal(name)})"
    )
    result = subprocess.run(["osascript", "-e", script], capture_output=True, encoding="utf-8", timeout=30)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ("true" if same else "false")
