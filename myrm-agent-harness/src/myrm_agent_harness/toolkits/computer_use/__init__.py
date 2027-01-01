"""Computer Use toolkit — semantic desktop control (SDC).

Public API:
- create_desktop_tools: factory for LangChain tools
- create_desktop_session: session factory
- DesktopSession: semantic desktop session with @dref registry
- exclude_capture_windows: keep a host's overlay windows out of a session's screenshots
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.computer_use.capture_exclusion import exclude_capture_windows
    from myrm_agent_harness.toolkits.computer_use.desktop_agent_tools import create_desktop_tools
    from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession, create_desktop_session
    from myrm_agent_harness.toolkits.computer_use.envelope import (
        EnvelopeCheckResult,
        IntentEnvelopeSpec,
        WindowHierarchyContext,
        check_envelope_action,
    )
    from myrm_agent_harness.toolkits.computer_use.mcp_server import (
        DesktopMCPServer,
        get_request_desktop_session,
        register_desktop_mcp_tools,
        reset_request_desktop_session,
        set_request_desktop_session,
    )
    from myrm_agent_harness.toolkits.computer_use.safety import (
        PhysicalSleepInterruptionError,
        ScreenLockedInterruptionError,
        check_screen_lock_safety,
        ensure_screen_safe,
    )
    from myrm_agent_harness.toolkits.computer_use.screen_detector import (
        ScreenDetector,
        get_default_screen_detector,
        hid_idle_seconds,
    )
    from myrm_agent_harness.toolkits.computer_use.session import ComputerSession, create_computer_session
    from myrm_agent_harness.toolkits.computer_use.types import ScreenLockState

_EXPORTS: dict[str, tuple[str, str]] = {
    "ComputerSession": ("myrm_agent_harness.toolkits.computer_use.session", "ComputerSession"),
    "DesktopMCPServer": ("myrm_agent_harness.toolkits.computer_use.mcp_server", "DesktopMCPServer"),
    "DesktopSession": ("myrm_agent_harness.toolkits.computer_use.desktop_session", "DesktopSession"),
    "EnvelopeCheckResult": ("myrm_agent_harness.toolkits.computer_use.envelope", "EnvelopeCheckResult"),
    "IntentEnvelopeSpec": ("myrm_agent_harness.toolkits.computer_use.envelope", "IntentEnvelopeSpec"),
    "PhysicalSleepInterruptionError": ("myrm_agent_harness.toolkits.computer_use.safety", "PhysicalSleepInterruptionError"),
    "ScreenDetector": ("myrm_agent_harness.toolkits.computer_use.screen_detector", "ScreenDetector"),
    "ScreenLockState": ("myrm_agent_harness.toolkits.computer_use.types", "ScreenLockState"),
    "ScreenLockedInterruptionError": ("myrm_agent_harness.toolkits.computer_use.safety", "ScreenLockedInterruptionError"),
    "WindowHierarchyContext": ("myrm_agent_harness.toolkits.computer_use.envelope", "WindowHierarchyContext"),
    "check_envelope_action": ("myrm_agent_harness.toolkits.computer_use.envelope", "check_envelope_action"),
    "check_screen_lock_safety": ("myrm_agent_harness.toolkits.computer_use.safety", "check_screen_lock_safety"),
    "create_computer_session": ("myrm_agent_harness.toolkits.computer_use.session", "create_computer_session"),
    "create_desktop_session": ("myrm_agent_harness.toolkits.computer_use.desktop_session", "create_desktop_session"),
    "create_desktop_tools": ("myrm_agent_harness.toolkits.computer_use.desktop_agent_tools", "create_desktop_tools"),
    "ensure_screen_safe": ("myrm_agent_harness.toolkits.computer_use.safety", "ensure_screen_safe"),
    "exclude_capture_windows": ("myrm_agent_harness.toolkits.computer_use.capture_exclusion", "exclude_capture_windows"),
    "get_default_screen_detector": ("myrm_agent_harness.toolkits.computer_use.screen_detector", "get_default_screen_detector"),
    "get_request_desktop_session": ("myrm_agent_harness.toolkits.computer_use.mcp_server", "get_request_desktop_session"),
    "hid_idle_seconds": ("myrm_agent_harness.toolkits.computer_use.screen_detector", "hid_idle_seconds"),
    "register_desktop_mcp_tools": ("myrm_agent_harness.toolkits.computer_use.mcp_server", "register_desktop_mcp_tools"),
    "reset_request_desktop_session": ("myrm_agent_harness.toolkits.computer_use.mcp_server", "reset_request_desktop_session"),
    "set_request_desktop_session": ("myrm_agent_harness.toolkits.computer_use.mcp_server", "set_request_desktop_session"),
}

__all__ = [
    "ComputerSession",
    "DesktopMCPServer",
    "DesktopSession",
    "EnvelopeCheckResult",
    "IntentEnvelopeSpec",
    "PhysicalSleepInterruptionError",
    "ScreenDetector",
    "ScreenLockState",
    "ScreenLockedInterruptionError",
    "WindowHierarchyContext",
    "check_envelope_action",
    "check_screen_lock_safety",
    "create_computer_session",
    "create_desktop_session",
    "create_desktop_tools",
    "ensure_screen_safe",
    "exclude_capture_windows",
    "get_default_screen_detector",
    "get_request_desktop_session",
    "hid_idle_seconds",
    "register_desktop_mcp_tools",
    "reset_request_desktop_session",
    "set_request_desktop_session",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
