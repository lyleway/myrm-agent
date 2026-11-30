"""Typed errors for semantic desktop element references.

[INPUT]
- (none)

[OUTPUT]
- ElementRefError, DRefStaleError, AXPermissionRequiredError, AXTreeEmptyError
- FocusChangedError

[POS]
Typed error hierarchy for @dref desktop element reference operations.
"""

from __future__ import annotations


class ElementRefError(Exception):
    """Base error for element reference operations."""


class DRefStaleError(ElementRefError):
    """Raised when a @dref no longer matches the current UI tree."""

    def __init__(self, ref_id: str, message: str | None = None) -> None:
        self.ref_id = ref_id
        detail = message or (
            f"Element ref '{ref_id}' is stale or invalid. "
            "Call desktop_snapshot_tool again before desktop_interact_tool."
        )
        super().__init__(detail)


class AXPermissionRequiredError(ElementRefError):
    """Raised when OS accessibility permissions are missing.

    Recoverable: the same call succeeds once the user grants access. The message has the agent ask for the grant and
    repeat the call afterwards, which is what the desktop control rule says, so the user's original request carries on
    without being restated.
    """

    def __init__(self, platform: str, settings_deeplink: str = "") -> None:
        grant_hint = (
            f"grant access via {settings_deeplink} (or System Settings)"
            if settings_deeplink
            else "grant access in System Settings"
        )
        super().__init__(
            f"Accessibility permission required on {platform}. "
            f"Ask the user to {grant_hint} and reply when done. "
            "After they reply, continue their original request by calling this tool again with the same arguments."
        )


class FocusChangedError(ElementRefError):
    """Raised when a background operation disturbed the foreground app.

    Retryable: the message has the agent re-snapshot the target app and repeat the call.
    """

    def __init__(self, expected: str = "", actual: str = "") -> None:
        detail = f" (expected foreground '{expected}', now '{actual}')" if expected or actual else ""
        super().__init__(
            f"Foreground app changed during background operation{detail}. "
            "The action may have leaked to the wrong app: do NOT assume success. "
            "Re-snapshot the target app and retry the same call."
        )


class AXTreeEmptyError(ElementRefError):
    """Raised when no interactive AX nodes are available."""

    def __init__(self, reason: str = "") -> None:
        suffix = f" ({reason})" if reason else ""
        super().__init__(f"Accessibility tree is empty{suffix}. Use desktop_vision_tool for canvas/custom-rendered UI.")
