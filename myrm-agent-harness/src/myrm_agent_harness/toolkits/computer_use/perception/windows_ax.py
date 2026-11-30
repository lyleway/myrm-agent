"""Windows UI Automation snapshot and invoke.

[INPUT]
- dref.types::SnapshotScope, SnapshotMeta, ElementRef, BBox (POS: @dref accessibility element model)
- dref.errors::AXPermissionRequiredError, AXTreeEmptyError (POS: accessibility error hierarchy)
- ax_result::{AxFailure, AxInvokeResult} (POS: typed outcome of a native action)
- windows_process::process_name_by_pid (POS: Win32 executable name of a process id)
- windows_ax_actions::apply_uia_toggle, apply_uia_expand_collapse, apply_uia_invoke, send_uia_text (POS: UIA element actions: pattern calls with Click fallback, literal text entry)

[OUTPUT]
- WindowsAxSnapshot: Windows accessibility snapshot container with metadata and refs
- capture_ax_snapshot: Windows UI Automation tree capture with targeted window resolution and auto-restore
- invoke_ax_element: Element action execution via UIA pattern invocation or SendKeys
- inspect_foreground: the frontmost window's application name, title and app id, blank where they cannot be read

[POS]
Windows platform accessibility perception and element invocation via UI Automation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import cast

from myrm_agent_harness.toolkits.computer_use.dref.errors import (
    AXPermissionRequiredError,
    AXTreeEmptyError,
)
from myrm_agent_harness.toolkits.computer_use.dref.types import (
    BBox,
    ElementRef,
    SnapshotMeta,
    SnapshotScope,
)
from myrm_agent_harness.toolkits.computer_use.perception.ax_result import AxFailure, AxInvokeResult
from myrm_agent_harness.toolkits.computer_use.perception.windows_ax_actions import (
    apply_uia_expand_collapse,
    apply_uia_invoke,
    apply_uia_toggle,
    send_uia_text,
)
from myrm_agent_harness.toolkits.computer_use.perception.windows_process import process_name_by_pid

logger = logging.getLogger(__name__)

_MAX_ELEMENTS = 500
_INTERACTIVE_TYPES = {
    "ButtonControl",
    "CheckBoxControl",
    "ComboBoxControl",
    "EditControl",
    "HyperlinkControl",
    "ListItemControl",
    "MenuItemControl",
    "RadioButtonControl",
    "TabItemControl",
    "TextControl",
}


@dataclass(frozen=True)
class WindowsAxSnapshot:
    meta: SnapshotMeta
    refs: dict[str, ElementRef]


def _collect_controls(
    control: object,
    refs: dict[str, ElementRef],
    counter: list[int],
    query: str | None = None,
    role: str | None = None,
) -> None:
    if counter[0] >= _MAX_ELEMENTS:
        return
    try:
        children = control.GetChildren()  # type: ignore[attr-defined]
    except Exception:
        return

    query_lower = (query or "").lower().strip()
    role_lower = (role or "").lower().strip()

    for child in children:
        if counter[0] >= _MAX_ELEMENTS:
            return
        control_type = getattr(child, "ControlTypeName", "")
        if control_type in _INTERACTIVE_TYPES:
            name = getattr(child, "Name", "") or ""
            # UIA marks a password edit with IsPassword. Resolve it before the ValuePattern read
            # so the secret never leaves the accessibility tree — masking afterwards would be a
            # weaker guarantee, and ``name or value`` below would still leak it via the name.
            secure = False
            if control_type == "EditControl":
                try:
                    secure = bool(getattr(child, "IsPassword", False))
                except Exception:
                    secure = False
            value = ""
            if not secure:
                try:
                    pattern = child.GetValuePattern()
                    value = pattern.Value if pattern else ""
                except Exception:
                    pass

            match_query = True
            if query_lower:
                match_query = query_lower in name.lower() or query_lower in value.lower()

            match_role = True
            if role_lower:
                match_role = role_lower in control_type.lower()

            if match_query and match_role:
                try:
                    rect = child.BoundingRectangle
                except Exception:
                    rect = None
                if rect and rect.width() > 0 and rect.height() > 0:
                    ref_id = f"d{counter[0]}"
                    refs[ref_id] = ElementRef(
                        ref_id=ref_id,
                        role="PasswordBox" if secure else control_type,
                        name=name or value,
                        bbox=BBox(rect.left, rect.top, rect.width(), rect.height()),
                        backend_key=str(counter[0]),
                        actions=(("click", "fill") if control_type == "EditControl" else ("click",)),
                        value=value,
                    )
                    counter[0] += 1
        _collect_controls(child, refs, counter, query=query, role=role)


def _process_id(window: object) -> int:
    try:
        return int(getattr(window, "ProcessId", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _resolve_windows_app_id(control: object) -> str:
    """Return the platform-stable ``win:<exe>`` identity of *control*'s process, or ``""`` when unresolved."""
    process_name = process_name_by_pid(_process_id(control)).lower()
    return f"win:{process_name}" if process_name else ""


