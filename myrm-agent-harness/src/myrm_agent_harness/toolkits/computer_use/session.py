"""ComputerSession — high-level orchestrator for computer use operations.

Encapsulates backend + screenshot processor + coordinate scaler into a
single cohesive API surface. Agent tools interact exclusively with this class.

[INPUT]
- backends.protocols::ComputerBackend (POS: platform-specific I/O)
- backends.factory::create_native_backend, backend_key_platform (POS: host OS to its native ComputerBackend; the platform whose key names a backend takes)
- screenshot_processor::ScreenshotProcessor (POS: image preprocessing)
- coordinate_scaler::CoordinateScaler (POS: coordinate transformation)
- screen_guard::ScreenGuard (POS: lock / sleep gate with host-provided on-demand unlock)
- session_permissions::ComputerPermissionMixin (POS: foreground and per-application permission gates)
- utils.runtime.user_control::UserControl, get_user_control (POS: process-wide human-control hold consulted before every mutating call)
- types::ComputerUseConfig, ActionResult, PermissionStatus, ForegroundPermissionCallback, ScreenUnlockCallback (POS: shared types)
- safety::ScreenLockedInterruptionError, PhysicalSleepInterruptionError (POS: screen lock and sleep interruptions; imported inside the screen gate)
- keys.model::KeyCombo (POS: the canonical key combination; type only)
- code_execution.platform::OSType (POS: host OS names; type only)

[OUTPUT]
- ComputerSession: high-level session manager
- create_computer_session: factory: a ComputerSession on the platform's native backend

[POS]
Session lifecycle manager. One instance per agent-with-computer-use-enabled.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.computer_use.backends.factory import backend_key_platform, create_native_backend
from myrm_agent_harness.toolkits.computer_use.backends.protocols import ComputerBackend
from myrm_agent_harness.toolkits.computer_use.coordinate_scaler import CoordinateScaler
from myrm_agent_harness.toolkits.computer_use.screen_guard import ScreenGuard
from myrm_agent_harness.toolkits.computer_use.screenshot_processor import ScreenshotProcessor
from myrm_agent_harness.toolkits.computer_use.session_permissions import ComputerPermissionMixin
from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    ComputerUseConfig,
    ForegroundPermissionCallback,
    ModifierKey,
    PermissionStatus,
    ScreenContext,
    ScreenInfo,
    ScreenUnlockCallback,
)
from myrm_agent_harness.utils.runtime.user_control import (
    DEFAULT_WAIT_TIMEOUT_S,
    UserControl,
    UserControlTimeoutError,
    get_user_control,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType
    from myrm_agent_harness.toolkits.computer_use.keys.model import KeyCombo

logger = logging.getLogger(__name__)


class ComputerSession(ComputerPermissionMixin):
    """High-level computer use session.

    Lifecycle: create → take_screenshot → click_at/type_text/key_press/...
    """

    def __init__(
        self,
        backend: ComputerBackend,
        config: ComputerUseConfig | None = None,
        permission_callback: ForegroundPermissionCallback | None = None,
    ) -> None:
        self._backend = backend
        self._config = config or ComputerUseConfig()
        self._processor = ScreenshotProcessor(self._config.image_constraints)
        self._scaler: CoordinateScaler | None = None
        self._last_screenshot_bytes: bytes | None = None
        self._screen_info: ScreenInfo | None = None
        self._permission_callback = permission_callback
        self._screen_guard = ScreenGuard(backend, self.reanchor_visual_state)
        self._session_permission_granted = False
        self._always_permission_granted = False
        self._operation_foreground_waived = False
        # Whether a person drives the desktop is a process-wide fact; the session only consults it.
        # `observed_generation` is the control hand-over the model last looked at the screen after.
        self.user_control: UserControl = get_user_control()
        self.observed_generation: int = self.user_control.generation

    @property
    def key_platform(self) -> OSType:
        """The platform whose key names the backend takes: the input of `keys.interpret_key`."""
        return backend_key_platform(self._backend)

    async def _ensure_not_user_takeover(self, timeout: float = DEFAULT_WAIT_TIMEOUT_S) -> None:
        """Wait while a person drives the desktop: the guard of every session call made outside the tool gate.

        Raises `UserControlTimeoutError` past `timeout`, so the session stays locked rather than act behind the
        person's back, or `OperationCancelledError` once the run is stopped.
        """
        try:
            await self.user_control.wait_released(timeout)
        except UserControlTimeoutError:
            logger.error("User takeover wait timed out (%.1fs); desktop session stays locked", timeout)
            raise

    def set_screen_unlock_callback(self, callback: ScreenUnlockCallback | None) -> None:
        """Let the host unlock the screen on demand when a guarded action finds it locked."""
        self._screen_guard.unlock_callback = callback

    async def _ensure_screen_safe(self) -> None:
        """Ensure host physical display is unlocked and awake before simulating input.

        Raises ScreenLockedInterruptionError or PhysicalSleepInterruptionError if the
        machine display is locked or sleeping.
        """
        if await self._screen_guard.still_locked():
            logger.warning("[SAFETY_GUARD] Physical input blocked: host screen is locked")
            from myrm_agent_harness.toolkits.computer_use.safety import (
                ScreenLockedInterruptionError,
            )

            raise ScreenLockedInterruptionError()

        if self._screen_guard.is_sleeping():
            logger.warning("[SAFETY_GUARD] Physical input blocked: host display is sleeping")
            from myrm_agent_harness.toolkits.computer_use.safety import (
                PhysicalSleepInterruptionError,
            )

            raise PhysicalSleepInterruptionError()

    def reanchor_visual_state(self) -> None:
        """Discard cached screenshots and scaler after unlock to re-align coordinates."""
        self._last_screenshot_bytes = None
        self._scaler = None
        self._screen_info = None
        logger.info("[REANCHOR] Visual state discarded; next action will recapture screen")

    @property
    def screen_info(self) -> ScreenInfo:
        if self._screen_info is None:
            self._screen_info = self._backend.screen_info()
        return self._screen_info

    @property
    def scaler(self) -> CoordinateScaler | None:
        return self._scaler

    @property
    def screen_context(self) -> ScreenContext:
        return self._backend.screen_context()

    async def take_screenshot(self, app_name: str | None = None, window_index: int = 0) -> ActionResult:
        """Capture screen, preprocess, and return as base64 JPEG with screen metadata.

        With ``app_name``, captures that app's window without activating it;
        coordinates map through the window bounds so clicks land correctly.
        """
        info = self.screen_info
        origin_x, origin_y = 0, 0
        geom_w, geom_h = info.width, info.height
        scope_note = "screen"
        if app_name:
            bounds = await self._backend.resolve_window_target(app_name, window_index)
            if bounds is None:
                return ActionResult(
                    success=False,
                    error=(f"no on-screen window for app '{app_name}' (index {window_index})"),
                )
            origin_x, origin_y, geom_w, geom_h = bounds
            scope_note = f"window of {app_name}"
        try:
            raw_bytes = await self._backend.screenshot(app_name=app_name, window_index=window_index)
        except Exception as exc:
            if app_name is None:
                raise
            return ActionResult(success=False, error=str(exc))
        self._last_screenshot_bytes = raw_bytes

        b64, (sent_w, sent_h) = self._processor.process(raw_bytes, info)

        self._scaler = CoordinateScaler(
            screen_width=geom_w,
            screen_height=geom_h,
            sent_width=sent_w,
            sent_height=sent_h,
            dpi_scale=info.dpi_scale,
            origin_x=origin_x,
            origin_y=origin_y,
        )

        return ActionResult(
            success=True,
            screenshot_base64=b64,
            screenshot_size=(sent_w, sent_h),
            output=f"Screenshot captured: {sent_w}x{sent_h} ({scope_note}: {geom_w}x{geom_h}, DPI: {info.dpi_scale}x)",
        )

    async def zoom_region(
        self,
        center_x: int,
        center_y: int,
        size: int = 400,
    ) -> ActionResult:
        """Zoom into a region around (center_x, center_y) in API coordinates.

        Takes a fresh screenshot, crops a region around the target, and returns
        the zoomed-in view for better small-target identification.
        """
        if self._scaler is None:
            await self.take_screenshot()
        assert self._scaler is not None

        screen_x, screen_y = self._scaler.api_to_screen(center_x, center_y)
        info = self.screen_info
        phys_x = int(screen_x * info.dpi_scale)
        phys_y = int(screen_y * info.dpi_scale)
        phys_size = int(size * info.dpi_scale)

        raw_bytes = await self._backend.screenshot()
        self._last_screenshot_bytes = raw_bytes

        left = max(0, phys_x - phys_size // 2)
        top = max(0, phys_y - phys_size // 2)
        right = left + phys_size
        bottom = top + phys_size

        b64, (sent_w, sent_h) = self._processor.crop_and_process(
            raw_bytes,
            (left, top, right, bottom),
            info,
        )

        return ActionResult(
            success=True,
            screenshot_base64=b64,
            screenshot_size=(sent_w, sent_h),
            output=f"Zoomed region around ({center_x},{center_y}): {sent_w}x{sent_h}",
        )

    async def click_at(
        self,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        """Click at API coordinates, auto-scaling to screen coordinates."""
        await self._ensure_not_user_takeover()
        await self._ensure_screen_safe()
        if self._scaler is None:
            await self.take_screenshot()
        assert self._scaler is not None

        if not self._scaler.validate_api_coords(x, y):
            return ActionResult(
                success=False,
                error=f"Coordinates ({x}, {y}) out of bounds (image: {self._scaler.sent_width}x{self._scaler.sent_height})",
            )

        screen_x, screen_y = self._scaler.api_to_screen(x, y)
        result = await self._backend.click(screen_x, screen_y, button, clicks, modifiers=modifiers)

        if result.success:
            await asyncio.sleep(self._config.screenshot_delay)
            screenshot = await self.take_screenshot()
            result.screenshot_base64 = screenshot.screenshot_base64
            result.screenshot_size = screenshot.screenshot_size

        return result

    async def type_text(self, text: str) -> ActionResult:
        """Type text at current cursor position."""
        await self._ensure_not_user_takeover()
        await self._ensure_screen_safe()
        result = await self._backend.type_text(
            text,
            delay_ms=self._config.typing_delay_ms,
            chunk_size=self._config.typing_chunk_size,
        )
        if result.success:
            screenshot = await self.take_screenshot()
            result.screenshot_base64 = screenshot.screenshot_base64
            result.screenshot_size = screenshot.screenshot_size
        return result

    async def key_press(self, combo: KeyCombo) -> ActionResult:
        """Press a canonical key combination; the backend spells it in its platform's own key names."""
        await self._ensure_not_user_takeover()
        await self._ensure_screen_safe()
        result = await self._backend.key(combo)
        if result.success:
            await asyncio.sleep(self._config.screenshot_delay)
            screenshot = await self.take_screenshot()
            result.screenshot_base64 = screenshot.screenshot_base64
            result.screenshot_size = screenshot.screenshot_size
        return result

    async def mouse_move_to(self, x: int, y: int) -> ActionResult:
        """Move mouse to API coordinates."""
        await self._ensure_not_user_takeover()
        await self._ensure_screen_safe()
        if self._scaler is None:
            await self.take_screenshot()
        assert self._scaler is not None

        screen_x, screen_y = self._scaler.api_to_screen(x, y)
        return await self._backend.mouse_move(screen_x, screen_y)

    async def scroll_at(
        self,
        x: int,
        y: int,
        direction: str,
        amount: int = 3,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        """Scroll at API coordinates."""
        await self._ensure_not_user_takeover()
        await self._ensure_screen_safe()
        if self._scaler is None:
            await self.take_screenshot()
        assert self._scaler is not None

        screen_x, screen_y = self._scaler.api_to_screen(x, y)
        result = await self._backend.scroll(screen_x, screen_y, direction, amount, modifiers=modifiers)

        if result.success:
            await asyncio.sleep(self._config.screenshot_delay)
            screenshot = await self.take_screenshot()
            result.screenshot_base64 = screenshot.screenshot_base64
            result.screenshot_size = screenshot.screenshot_size

        return result

    async def drag(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        """Drag from start to end in API coordinates."""
        await self._ensure_not_user_takeover()
        await self._ensure_screen_safe()
        if self._scaler is None:
            await self.take_screenshot()
        assert self._scaler is not None

        sx, sy = self._scaler.api_to_screen(start_x, start_y)
        ex, ey = self._scaler.api_to_screen(end_x, end_y)
        result = await self._backend.drag(sx, sy, ex, ey, modifiers=modifiers)

        if result.success:
            await asyncio.sleep(self._config.screenshot_delay)
            screenshot = await self.take_screenshot()
            result.screenshot_base64 = screenshot.screenshot_base64
            result.screenshot_size = screenshot.screenshot_size

        return result

    async def wait_seconds(self, seconds: float) -> ActionResult:
        """Wait and then take a screenshot."""
        result = await self._backend.wait(seconds)
        screenshot = await self.take_screenshot()
        result.screenshot_base64 = screenshot.screenshot_base64
        result.screenshot_size = screenshot.screenshot_size
        return result

    async def check_permissions(self, *, probe_capture: bool = False) -> PermissionStatus:
        """Probe OS-level permissions required for desktop automation."""
        return await self._backend.check_permissions(probe_capture=probe_capture)


def create_computer_session(
    config: ComputerUseConfig | None = None,
) -> ComputerSession:
    """Factory: a plain ComputerSession on the platform's native backend, as the permission probes use it.

    The semantic desktop tools get their session from ``create_desktop_session`` instead.
    """
    return ComputerSession(backend=create_native_backend(), config=config)
