"""Safety guardrails for desktop control tools.

Covered guardrails:
- Blocked key combos: prevents dangerous system shortcuts, judged on the canonical combination the key interpreter returns
- Dangerous type-text patterns: prevents shell injection via typed text
- Sensitive app guard: prevents interaction with financial, communication, and password management applications; a refusal names the matched application or keyword and never the window title
- Screen lock and physical sleep gate: hard interruption on locked or asleep desktop

[INPUT]
- myrm_agent_harness.toolkits.computer_use.iphone_mirror::is_iphone_mirror_app (POS: iPhone Mirroring probe and viewport gate)
- myrm_agent_harness.toolkits.computer_use.keys.model::KeyCombo (POS: the canonical key combination; type only)
- myrm_agent_harness.toolkits.computer_use.types::ModifierKey (POS: Shared type definitions consumed by all computer_use submodules)
- myrm_agent_harness.toolkits.computer_use.screen_detector::get_default_screen_detector (POS: Desktop lock-screen and physical sleep detection gate)

[OUTPUT]
- ScreenLockedInterruptionError, PhysicalSleepInterruptionError, check_screen_lock_safety, ensure_screen_safe
- SCREEN_LOCKED_REFUSAL, DISPLAY_SLEEPING_REFUSAL, SNAPSHOT_SCREEN_LOCKED_REFUSAL, SNAPSHOT_DISPLAY_SLEEPING_REFUSAL (model-facing refusal wording for an unusable screen)
- is_blocked_key_combo, is_dangerous_type_text, is_sensitive_app

[POS]
Desktop safety guardrail layer. Intercepts dangerous keystrokes, sensitive applications, and screen lock/sleep states.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.computer_use.iphone_mirror import (
    is_iphone_mirror_app,
    is_iphone_mirror_connect_window,
)
from myrm_agent_harness.toolkits.computer_use.types import ModifierKey, ScreenLockState

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType
    from myrm_agent_harness.toolkits.computer_use.keys.model import KeyCombo

# Key combinations that end the session, wipe data or close the window in front, as (modifiers, main key): the
# canonical combination of the key interpreter, matched exactly.
_BLOCKED_KEY_COMBOS: frozenset[tuple[frozenset[ModifierKey], str]] = frozenset(
    {
        (frozenset({"meta", "shift"}), "backspace"),
        (frozenset({"meta", "alt"}), "backspace"),
        (frozenset({"meta", "ctrl"}), "q"),
        (frozenset({"meta", "shift"}), "q"),
        (frozenset({"meta", "alt", "shift"}), "q"),
        (frozenset({"ctrl", "alt"}), "delete"),
        (frozenset({"alt"}), "f4"),
    }
)
# `meta+l` locks Windows and most Linux desktops; on macOS the same keys are the address bar of a browser.
_BLOCKED_KEY_COMBOS_OUTSIDE_MACOS: frozenset[tuple[frozenset[ModifierKey], str]] = frozenset(
    {(frozenset({"meta"}), "l")}
)

_DANGEROUS_TYPE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"curl\s+[^|]*\|\s*(?:ba)?sh", re.IGNORECASE),
    re.compile(r"wget\s+[^|]*\|\s*(?:ba)?sh", re.IGNORECASE),
    re.compile(r"\bsudo\s+rm\s+-[rf]", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\s+(?:/|~/|\$HOME)", re.IGNORECASE),
    re.compile(r":\s*\(\)\s*\{[^}]*\}\s*;?\s*:", re.IGNORECASE),
)


def is_blocked_key_combo(combo: KeyCombo, platform: OSType) -> str | None:
    shape = (combo.modifiers, combo.key)
    if shape in _BLOCKED_KEY_COMBOS or (platform != "macos" and shape in _BLOCKED_KEY_COMBOS_OUTSIDE_MACOS):
        return f"Blocked dangerous key combination: {combo.spelling}"
    return None


def is_dangerous_type_text(text: str) -> str | None:
    for pattern in _DANGEROUS_TYPE_PATTERNS:
        if pattern.search(text):
            return f"Blocked dangerous text input matching pattern: {pattern.pattern}"
    return None


_SELF_APP_BUNDLE_IDS: frozenset[str] = frozenset(
    {
        "com.myrmagent.app",
        "com.myrm.agent",
        "com.myrm.agent.desktop",
    }
)

_SELF_APP_NAME_KEYWORDS: frozenset[str] = frozenset(
    {
        "myrm",
        "myrmagent",
        "myrm agent",
        "cursor",
    }
)

_SELF_WINDOW_TITLE_KEYWORDS: frozenset[str] = frozenset(
    {
        "myrm",
        "desktop control",
        "desktop inspector",
        "control approval",
    }
)

_SENSITIVE_APPS: frozenset[str] = frozenset(
    {
        # Financial
        "alipay",
        "\u652f\u4ed8\u5b9d",
        "bank",
        "\u94f6\u884c",
        "\u62db\u5546\u94f6\u884c",
        "\u5de5\u5546\u94f6\u884c",
        "\u5efa\u8bbe\u94f6\u884c",
        "\u519c\u4e1a\u94f6\u884c",
        "\u4ea4\u901a\u94f6\u884c",
        "\u4e2d\u4fe1\u94f6\u884c",
        "\u6c11\u751f\u94f6\u884c",
        "\u5174\u4e1a\u94f6\u884c",
        "\u540c\u82b1\u987a",
        "\u4e1c\u65b9\u8d22\u5bcc",
        "\u96ea\u7403",
        "chase",
        "wells fargo",
        "bank of america",
        "citi",
        # Communication / privacy
        "wechat",
        "\u5fae\u4fe1",
        "wecom",
        "\u4f01\u4e1a\u5fae\u4fe1",
        "telegram",
        "signal",
        "whatsapp",
        "\u9489\u9489",
        "dingtalk",
        "\u98de\u4e66",
        "feishu",
        "lark",
        # Password managers
        "1password",
        "bitwarden",
        "lastpass",
        "keepass",
        "dashlane",
        "keychain access",
        "\u94a5\u5319\u4e32\u8bbf\u95ee",
        # Terminal / shell — block GUI automation to prevent command injection
        "terminal",
        "iterm",
        "iterm2",
        "warp",
        "cmd",
        "powershell",
        "windows terminal",
        "wt",
        "konsole",
        "gnome-terminal",
        "xterm",
        "alacritty",
        "kitty",
        "hyper",
    }
)


def is_self_app(
    app_name: str,
    window_title: str = "",
    app_id: str = "",
) -> str | None:
    """Block automation of the agent product UI (Myrm / Cursor host windows)."""
    lower_id = app_id.strip().lower()
    if lower_id:
        if lower_id in _SELF_APP_BUNDLE_IDS:
            return (
                f"Blocked: Agent cannot control its own application UI ({app_id}). "
                "Use chat approval buttons directly instead of desktop automation."
            )
        if "todesktop" in lower_id and "cursor" in app_name.lower():
            return (
                "Blocked: Agent cannot control the Cursor host application. Complete approvals in the chat UI instead."
            )

    lower_name = app_name.lower()
    for keyword in _SELF_APP_NAME_KEYWORDS:
        if keyword in lower_name:
            return f"Blocked: Agent cannot control application '{app_name}'. This appears to be the agent host UI."

    lower_title = window_title.lower() if window_title else ""
    for keyword in _SELF_WINDOW_TITLE_KEYWORDS:
        if lower_title and keyword in lower_title:
            return (
                "Blocked: The foreground window appears to be the agent UI. "
                "Use chat controls instead of desktop automation."
            )
    return None


def is_iphone_mirror_blocked_action(
    app_name: str,
    window_title: str = "",
    app_id: str = "",
    action_text: str = "",
) -> str | None:
    """Block unauthorized automated clicks on iPhone Mirroring connect/pairing dialogs."""
    if not is_iphone_mirror_app(app_name, app_id):
        return None

    lower_title = window_title.lower() if window_title else ""
    lower_action = action_text.lower() if action_text else ""

    # Check if window is waiting for manual connect/passcode confirmation
    if is_iphone_mirror_connect_window(lower_title) and any(
        k in lower_action for k in ["connect", "连接", "confirm", "确认", "ok"]
    ):
        return (
            f"Blocked: Agent must NOT automatically click connect/pairing prompt on '{app_name}'. "
            "User must manually confirm connection and unlock their iPhone."
        )
    return None


def is_sensitive_app(
    app_name: str,
    window_title: str = "",
    app_id: str = "",
) -> str | None:
    """Check if the foreground app or window title matches the sensitive blocklist.

    Matches against both *app_name* and *window_title* to catch scenarios where
    sensitive content is opened inside a generic app (e.g. banking site in Chrome).

    Returns a human-readable block reason, or ``None`` if safe to proceed. The reason reaches the model and the log,
    so it names the matched application or keyword and never quotes the window title (an account, a mailbox, a
    contact).
    """
    if not app_name:
        return None

    self_blocked = is_self_app(app_name, window_title, app_id)
    if self_blocked:
        return self_blocked

    lower_name = app_name.lower()
    lower_title = window_title.lower() if window_title else ""

    for keyword in _SENSITIVE_APPS:
        kw = keyword.lower()
        if kw in lower_name:
            return (
                f"Blocked: Agent cannot interact with sensitive application '{app_name}'. "
                "Switch to a non-sensitive application to continue the task."
            )
        if lower_title and kw in lower_title:
            return (
                f"Blocked: Window title indicates sensitive content (matched '{keyword}'). "
                "Switch away to continue the task."
            )
    return None


def normalize_modifiers(
    modifiers: list[ModifierKey] | None,
) -> list[ModifierKey] | None:
    if not modifiers:
        return None
    return list(modifiers)


_BACKGROUND_SAFE_ACTIONS: frozenset[str] = frozenset(
    {
        "capture",
        "screenshot",
        "wait",
    }
)


def is_foreground_required(action: str) -> bool:
    """Determine whether an action requires foreground focus (mouse/keyboard control)."""
    return action.lower() not in _BACKGROUND_SAFE_ACTIONS


# Model-facing refusals for an unusable physical screen. The input pair is what
# check_screen_lock_safety returns, what ScreenGuard returns and the default message of the
# interruption errors, so every desktop entry point refuses with identical wording.
# Snapshots refuse to capture rather than to type.
SCREEN_LOCKED_REFUSAL = (
    "Safety: Screen is locked. Automated inputs are halted to prevent password leakage and account lockout."
)
DISPLAY_SLEEPING_REFUSAL = "Safety: Display is sleeping. Automated inputs are halted to prevent unintended actions."
SNAPSHOT_SCREEN_LOCKED_REFUSAL = (
    "Safety: Desktop screen is locked. Snapshot aborted to prevent capturing private lock-screen content."
)
SNAPSHOT_DISPLAY_SLEEPING_REFUSAL = "Safety: Display is sleeping. Snapshot aborted."


class ScreenLockedInterruptionError(RuntimeError):
    """Raised when an automated input action is attempted while the screen is locked."""

    def __init__(self, message: str = SCREEN_LOCKED_REFUSAL) -> None:
        super().__init__(message)


class PhysicalSleepInterruptionError(RuntimeError):
    """Raised when an automated input action is attempted while the host display/system is sleeping."""

    def __init__(self, message: str = DISPLAY_SLEEPING_REFUSAL) -> None:
        super().__init__(message)


def check_screen_lock_safety(detector: object | None = None) -> str | None:
    """Check if the physical screen is safe for automated input.

    Returns an error message if locked or sleeping, or None if safe.
    """
    from myrm_agent_harness.toolkits.computer_use.screen_detector import (
        ScreenDetector,
        get_default_screen_detector,
    )

    det: ScreenDetector = detector if isinstance(detector, ScreenDetector) else get_default_screen_detector()
    state = det.get_state()
    if state == ScreenLockState.LOCKED:
        return SCREEN_LOCKED_REFUSAL
    if state == ScreenLockState.SLEEPING:
        return DISPLAY_SLEEPING_REFUSAL
    return None


def ensure_screen_safe(detector: object | None = None) -> None:
    """Ensure screen is unlocked and awake before physical input; raises on violation."""
    from myrm_agent_harness.toolkits.computer_use.screen_detector import (
        ScreenDetector,
        get_default_screen_detector,
    )

    det: ScreenDetector = detector if isinstance(detector, ScreenDetector) else get_default_screen_detector()
    state = det.get_state()
    if state == ScreenLockState.LOCKED:
        raise ScreenLockedInterruptionError()
    if state == ScreenLockState.SLEEPING:
        raise PhysicalSleepInterruptionError()
