"""Ref-based verb dispatch for the Interactor.

[INPUT]
- core.security.audit::record_decision (POS: audit entry for each credential fill and refusal, by label only)
- core.security.credential_vault::get_global_credential_vault (POS: the saved logins a fill may take, read after the field and the binding pass)
- core.security.filled_secrets::get_filled_secrets (POS: remembers a written secret for its browser context, so snapshots mask it)
- pool.humanize_config::HumanizeConfig (POS: humanization parameters of the interaction layer)
- session.credential_target::FIELD_ATTRIBUTES_JS, WRITE_SECRET_AT_ORIGIN_JS, FieldAttributes, WriteOutcome, credential_target_refusal, not_editable_refusal, unbound_refusal, wrong_site_refusal (POS: the field checks and the origin-checked write of fill_credential)
- session.humanize::INTERACTION_TIMEOUT_MS, click_delay, type_delay (POS: humanized delay helpers and the shared interaction timeout)
- session.interactor_scroll_mixin::_parse_scroll_params (POS: humanized wheel-input scrolling behaviors)

[OUTPUT]
- RefActionMixin: performs one of the 15 ref verbs on a resolved locator and describes the outcome; `fill_credential` writes a saved login into a field of its bound website and audits the fill or the refusal by label

[POS]
Ref verb dispatch mixed into Interactor. Given a resolved locator, performs one of 15 verbs
(click/dblclick/type/fill/fill_credential/press/hover/focus/select/scroll/scroll_to_bottom/
upload_file/drag/check/uncheck) with the humanization stack of the rest of the interaction
(Gaussian delays, Bézier trajectory in CAREFUL mode) and returns the answer text. A credential
fill is checked against its binding before the vault is read, and every fill or refusal is
recorded by label. Action validation, ref resolution, the wait after the action and the answers
to a failed interaction stay in Interactor.interact.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.audit import record_decision
from myrm_agent_harness.core.security.filled_secrets import get_filled_secrets
from myrm_agent_harness.toolkits.browser.session.credential_target import (
    FIELD_ATTRIBUTES_JS,
    WRITE_SECRET_AT_ORIGIN_JS,
    FieldAttributes,
    WriteOutcome,
    credential_target_refusal,
    not_editable_refusal,
    unbound_refusal,
    wrong_site_refusal,
)
from myrm_agent_harness.toolkits.browser.session.humanize import (
    INTERACTION_TIMEOUT_MS,
    click_delay,
    type_delay,
)
from myrm_agent_harness.toolkits.browser.session.interactor_scroll_mixin import (
    _parse_scroll_params,
)

if TYPE_CHECKING:
    from patchright.async_api import Locator, Page

    from myrm_agent_harness.toolkits.browser.pool.humanize_config import HumanizeConfig

# The verb a model calls a fill through; the audit names it so a fill traces back to its tool.
_FILL_TOOL = "browser_interact_tool"


class RefActionMixin:
    """Performs one ref verb on a resolved locator."""

    # Provided by Interactor and the other mixins; declared so the mixin type-checks on its own.
    _page: Page
    _humanize: HumanizeConfig

    if TYPE_CHECKING:

        async def _assert_not_password_field(self, locator: Locator, verb: str) -> None: ...
        async def _bezier_click(self, locator: Locator, ref: str) -> str: ...
        async def _bezier_move_to(self, locator: Locator) -> bool: ...
        async def _scroll_cursor_target(self, locator: Locator) -> tuple[float, float]: ...
        async def _scroll_move_cursor(self, x: float, y: float) -> None: ...
        async def _scroll_with_report(self, x: float, y: float, delta: int, suffix: str) -> str: ...
        async def _scroll_to_bottom_loop(self, locator: Locator, params: dict[str, int]) -> str: ...

    async def _perform_ref_action(
        self,
        action: str,
        ref: str,
        text: str,
        locator: Locator,
    ) -> str:
        """Perform one ref verb on the resolved locator and describe the outcome.

        The driver's exception propagates when the verb fails; the caller answers the
        failures the agent can act on.
        """
        if action == "click":
            if self._humanize.enable_bezier_mouse:
                return await self._bezier_click(locator, ref)
            delay = click_delay(self._humanize)
            await locator.click(delay=delay, timeout=INTERACTION_TIMEOUT_MS)
            return f"Clicked {ref}"

        elif action == "dblclick":
            delay = click_delay(self._humanize)
            await locator.dblclick(delay=delay, timeout=INTERACTION_TIMEOUT_MS)
            return f"Double-clicked {ref}"

        elif action == "type":
            await self._assert_not_password_field(locator, "typing")

            delay_per_char = type_delay(self._humanize)
            typing_timeout = max(INTERACTION_TIMEOUT_MS, len(text) * delay_per_char + 5000)
            await locator.type(text, delay=delay_per_char, timeout=typing_timeout)
            return f"Typed '{text}' into {ref}"

        elif action == "fill":
            await self._assert_not_password_field(locator, "filling")

            await locator.fill(text, timeout=INTERACTION_TIMEOUT_MS)
            return f"Filled {ref} with '{text}'"

        elif action == "fill_credential":
            return await self._fill_credential(locator, ref, text)

        elif action == "press":
            await locator.press(text, timeout=INTERACTION_TIMEOUT_MS)
            return f"Pressed '{text}' on {ref}"

        elif action == "hover":
            if self._humanize.enable_bezier_mouse:
                if not await self._bezier_move_to(locator):
                    await locator.hover(timeout=INTERACTION_TIMEOUT_MS)
            else:
                await locator.hover(timeout=INTERACTION_TIMEOUT_MS)
            return f"Hovered over {ref}"

        elif action == "focus":
            await locator.focus(timeout=INTERACTION_TIMEOUT_MS)
            return f"Focused {ref}"

        elif action == "select":
            # Recorded multi-select steps join option values with "; " —
            # split them so every option is selected instead of trying to
            # match a single blob that no option equals.
            values: str | list[str] = [v.strip() for v in text.split(";")] if ";" in text else text
            await locator.select_option(values, timeout=INTERACTION_TIMEOUT_MS)
            return f"Selected '{text}' in {ref}"

        elif action == "scroll":
            try:
                delta = int(text)
            except ValueError as exc:
                raise ValueError(f"Scroll requires numeric text (pixel delta), got: {text}") from exc

            target_x, target_y = await self._scroll_cursor_target(locator)
            await self._scroll_move_cursor(target_x, target_y)
            return await self._scroll_with_report(target_x, target_y, delta, "")

        elif action == "scroll_to_bottom":
            return await self._scroll_to_bottom_loop(locator, _parse_scroll_params(text))

        elif action == "upload_file":
            await locator.set_input_files(text, timeout=INTERACTION_TIMEOUT_MS)
            return f"Uploaded file to {ref}: {text}"

        elif action == "drag":
            parts = text.split(",")
            if len(parts) != 2:
                raise ValueError(f"Drag requires 'x,y' text, got: {text}")

            try:
                x, y = int(parts[0]), int(parts[1])
            except ValueError as exc:
                raise ValueError(f"Drag requires numeric 'x,y', got: {text}") from exc

            await locator.drag_to(self._page.locator("body"), target_position={"x": x, "y": y})
            return f"Dragged {ref} to ({x}, {y})"

        elif action == "check":
            await locator.check(timeout=INTERACTION_TIMEOUT_MS)
            return f"Checked {ref}"

        elif action == "uncheck":
            await locator.uncheck(timeout=INTERACTION_TIMEOUT_MS)
            return f"Unchecked {ref}"

        return f"Unknown action: {action}"

    async def _fill_credential(self, locator: Locator, ref: str, label: str) -> str:
        """Type a saved credential into the field ``locator`` names, and audit the fill or the refusal by label only."""
        try:
            origin = await self._write_credential(locator, label)
        except ValueError as refusal:
            record_decision(_FILL_TOOL, "CREDENTIAL_FILL_DENY", str(refusal))
            raise
        record_decision(_FILL_TOOL, "CREDENTIAL_FILLED", f"Filled credential '{label}' into {ref} of {origin}")
        return f"Filled credential '{label}' into {ref} [CREDENTIAL_FILLED]"

    async def _write_credential(self, locator: Locator, label: str) -> str:
        """Write the saved credential into the field ``locator`` names, where the credential's binding allows it.

        The type check, the origin check and the write all act on one element handle, so a page that re-renders between
        them cannot move the secret to another field. The vault is read only after the field and its binding pass.
        Returns the origin the secret was written on.
        """
        from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault

        # A label ending in -totp names a TOTP secret, which only a one-time-code field takes.
        is_totp = label.endswith("-totp")
        element = await locator.element_handle(timeout=INTERACTION_TIMEOUT_MS)
        try:
            field: FieldAttributes = await element.evaluate(FIELD_ATTRIBUTES_JS)
            refusal = credential_target_refusal(field, label, totp=is_totp)
            if refusal is not None:
                raise ValueError(refusal)

            vault = get_global_credential_vault()
            binding = vault.binding_of(label)
            if binding is None:
                raise ValueError(f"Failed to retrieve credential for label '{label}': not found in vault")
            origin = binding.origin
            if origin is None:
                raise ValueError(unbound_refusal(label))
            if field["origin"] != origin:
                raise ValueError(wrong_site_refusal(label))

            # A fill waits for a field to show, so a hidden one is reported rather than written out of sight.
            await element.wait_for_element_state("visible", timeout=INTERACTION_TIMEOUT_MS)
            try:
                secret = vault.get_totp_token(label) if is_totp else vault.get_password(label)
            except Exception as e:
                raise ValueError(f"Failed to retrieve credential for label '{label}': {e}") from e

            # The origin is checked again in the page that holds the field, in the same call that writes the secret.
            outcome: WriteOutcome = await element.evaluate(
                WRITE_SECRET_AT_ORIGIN_JS, {"origin": origin, "secret": secret}
            )
            if outcome == "wrong_origin":
                raise ValueError(wrong_site_refusal(label))
            if outcome == "not_editable":
                raise ValueError(not_editable_refusal(label))
            # Remembered once written, so the snapshots of this context mask the value wherever the page shows it.
            get_filled_secrets().remember(self._page.context, secret)
            return origin
        finally:
            await element.dispose()
