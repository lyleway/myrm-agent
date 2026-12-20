"""desktop_vision: the screenshot and coordinate fallback of the desktop session.

[INPUT]
- host::DesktopSessionHost (POS: typed session state, approval revalidation, guard screenshots)
- perception.ax_dispatch::inspect_backend, read_foreground_identity, foreground_identity_expected, run_ax_call (POS: foreground app probe for the guards, light identity read for the frame check and for a capture whose probe named no app, whether the platform always names the app, a blocking call awaited off the event loop on macOS)
- iphone_mirror::is_iphone_mirror_app, probe_iphone_mirror_state (POS: connect-prompt gate, awaited off the event loop on macOS)
- keys::admit_key, KeyCombo, KeyRefusal (POS: key text interpreted and checked against the block list once at entry, to the canonical combination the backend spells in its own key names)
- core.security.audit::record_decision (POS: the audit trail a refused key is written to)
- core.context_vars::current_tool_call_id_var (POS: the tool call a refusal is attributed to)
- semantic_gate, safety (POS: coordinate landing gate, hard blocks)
- action_log::log_capture_refused (POS: the log line of a refused or withheld screenshot)

[OUTPUT]
- DesktopVisionMixin: desktop_vision_capture (screenshot; refused, and logged, while the screen is locked or asleep, a sensitive app is in front, or the app in front cannot be named on a platform that always can name it), desktop_vision_action (coordinate click, type, key, scroll, drag, move, wait; a refused key is audited; its capture and screenshot actions pass the same app gate), _build_multimodal_response (text plus image result; the text alone, logged, when the context label or the foreground window identity names a sensitive app in front of the frame)

[POS]
Coordinate-based entry for canvas areas and windows without an AX tree; screen, sensitive-app and (for input) argument,
mirror, approval and semantic gates all run before any pixel is read or touched, and the frame that comes back is
checked against the application in front of it before the model sees it: by the label of the screen context and,
where the platform has a cheap read, by the identity of the foreground window. The refusal names neither.
A screenshot from either entry also needs the application in front to be named: where the platform always can name
it (macOS), a name no read can give is a missing permission, and the capture is refused, as the input actions are in
that state, instead of letting the one application that cannot be ruled out pass.
"""

from __future__ import annotations

import logging

from myrm_agent_harness.core.context_vars import current_tool_call_id_var
from myrm_agent_harness.core.security.audit import record_decision
from myrm_agent_harness.toolkits.computer_use import safety
from myrm_agent_harness.toolkits.computer_use.iphone_mirror import (
    is_iphone_mirror_app,
    probe_iphone_mirror_state,
)
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo, KeyRefusal, admit_key
from myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch import (
    foreground_identity_expected,
    inspect_backend,
    read_foreground_identity,
    run_ax_call,
)
from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    DesktopVisionAction,
    IPhoneMirrorState,
    ModifierKey,
    ScrollDirection,
)

from .action_log import log_capture_refused
from .host import DesktopSessionHost

logger = logging.getLogger(__name__)

# The label of the screen context can be the window title and the identity of the foreground window always carries
# it, so a withheld frame is explained without naming either: the reply reaches the model, the log reaches the files.
_FRAME_WITHHELD_REASON = (
    "Blocked: A sensitive application or window is in front. "
    "Switch to a non-sensitive application to continue the task."
)

# Worded like the permission error of the snapshot (`AXPermissionRequiredError`): the model asks for the grant and
# repeats the call, and the reply names no application because none could be read.
_UNIDENTIFIED_REFUSAL = (
    "Safety: Cannot view the screen. The application in front could not be identified, so a sensitive application "
    "cannot be ruled out. Ask the user to grant Accessibility access in System Settings and reply when done. "
    "After they reply, continue their original request by calling this tool again with the same arguments."
)

_TOOL_NAME = "desktop_vision_tool"


def _audit_key_refusal(refusal: KeyRefusal) -> str:
    """The reply to refused key text, with the refusal on the audit trail of the call that made it."""
    record_decision(_TOOL_NAME, refusal.decision, refusal.reason, tool_call_id=current_tool_call_id_var.get() or None)
    return refusal.reply


