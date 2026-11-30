"""Channel-to-frontend deep link builders for IM outbound messages.

Serves two link families:
1. **Mobile status** — `/mobile/status/{chatId}#e2ee=<desktop key>&pair=<token>` with a signed pairing token
   for HITL approval on mobile; the fragment is never sent to a server, a tunnel or a relay.
2. **Web chat** — `/{chatId}` pointing to the full WebUI conversation page,
   attached as a default-style button on every IM reply produced in a stored chat so
   users can seamlessly continue in the browser.

[INPUT]
- app.remote_access.pairing::create_pairing_token (POS: Signed short-lived mobile deep link tokens)
- app.core.infra.ingress::resolve_mobile_link_base (POS: Base of links a phone opens: connected relay, else running tunnel, else ingress)
- app.core.infra.ingress::resolve_public_link_base (POS: Public base of links opened elsewhere: running tunnel, else ingress)

[OUTPUT]
- build_mobile_status_deep_link: Scoped `/mobile/status/{chatId}#e2ee=…&pair=…` URL
- resolve_mobile_status_deep_link: Async helper for channel outbound buttons
- build_web_chat_url: Plain `/{chatId}` URL for WebUI continuation
- resolve_web_handoff_components: default-style ActionButton row for IM replies

[POS]
Channel-to-frontend bridge. Builds deep links when a public base URL exists;
gracefully returns empty when no public URL is configured.
No I/O beyond tunnel status and ingress lookup.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.remote_access.pairing import MOBILE_HUB_CONTROL_PURPOSE, create_pairing_token

if TYPE_CHECKING:
    from app.channels.types.components import ActionButton


def build_mobile_status_deep_link(*, chat_id: str, base_url: str) -> str | None:
    """Build scoped mobile status URL when a public base URL is available."""
    if not base_url or not chat_id:
        return None
    from app.remote_access.pairing_links import mobile_path_for_pairing_token

    token = create_pairing_token(chat_id=chat_id, purpose=MOBILE_HUB_CONTROL_PURPOSE)
    path = mobile_path_for_pairing_token(token=token, purpose=MOBILE_HUB_CONTROL_PURPOSE, chat_id=chat_id)
    return f"{base_url}{path}"


async def resolve_mobile_status_deep_link(chat_id: str) -> str | None:
    from app.core.infra.ingress import resolve_mobile_link_base

    return build_mobile_status_deep_link(chat_id=chat_id, base_url=await resolve_mobile_link_base())


async def resolve_mobile_status_action_components(
    chat_id: str,
    *,
    label_key: str = "mobile_hitl_open",
    locale: str = "en",
) -> tuple[tuple[ActionButton, ...], ...]:
    from app.channels.i18n import channel_t
    from app.channels.types.components import ActionButton, ButtonStyle

    deep_link = await resolve_mobile_status_deep_link(chat_id)
    if not deep_link:
        return ()
    return (
        (
            ActionButton(
                label=channel_t(locale, label_key),
                action_id="mobile:open_status",
                style=ButtonStyle.PRIMARY,
                url=deep_link,
            ),
        ),
    )


def build_web_chat_url(*, chat_id: str, base_url: str) -> str | None:
    """Build a WebUI conversation URL for cross-device handoff."""
    if not base_url or not chat_id:
        return None
    return f"{base_url}/{chat_id}"


async def resolve_web_handoff_components(
    chat_id: str,
    *,
    locale: str = "en",
) -> tuple[tuple[ActionButton, ...], ...]:
    """Generate a default-style ActionButton linking to the WebUI chat page.

    Args:
        chat_id: Database Chat UUID (NOT the IM platform peer_id).
                 Callers must resolve the DB UUID before invoking this function.

    Returns empty tuple when no public base URL is available (graceful degradation).
    """
    from app.channels.i18n import channel_t
    from app.channels.types.components import ActionButton, ButtonStyle
    from app.core.infra.ingress import resolve_public_link_base

    url = build_web_chat_url(chat_id=chat_id, base_url=await resolve_public_link_base())
    if not url:
        return ()
    return (
        (
            ActionButton(
                label=channel_t(locale, "web_continue_chat"),
                action_id="web:continue_chat",
                style=ButtonStyle.DEFAULT,
                url=url,
            ),
        ),
    )


__all__ = [
    "build_mobile_status_deep_link",
    "build_web_chat_url",
    "resolve_mobile_status_action_components",
    "resolve_mobile_status_deep_link",
    "resolve_web_handoff_components",
]