def _locate_window(app_name: str) -> object | None:
    """Locate the top-level window of a target app.

    Match priority: exact window title → exact process name → title substring.
    Exact title first keeps follow-up invokes (which pass the captured window
    title) on the same window even when a similar title exists in another app.
    Shared by capture and invoke so backend_key indices stay consistent.
    """
    try:
        import uiautomation as auto
    except ImportError:
        return None

    target_lower = app_name.strip().lower()
    if not target_lower:
        return None

    root = auto.GetRootControl()
    if root is None:
        return None

    try:
        windows = root.GetChildren()
    except Exception:
        return None

    def _title(window: object) -> str:
        return (getattr(window, "Name", "") or "").strip()

    def _process_name(window: object) -> str:
        return process_name_by_pid(_process_id(window)).lower().removesuffix(".exe")

    for window in windows:
        try:
            if _title(window).lower() == target_lower:
                return cast(object, window)
        except Exception:
            continue
    for window in windows:
        if _process_name(window) == target_lower:
            return cast(object, window)
    for window in windows:
        try:
            title = _title(window)
            if title and target_lower in title.lower():
                return cast(object, window)
        except Exception:
            continue
    return None


def _ensure_window_active_for_target(control: object) -> None:
    """Ensure target window is restored from minimized/suspended state for AX operations.

    Restores minimized windows to normal/maximized visual state and allows brief rendering
    settle time so UWP/XAML and Win32 UI elements are fully instantiated before tree traversal.
    """
    try:
        import time

        import uiautomation as auto

        is_minimized = False
        try:
            pattern = control.GetWindowPattern()  # type: ignore[attr-defined]
            if pattern and getattr(pattern, "WindowVisualState", None) == auto.WindowVisualState.Minimized:
                is_minimized = True
                pattern.SetWindowVisualState(auto.WindowVisualState.Normal)
        except Exception:
            pass

        if not is_minimized:
            try:
                rect = getattr(control, "BoundingRectangle", None)
                if rect and (rect.width() <= 0 or rect.height() <= 0 or rect.left < -10000 or rect.top < -10000):
                    is_minimized = True
                    try:
                        pattern = control.GetWindowPattern()  # type: ignore[attr-defined]
                        if pattern:
                            pattern.SetWindowVisualState(auto.WindowVisualState.Normal)
                    except Exception:
                        pass
            except Exception:
                pass

        if is_minimized:
            time.sleep(0.05)
    except Exception:
        pass


