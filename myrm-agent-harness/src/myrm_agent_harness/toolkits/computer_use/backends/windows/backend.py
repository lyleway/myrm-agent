"""Windows backend — mss + pyautogui + ctypes/user32.

[INPUT]
- types::ScreenInfo, ScreenContext, ActionResult (POS: shared type definitions)
- keys.model::KeyCombo (POS: the canonical key combination `key` presses)
- keys.vocabulary::MODIFIER_EXITS, exit_names (POS: the pyautogui key names of a combination and of the modifiers held for a pointer action)
- windows.text_io::type_unicode_text (POS: Windows Unicode typing bridge)
[OUTPUT]
- WindowsBackend: ComputerBackend implementation for Windows
[POS]
Windows-specific screen I/O. Loaded when detect_platform().os_type == \"windows\".
"""

from __future__ import annotations

import asyncio
import ctypes
from typing import cast

from myrm_agent_harness.toolkits.computer_use.backends.windows.background import (
    _capture_screen_excluding_titles,
    _lowest_overlay_hwnd,
)
from myrm_agent_harness.toolkits.computer_use.backends.windows.text_io import type_unicode_text
from myrm_agent_harness.toolkits.computer_use.capture_title_contracts import (
    SNAPSHOT_ONLY_EXCLUDED_CAPTURE_TITLES,
)
from myrm_agent_harness.toolkits.computer_use.keys.model import KeyCombo
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import MODIFIER_EXITS, exit_names
from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    ModifierKey,
    PermissionStatus,
    ScreenContext,
    ScreenInfo,
    ScreenLockState,
)

_POINTER_OCCLUDED_ERROR = (
    "Safety: A screen overlay is covering the desktop, so coordinate-based pointer input "
    "would land on the overlay instead of the target app.\n"
    "[REMEDY_HINT: Use desktop_interact_tool with an @dref element, or keyboard actions, instead.]"
)


