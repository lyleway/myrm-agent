"""ComputerBackend protocol — platform-agnostic contract for screen I/O.

[INPUT]
- types::ScreenInfo, ActionResult, PermissionStatus (POS: shared type definitions)
- keys.model::KeyCombo (POS: the canonical key combination a backend presses; type only)

[OUTPUT]
- ComputerBackend: Protocol that platform backends must implement

[POS]
Dependency-inversion boundary between ComputerSession and platform-specific code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    ModifierKey,
    PermissionStatus,
    ScreenContext,
    ScreenInfo,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.computer_use.keys.model import KeyCombo


class ComputerBackend(Protocol):
    """Platform-agnostic contract for screen capture and input simulation."""

    async def screenshot(self, app_name: str | None = None, window_index: int = 0) -> bytes:
        """Capture PNG bytes: target app window when ``app_name`` is set.

        Backends without window targeting must raise loudly on targeted
        requests instead of returning fullscreen pixels.
        """
        ...

    async def resolve_window_target(self, app_name: str, window_index: int = 0) -> tuple[int, int, int, int] | None:
        """Resolve an on-screen window to (x, y, w, h) screen bounds.

        Default None (unsupported); macOS overrides via CGWindowList.
        """
        return None

    async def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        """Click at screen coordinates (x, y) with optional modifier keys held."""
        ...

    async def type_text(self, text: str, delay_ms: int = 12, chunk_size: int = 50) -> ActionResult:
        """Type text with optional keystroke delay."""
        ...

    async def key(self, combo: KeyCombo) -> ActionResult:
        """Press one key combination: its modifiers held together with its main key, then released.

        The desktop entry has already interpreted the model's key text; the backend spells the combination in its
        platform's own key names (``keys.exit_names``).
        """
        ...

    async def mouse_move(self, x: int, y: int) -> ActionResult:
        """Move mouse to screen coordinates."""
        ...

    async def scroll(
        self,
        x: int,
        y: int,
        direction: str,
        amount: int = 3,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        """Scroll at position in the given direction with optional modifier keys held."""
        ...

    async def drag(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        """Click-drag from start to end coordinates with optional modifier keys held."""
        ...

    async def wait(self, seconds: float) -> ActionResult:
        """Wait for the specified duration."""
        ...

    def screen_info(self) -> ScreenInfo:
        """Return current screen dimensions and DPI scale."""
        ...

    def screen_context(self) -> ScreenContext:
        """Return current screen context (active window, mouse position)."""
        ...

    async def is_browser_active(self) -> bool:
        """Check if the currently active (frontmost) window is a web browser.

        Returns:
            True if the frontmost window belongs to a known browser.
        """
        ...

    def is_screen_locked(self) -> bool:
        """Return True if the screen is locked or the probe is unreadable.

        A sleeping display is not a locked screen — ``is_display_asleep`` reports it and
        the guard answers it with the sleep refusal instead of a lock-screen unlock.
        """
        ...

    def is_display_asleep(self) -> bool:
        """Return True if the physical display is currently in low-power/sleep state."""
        ...

    async def check_permissions(self, *, probe_capture: bool = False) -> PermissionStatus:
        """Probe OS-level permissions required for desktop automation.

        Args:
            probe_capture: When True, run a functional screen-capture sample.
                Default False keeps Doctor/permission polls lightweight.

        Returns:
            PermissionStatus with grant booleans, optional capturable result,
            and deep-link URLs to the OS settings page.
        """
        ...
