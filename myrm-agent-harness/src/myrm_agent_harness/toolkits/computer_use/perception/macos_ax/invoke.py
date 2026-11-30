"""macOS AX element invocation via AppleScript.

[INPUT]
- scripts::_AX_INVOKE_SCRIPT, _build_ax_invoke_script (POS: the osascript text of one element action)
- perception.ax_result::{AxFailure, AxInvokeResult} (POS: typed outcome of a native action)

[OUTPUT]
- invoke_ax_element: AX element invocation with targeted app support, acting only on the element whose role and name the capture reported; a failure says whether anything may have been delivered

[POS]
Invoke half of the macOS AX backend; the element is addressed by the backend key a capture produced, which is an index into a list the script counts again, so the script checks the role and name of what it finds there before it acts.
"""

from __future__ import annotations

import errno
import os
import re
import subprocess

from myrm_agent_harness.toolkits.computer_use.perception.ax_result import AxFailure, AxInvokeResult

from .scripts import _AX_INVOKE_SCRIPT, _build_ax_invoke_script

# AppleScript error numbers (the localized message text varies, the number does not): the object or the list index
# the script asked for does not exist, so the element or its window is gone.
_ELEMENT_GONE = frozenset({"-1728", "-1719"})
# osascript may not drive the UI (assistive access, or sending Apple events to System Events): nothing ran.
_NOT_PERMITTED = frozenset({"-25211", "-1743"})
_ERROR_NUMBER = re.compile(r"\((-?\d+)\)\s*$")

# What a script that ran to its end answers besides ``OK``. Both are answered before anything is sent to the element,
# so each proves that nothing was delivered; any other text is an answer nobody expects.
_VERDICTS: dict[str, tuple[AxFailure, str]] = {
    "STALE": (AxFailure.STALE, "The element at that position is not the one the snapshot found"),
    "UNSUPPORTED": (AxFailure.UNSUPPORTED, "The element has no press action"),
}


def _permission_denied(stderr: str) -> bool:
    return "不允许辅助访问" in stderr or "not allowed assistive" in stderr.lower()


def _launchable(argv: list[str]) -> bool:
    """Whether a process can be started with *argv*.

    Python refuses the launch before the script runs for a NUL (it ends a C string) and for a surrogate that stands for
    no byte (all but U+DC80 to U+DCFF, which stand for raw bytes), so a script that never started delivered nothing.
    """
    try:
        return not any(b"\0" in os.fsencode(argument) for argument in argv)
    except UnicodeEncodeError:
        return False


def _classify_script_error(stderr: str, returncode: int, ax_action: str) -> AxFailure:
    """What a failed script run proves about delivery.

    A value that could not be set was not set, so a failed fill leaves the element as it was. A failed click proves
    nothing: the press may have run before the application answered with the error.
    """
    number = match.group(1) if (match := _ERROR_NUMBER.search(stderr)) else ""
    if number in _NOT_PERMITTED:
        return AxFailure.UNSUPPORTED
    if number in _ELEMENT_GONE:
        return AxFailure.STALE
    if returncode > 0 and ax_action == "fill":
        return AxFailure.UNSUPPORTED
    return AxFailure.UNKNOWN


def invoke_ax_element(
    backend_key: str,
    action: str,
    text: str = "",
    app_name: str | None = None,
    *,
    role: str,
    name: str,
) -> AxInvokeResult:
    """One action on the element a capture keyed *backend_key*, if it is still the one named by *role* and *name*.

    The key is a position in a list the script counts again, and a position shifts whenever an element appears or
    goes above it, so the script reads the role and name of what it finds there the way the capture did and answers
    ``STALE`` without sending anything when they differ.
    """
    normalized_action = action.lower()
    if normalized_action in {"dblclick", "double_click"}:
        normalized_action = "click"
    # `type` is not performed here: it is refused as unsupported, so the caller's coordinate fallback types the keys.
    if normalized_action not in {
        "click",
        "fill",
        "set_value",
        "press",
        "focus",
        "hover",
        "toggle",
        "expand",
        "collapse",
        "invoke",
        "check",
        "uncheck",
    }:
        return AxInvokeResult.failed(AxFailure.UNSUPPORTED, f"Unsupported AX action: {action}")

    ax_action = "fill" if normalized_action in {"fill", "set_value"} else "click"
    invoke_script = _build_ax_invoke_script(target_app=app_name) if app_name else _AX_INVOKE_SCRIPT
    argv = ["osascript", "-e", invoke_script, ax_action, backend_key, text, role, name]
    if not _launchable(argv):
        return AxInvokeResult.failed(
            AxFailure.UNSUPPORTED, "The application, element name or text holds a character the AX script cannot take"
        )
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        return AxInvokeResult.failed(AxFailure.UNKNOWN, "AX invoke timed out")
    except OSError as exc:
        # The kernel refused the launch, so the script never ran. The arguments of one process hold about a megabyte,
        # and the name of a control that is a whole document does not fit; any other launch failure is not classified.
        if exc.errno != errno.E2BIG:
            raise
        return AxInvokeResult.failed(AxFailure.UNSUPPORTED, "The element's name or text is too long for the AX script")

    if result.returncode != 0:
        stderr = result.stderr.strip()
        if _permission_denied(stderr):
            return AxInvokeResult.failed(AxFailure.UNSUPPORTED, "Accessibility permission required on macOS")
        failure = _classify_script_error(stderr, result.returncode, ax_action)
        return AxInvokeResult.failed(failure, stderr or "AX invoke failed")

    verdict = result.stdout.strip()
    if verdict == "OK":
        return AxInvokeResult.delivered(f"AX {ax_action} succeeded")
    if verdict in _VERDICTS:
        failure, message = _VERDICTS[verdict]
        return AxInvokeResult.failed(failure, message)
    return AxInvokeResult.failed(AxFailure.UNKNOWN, verdict or "AX invoke failed")