class DesktopVisionMixin(DesktopSessionHost):
    """Screenshot capture and coordinate actions of the desktop session."""

    async def desktop_vision_capture(self) -> str | list[object]:
        """Screenshot for the model, behind the same screen and sensitive-app checks as the AX snapshot."""
        if (refusal := await self._screen_guard.refusal(snapshot=True)) is not None:
            log_capture_refused("screen")
            return refusal
        return await self._capture_if_identified(await run_ax_call(self._backend, self._foreground_identity))

    async def _capture_if_identified(self, foreground: tuple[str, str, str]) -> str | list[object]:
        """Screenshot as the tool result, once the application in front is named and is not a sensitive one.

        *foreground* is the identity the caller's probe read. When it names no application the light read gets one
        try: the probe walks the accessibility tree and the light read does not. A name no read can give is, on a
        platform that always can name it, a missing permission: the capture is then refused, as the input actions are
        in that state, instead of letting the one application that cannot be ruled out through.
        """
        fg_app, fg_title, fg_app_id = foreground
        if not fg_app:
            fg_app, fg_title, fg_app_id = await self._light_identity("the vision capture")
        if blocked := safety.is_sensitive_app(fg_app, fg_title, fg_app_id):
            logger.warning("[SECURITY] Sensitive app guard (vision capture): %s", blocked)
            log_capture_refused("sensitive_app")
            return f"Safety: Cannot view the screen. {blocked}"
        if not fg_app and foreground_identity_expected(self._backend):
            logger.warning("[SECURITY] Vision capture refused: the application in front could not be identified")
            log_capture_refused("unidentified_app")
            return _UNIDENTIFIED_REFUSAL
        return await self._capture_response()

    async def _capture_response(self) -> str | list[object]:
        """Screenshot as the tool result; callers have already run the guards."""
        result = await self.take_screenshot()
        if not result.success:
            return f"Capture failed: {result.error}"
        return self._build_multimodal_response(result, "Desktop vision capture.")

    def _foreground_identity(self) -> tuple[str, str, str]:
        """Frontmost app name, window title and app id from the platform's foreground probe.

        The probe walks the accessibility tree where it is readable; the guards before an action are built on it.
        """
        info = inspect_backend(self._backend)
        return (
            str(info.get("app_name", "") or ""),
            str(info.get("window_title", "") or ""),
            str(info.get("app_id", "") or ""),
        )

    async def _light_identity(self, purpose: str) -> tuple[str, str, str]:
        """The platform's light read of the foreground window; blank when it cannot be read.

        A failing read must not lose the result of the caller (an action that already ran) nor raise out of a gate:
        the caller decides what a blank identity means. A helper that cannot be launched raises an ``OSError``; one
        whose output does not decode (a window title in a legacy encoding) raises a ``ValueError``.
        """
        try:
            return await read_foreground_identity(self._backend)
        except (OSError, ValueError):
            logger.warning("[SECURITY] Foreground identity unreadable for %s", purpose, exc_info=True)
            return "", "", ""

    async def desktop_vision_action(
        self,
        action: DesktopVisionAction,
        coordinate: list[int] | None = None,
        text: str | None = None,
        scroll_direction: ScrollDirection | None = None,
        scroll_amount: int = 3,
        start_coordinate: list[int] | None = None,
        duration: float = 2.0,
        modifiers: list[ModifierKey] | None = None,
    ) -> str | list[object]:
        await self._ensure_not_user_takeover()
        if (refusal := await self._screen_guard.refusal()) is not None:
            return refusal
        async with self._action_lock:
            # Reject invalid key / type payloads before any display I/O —
            # argument safety must not require a capturable display to fail closed.
            combo: KeyCombo | None = None
            if action == "key":
                if not text:
                    return "Error: text (key combo) is required for key action"
                admitted = admit_key(text, self.key_platform)
                if isinstance(admitted, KeyRefusal):
                    return _audit_key_refusal(admitted)
                combo = admitted
            elif action == "type":
                if not text:
                    return "Error: text is required for type action"
                text_blocked = safety.is_dangerous_type_text(text)
                if text_blocked:
                    return f"Safety: {text_blocked}"

            # [SECURITY] Sensitive app guard — foreground app check before any pixel is touched.
            fg_app, fg_title, fg_app_id = await run_ax_call(self._backend, self._foreground_identity)

            blocked = safety.is_sensitive_app(fg_app, fg_title, fg_app_id)
            if blocked:
                logger.warning("[SECURITY] Sensitive app guard (vision): %s", blocked)
                return f"Safety: {blocked}"

            # [SECURITY] iPhone Mirroring gate — during a connect/pairing prompt
            # no coordinate/keyboard action may reach the screen (would either
            # mis-click the pairing dialog or steal focus from it).
            if is_iphone_mirror_app(fg_app, fg_app_id):
                probe = await run_ax_call(self._backend, probe_iphone_mirror_state)
                if probe.state == IPhoneMirrorState.BLOCKED_CONNECT_PROMPT:
                    logger.warning(
                        "[SECURITY] iPhone mirror connect gate (vision): %s",
                        probe.detail,
                    )
                    return f"Safety: {probe.remedy_hint}"

            # [SECURITY] Foreground permission gate for coordinate-based actions.
            if safety.is_foreground_required(action):
                app_denied = await self.check_app_approval(
                    app_name=fg_app,
                    window_title=fg_title,
                    app_id=fg_app_id,
                    operation=f"desktop_vision_action({action})",
                )
                if app_denied is not None:
                    return f"Control denied: {app_denied.error}"

                try:
                    permission_denied = await self.check_foreground_permission(
                        reason=f"Vision action '{action}' requires foreground mouse/keyboard control",
                        operation=f"desktop_vision_action({action})",
                        estimated_duration_seconds=5.0,
                        app_name=fg_app,
                        window_title=fg_title,
                        app_id=fg_app_id,
                    )
                    if permission_denied is not None:
                        return f"Permission denied: {permission_denied.error}"

                    revalidation = await self._revalidate_if_stale_after_approval()
                    if revalidation.refusal is not None:
                        return revalidation.refusal
                finally:
                    self.clear_operation_foreground_waiver()

            # [SECURITY] Desktop semantic guard — coordinate landing-point gate
            # hit-testing the interactive AX refs; unresolvable coordinates pass.
            from myrm_agent_harness.toolkits.computer_use.semantic_gate import (
                DesktopGuardContext,
                enforce_desktop_vision_guard,
            )

            semantic_blocked = await enforce_desktop_vision_guard(
                ctx=DesktopGuardContext(
                    app_name=fg_app,
                    window_title=fg_title,
                    screenshot_provider=self._capture_guard_screenshot,
                    scaler=self.scaler,
                ),
                refs=self._refs.all_refs(),
                action=action,
                coordinate=coordinate,
            )
            if semantic_blocked is not None:
                return semantic_blocked

            if action in (
                "left_click",
                "right_click",
                "middle_click",
                "double_click",
                "triple_click",
            ):
                if coordinate is None or len(coordinate) != 2:
                    return "Error: coordinate [x, y] is required for click actions"
                clicks = {"double_click": 2, "triple_click": 3}.get(action, 1)
                button = {"right_click": "right", "middle_click": "middle"}.get(action, "left")
                result = await self.click_at(
                    coordinate[0],
                    coordinate[1],
                    button=button,
                    clicks=clicks,
                    modifiers=modifiers,
                )
            elif action == "type":
                # Dangerous type payloads are rejected at method entry (no display I/O).
                result = await self.type_text(text or "")
            elif action == "key":
                # Interpreted and checked at method entry (no display I/O); the backend spells it in its own names.
                assert combo is not None
                result = await self.key_press(combo)
            elif action == "scroll":
                if coordinate is None or len(coordinate) != 2 or not scroll_direction:
                    return "Error: coordinate and scroll_direction are required for scroll"
                result = await self.scroll_at(
                    coordinate[0],
                    coordinate[1],
                    scroll_direction,
                    scroll_amount,
                    modifiers=modifiers,
                )
            elif action == "drag":
                if start_coordinate is None or coordinate is None:
                    return "Error: start_coordinate and coordinate are required for drag"
                result = await self.drag(
                    start_coordinate[0],
                    start_coordinate[1],
                    coordinate[0],
                    coordinate[1],
                    modifiers=modifiers,
                )
            elif action == "mouse_move":
                if coordinate is None or len(coordinate) != 2:
                    return "Error: coordinate [x, y] is required for mouse_move"
                result = await self.mouse_move_to(coordinate[0], coordinate[1])
            elif action in ("capture", "screenshot"):
                return await self._capture_if_identified((fg_app, fg_title, fg_app_id))
            elif action == "wait":
                result = await self.wait_seconds(duration)
            else:
                return f"Error: unknown vision action '{action}'"

            if not result.success:
                return f"Vision action '{action}' failed: {result.error}"
            if result.screenshot_base64:
                # The action has already run: an unreadable identity leaves the context label to decide alone.
                return self._build_multimodal_response(
                    result, f"Vision action '{action}' completed.", await self._light_identity("the vision frame")
                )
            return f"Vision action '{action}' completed."

    def _build_multimodal_response(
        self,
        result: ActionResult,
        action_description: str,
        foreground: tuple[str, str, str] = ("", "", ""),
    ) -> str | list[object]:
        """Text plus the frame, or the text alone when a sensitive app is in front of the frame.

        The checks before an action vouch only for the screen it started from, and the action can bring a sensitive
        application to the front (a launcher, a shortcut, a link). The foreground is therefore checked again here
        before any pixel goes to the model: by the context label the reply reports, which on Windows and Linux is the
        window title and on macOS only the application, and by *foreground*, the identity read after the action.
        The capture flows pass none: they ran the identity guard in the same call, right before the frame.
        """
        from langchain_core.messages.content import create_image_block, create_text_block

        ctx = self.screen_context
        if safety.is_sensitive_app(ctx.active_window) or safety.is_sensitive_app(*foreground):
            logger.warning("[SECURITY] Sensitive app guard (vision frame): frame withheld")
            log_capture_refused("sensitive_frame")
            return f"{action_description} The screen is not shown. Safety: {_FRAME_WITHHELD_REASON}"
        info = self.screen_info
        context_parts = [
            action_description,
            f"Screen: {info.width}x{info.height}, DPI: {info.dpi_scale}x. "
            f"Image size: {result.screenshot_size[0]}x{result.screenshot_size[1]}.",
        ]
        if ctx.active_window:
            context_parts.append(f"Active window: {ctx.active_window}")
        context_parts.append(f"Mouse position: ({ctx.mouse_x}, {ctx.mouse_y})")
        if result.output:
            context_parts.append(result.output)
        blocks: list[object] = [
            create_text_block("\n".join(context_parts)),
            create_image_block(base64=result.screenshot_base64, mime_type="image/jpeg"),
        ]
        return blocks
