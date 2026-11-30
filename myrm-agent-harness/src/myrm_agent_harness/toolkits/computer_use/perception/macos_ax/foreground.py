"""macOS frontmost application identity.

[INPUT]
- capture::capture_ax_snapshot (POS: AX capture whose meta describes the foreground app)
- scripts::_ESCAPE_HANDLERS (POS: the handlers that make a text read from the screen one delimiter-free output field)
- dref.errors::AXPermissionRequiredError, AXTreeEmptyError (POS: AX error types)

[OUTPUT]
- inspect_foreground: the frontmost application's name, window title and bundle id, blank where they cannot be read
- read_foreground_meta: the frontmost app's name, window title and bundle id from one osascript read (no tree, no window touched)

[POS]
Foreground probe of the macOS AX backend: a full capture when the tree is readable, a single osascript read of the
app identity when it is not (the same read is offered alone for callers that must not walk the tree).
"""

from __future__ import annotations

import subprocess

from myrm_agent_harness.toolkits.computer_use.dref.errors import AXPermissionRequiredError, AXTreeEmptyError

from .capture import capture_ax_snapshot
from .scripts import _ESCAPE_HANDLERS

# The script returns one `|||`-separated line, so its three text fields are escaped like those of a snapshot.
_FOREGROUND_LINE_HANDLER = """on foregroundLine(appName, winTitle, bundleId)
    return (my escapeText(appName)) & "|||" & (my escapeText(winTitle)) & "|||" & (my escapeText(bundleId))
end foregroundLine"""

_AX_FOREGROUND_META_SCRIPT = f"""
{_ESCAPE_HANDLERS}

{_FOREGROUND_LINE_HANDLER}

tell application "System Events"
    set frontApp to first application process whose frontmost is true
    set appName to name of frontApp
    set bundleId to ""
    try
        set bundleId to bundle identifier of frontApp
    end try
    set winTitle to ""
    try
        set winTitle to name of window 1 of frontApp
    end try
    return my foregroundLine(appName, winTitle, bundleId)
end tell
"""


def read_foreground_meta() -> tuple[str, str, str]:
    """(application name, window title, bundle id) of the frontmost application from one osascript read.

    No accessibility tree is read and no window is touched, unlike ``capture_ax_snapshot``, which restores a minimized
    window. A field that cannot be read is empty; a timeout or a failed script empties all three.
    """
    try:
        result = subprocess.run(
            ["osascript", "-e", _AX_FOREGROUND_META_SCRIPT],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired:
        return "", "", ""
    if result.returncode != 0:
        return "", "", ""
    parts = result.stdout.strip().split("|||")
    app_name = parts[0] if parts else ""
    window_title = parts[1] if len(parts) > 1 else ""
    app_id = parts[2] if len(parts) > 2 else ""
    return app_name, window_title, app_id


def inspect_foreground() -> dict[str, str]:
    """The frontmost application as ``app_name``, ``window_title`` and ``app_id``; blank where it cannot be read."""
    try:
        snapshot = capture_ax_snapshot("foreground")
    except AXPermissionRequiredError:
        return {"app_name": "", "window_title": "", "app_id": ""}
    except AXTreeEmptyError:
        app_name, window_title, app_id = read_foreground_meta()
        return {"app_name": app_name, "window_title": window_title, "app_id": app_id}
    meta = snapshot.meta
    return {"app_name": meta.app_name, "window_title": meta.window_title, "app_id": meta.app_id}