def capture_ax_snapshot(
    scope: SnapshotScope,
    app_name: str | None = None,
    query: str | None = None,
    role: str | None = None,
) -> WindowsAxSnapshot:
    try:
        import uiautomation as auto
    except ImportError as exc:
        raise AXTreeEmptyError("uiautomation not installed") from exc

    if scope == "target":
        if not app_name:
            raise AXTreeEmptyError("target scope requires app_name")
        control = _locate_window(app_name)
        if control is None:
            raise AXTreeEmptyError(f"target window not found for app '{app_name}'")
        _ensure_window_active_for_target(control)
    else:
        control = auto.GetForegroundControl()
        if control is None:
            raise AXTreeEmptyError("no foreground window")

    window_name = getattr(control, "Name", "") or ""
    app_id = _resolve_windows_app_id(control)
    refs: dict[str, ElementRef] = {}
    _collect_controls(control, refs, [0], query=query, role=role)
    if not refs:
        raise AXTreeEmptyError(window_name or "foreground window")

    meta = SnapshotMeta(
        ref_count=len(refs),
        app_name=window_name,
        window_title=window_name,
        scope=scope,
        app_id=app_id,
        truncated=len(refs) >= _MAX_ELEMENTS,
    )
    return WindowsAxSnapshot(meta=meta, refs=refs)


def invoke_ax_element(
    backend_key: str,
    action: str,
    text: str = "",
    app_name: str | None = None,
) -> AxInvokeResult:
    try:
        import uiautomation as auto
    except ImportError:
        return AxInvokeResult.failed(AxFailure.UNSUPPORTED, "uiautomation not installed on Windows")

    index = int(backend_key)
    if app_name:
        control = _locate_window(app_name)
        if control is None:
            return AxInvokeResult.failed(AxFailure.STALE, f"target window not found for app '{app_name}'")
        _ensure_window_active_for_target(control)
    else:
        control = auto.GetForegroundControl()
        if control is None:
            return AxInvokeResult.failed(AxFailure.STALE, "No foreground window")

    flat: list[object] = []

    def _flatten(node: object) -> None:
        flat.append(node)
        try:
            for child in node.GetChildren():  # type: ignore[attr-defined]
                _flatten(child)
        except Exception:
            return

    _flatten(control)
    interactive: list[object] = []
    for node in flat:
        if getattr(node, "ControlTypeName", "") not in _INTERACTIVE_TYPES:
            continue
        try:
            rect = node.BoundingRectangle  # type: ignore[attr-defined]
        except Exception:
            continue
        if rect is None or rect.width() <= 0 or rect.height() <= 0:
            continue
        interactive.append(node)
    if index >= len(interactive):
        return AxInvokeResult.failed(AxFailure.STALE, f"Stale element index {index}")

    target = interactive[index]
    normalized = action.lower()
    try:
        if normalized in {"fill", "type", "set_value"}:
            send_uia_text(target, text)
        elif normalized in {"toggle", "check", "uncheck"}:
            apply_uia_toggle(target, normalized, auto)
        elif normalized in {"expand", "collapse"}:
            apply_uia_expand_collapse(target, normalized)
        elif normalized == "invoke":
            apply_uia_invoke(target)
        elif normalized in {
            "click",
            "press",
            "hover",
            "focus",
            "dblclick",
            "double_click",
        }:
            target.Click()  # type: ignore[attr-defined]
        else:
            return AxInvokeResult.failed(AxFailure.UNSUPPORTED, f"Unsupported action: {action}")
    except Exception as exc:
        # A pattern call or key stream that raised may already have reached the control.
        return AxInvokeResult.failed(AxFailure.UNKNOWN, str(exc))
    return AxInvokeResult.delivered(f"UIA {normalized} succeeded")


def inspect_foreground() -> dict[str, str]:
    """The frontmost window as ``app_name``, ``window_title`` and ``app_id``; blank where it cannot be read."""
    try:
        meta = capture_ax_snapshot("foreground").meta
    except (AXTreeEmptyError, AXPermissionRequiredError):
        return {"app_name": "", "window_title": "", "app_id": ""}
    return {"app_name": meta.app_name, "window_title": meta.window_title, "app_id": meta.app_id}