class WindowsBackend:
    def __init__(self) -> None:
        self._screen_info: ScreenInfo | None = None
        self._excluded_capture_titles: frozenset[str] = frozenset()

    def set_excluded_capture_window_titles(self, titles: list[str]) -> None:
        """Inject top-level window titles for privacy curtain pointer guard + capture routing."""
        self._excluded_capture_titles = frozenset(titles)

    def _fullscreen_screenshot_exclusion_titles(self) -> frozenset[str]:
        return self._excluded_capture_titles | SNAPSHOT_ONLY_EXCLUDED_CAPTURE_TITLES

    def _pointer_occluded(self) -> ActionResult | None:
        if not self._excluded_capture_titles:
            return None
        if _lowest_overlay_hwnd(self._excluded_capture_titles) is None:
            return None
        return ActionResult(success=False, error=_POINTER_OCCLUDED_ERROR)

    async def resolve_window_target(self, app_name: str, window_index: int = 0) -> tuple[int, int, int, int] | None:
        """Window targeting is unsupported here: no window can be resolved."""
        return None

    async def screenshot(self, app_name: str | None = None, window_index: int = 0) -> bytes:
        """Capture primary monitor as PNG bytes using mss."""
        if app_name:
            raise RuntimeError("window-targeted capture is not supported on Windows; use scope='foreground'")

        capture_titles = self._fullscreen_screenshot_exclusion_titles()
        if capture_titles:

            def _maybe_excluded() -> bytes | None:
                return _capture_screen_excluding_titles(capture_titles)

            excluded = await asyncio.to_thread(_maybe_excluded)
            if excluded is not None:
                return excluded

        import mss
        import mss.tools

        def _capture() -> bytes:
            with mss.mss() as sct:
                monitor = sct.monitors[1]
                img = sct.grab(monitor)
                # Without an output path mss returns the PNG bytes; its types are absent off Windows, where this
                # module is still type-checked.
                return cast(bytes, mss.tools.to_png(img.rgb, img.size))

        return await asyncio.to_thread(_capture)

    async def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        if (occluded := self._pointer_occluded()) is not None:
            return occluded

        pyautogui_keys: list[str] = []
        try:
            import pyautogui

            pyautogui_keys = [MODIFIER_EXITS["windows"][m] for m in modifiers] if modifiers else []
            for key in pyautogui_keys:
                await asyncio.to_thread(pyautogui.keyDown, key)
            await asyncio.to_thread(
                pyautogui.click,
                x=x,
                y=y,
                button=button,
                clicks=clicks,
            )
            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))
        finally:
            for key in reversed(pyautogui_keys):
                await asyncio.to_thread(pyautogui.keyUp, key)

    async def type_text(self, text: str, delay_ms: int = 12, chunk_size: int = 50) -> ActionResult:
        """Type text — ASCII via pyautogui.write(), non-ASCII via SendInput Unicode key events."""
        try:
            if text.isascii():
                import pyautogui

                interval = delay_ms / 1000.0
                for i in range(0, len(text), chunk_size):
                    chunk = text[i : i + chunk_size]
                    await asyncio.to_thread(pyautogui.write, chunk, interval=interval)
            else:
                await asyncio.to_thread(type_unicode_text, text, delay_ms, chunk_size)
            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def key(self, combo: KeyCombo) -> ActionResult:
        try:
            import pyautogui

            names = exit_names(combo, "windows")
            if len(names) > 1:
                await asyncio.to_thread(pyautogui.hotkey, *names)
            else:
                await asyncio.to_thread(pyautogui.press, names[0])
            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def mouse_move(self, x: int, y: int) -> ActionResult:
        if (occluded := self._pointer_occluded()) is not None:
            return occluded

        try:
            import pyautogui

            await asyncio.to_thread(pyautogui.moveTo, x, y)
            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))

    async def scroll(
        self,
        x: int,
        y: int,
        direction: str,
        amount: int = 3,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        if (occluded := self._pointer_occluded()) is not None:
            return occluded

        pyautogui_keys: list[str] = []
        try:
            import pyautogui

            pyautogui_keys = [MODIFIER_EXITS["windows"][m] for m in modifiers] if modifiers else []
            await asyncio.to_thread(pyautogui.moveTo, x, y)
            for key in pyautogui_keys:
                await asyncio.to_thread(pyautogui.keyDown, key)

            scroll_amount = amount if direction in ("up", "left") else -amount
            if direction in ("up", "down"):
                await asyncio.to_thread(pyautogui.scroll, scroll_amount)
            else:
                await asyncio.to_thread(pyautogui.hscroll, scroll_amount)

            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))
        finally:
            for key in reversed(pyautogui_keys):
                await asyncio.to_thread(pyautogui.keyUp, key)

    async def drag(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        modifiers: list[ModifierKey] | None = None,
    ) -> ActionResult:
        if (occluded := self._pointer_occluded()) is not None:
            return occluded

        pyautogui_keys: list[str] = []
        try:
            import pyautogui

            pyautogui_keys = [MODIFIER_EXITS["windows"][m] for m in modifiers] if modifiers else []
            for key in pyautogui_keys:
                await asyncio.to_thread(pyautogui.keyDown, key)

            await asyncio.to_thread(pyautogui.moveTo, start_x, start_y)
            await asyncio.to_thread(
                pyautogui.drag,
                end_x - start_x,
                end_y - start_y,
                duration=0.5,
            )

            return ActionResult(success=True)
        except Exception as e:
            return ActionResult(success=False, error=str(e))
        finally:
            for key in reversed(pyautogui_keys):
                await asyncio.to_thread(pyautogui.keyUp, key)

    async def wait(self, seconds: float) -> ActionResult:
        await asyncio.sleep(seconds)
        return ActionResult(success=True)

    def screen_info(self) -> ScreenInfo:
        if self._screen_info is not None:
            return self._screen_info

        width, height, dpi_scale = _detect_screen_info()
        self._screen_info = ScreenInfo(width=width, height=height, dpi_scale=dpi_scale)
        return self._screen_info

    def screen_context(self) -> ScreenContext:
        import pyautogui

        pos = pyautogui.position()
        return ScreenContext(
            active_window=_get_active_window_title(),
            mouse_x=pos.x,
            mouse_y=pos.y,
        )

    async def is_browser_active(self) -> bool:
        """Check if the currently active (frontmost) window is a web browser."""
        return await asyncio.to_thread(_is_browser_active_win)

    def is_screen_locked(self) -> bool:
        from myrm_agent_harness.toolkits.computer_use.screen_detector import get_default_screen_detector

        return get_default_screen_detector().is_locked_or_unknown()

    def is_display_asleep(self) -> bool:
        from myrm_agent_harness.toolkits.computer_use.screen_detector import get_default_screen_detector

        return get_default_screen_detector().get_state() == ScreenLockState.SLEEPING

    async def check_permissions(self, *, probe_capture: bool = False) -> PermissionStatus:
        """Probe Windows desktop automation readiness (runtime + optional capture)."""
        has_pyautogui = _check_import("pyautogui")
        has_mss = _check_import("mss")

        # Honest OS/docs deep links — never emit pip install for packaged Desktop.
        windows_guide = "https://support.microsoft.com/windows/accessibility"
        deeplinks: dict[str, str] = {}
        if not has_pyautogui:
            deeplinks["accessibility"] = windows_guide
        if not has_mss:
            deeplinks["screen_recording"] = windows_guide

        capturable: bool | None = None
        if probe_capture:
            capturable = False
            if has_mss:
                capturable = await asyncio.to_thread(_probe_mss_capturable)

        return PermissionStatus(
            accessibility=has_pyautogui,
            screen_recording=has_mss,
            screen_recording_capturable=capturable,
            platform="windows",
            settings_deeplinks=deeplinks,
        )


def _check_import(module_name: str) -> bool:
    """Return True if *module_name* can be imported without error."""
    from importlib.util import find_spec

    return find_spec(module_name) is not None


def _probe_mss_capturable() -> bool:
    """Functional capture probe via mss primary monitor PNG."""
    from myrm_agent_harness.toolkits.computer_use.capture_probe import (
        png_bytes_look_capturable,
    )

    try:
        import mss
        import mss.tools

        with mss.mss() as sct:
            if len(sct.monitors) < 2:
                return False
            img = sct.grab(sct.monitors[1])
            png = mss.tools.to_png(img.rgb, img.size)
        return png_bytes_look_capturable(png)
    except Exception:
        return False


def _detect_screen_info() -> tuple[int, int, float]:
    """Detect screen resolution and DPI scale via ctypes + user32/shcore."""
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        # DPI awareness must be set to get accurate resolution
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except Exception:
            user32.SetProcessDPIAware()

        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)

        # Detect DPI scale via GetDpiForSystem (Win10 1607+)
        dpi_scale = 1.0
        try:
            dpi = user32.GetDpiForSystem()
            dpi_scale = dpi / 96.0
        except Exception:
            # Fallback: query DC DPI
            hdc = user32.GetDC(None)
            if hdc:
                gdi32 = ctypes.windll.gdi32  # type: ignore[attr-defined]
                dpi_x = gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
                dpi_scale = dpi_x / 96.0
                user32.ReleaseDC(None, hdc)

        return width, height, dpi_scale
    except Exception:
        # Absolute fallback
        import pyautogui

        size = pyautogui.size()
        return size.width, size.height, 1.0


def _get_active_window_title() -> str:
    """Get foreground window title via user32."""
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _is_browser_active_win() -> bool:
    """Check if the active application is a known web browser."""
    from myrm_agent_harness.toolkits.computer_use.types import KNOWN_BROWSER_NAMES

    app_name = _get_active_window_title().lower()
    return any(browser in app_name for browser in KNOWN_BROWSER_NAMES)
