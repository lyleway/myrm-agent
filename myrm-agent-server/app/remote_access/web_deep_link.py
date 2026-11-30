"""Channel-to-frontend deep link for IM outbound messages.

The link names a page and carries no credential: whoever receives it still has to sign in to open it,
so it is safe to attach to a message that everyone in the chat can read.

[INPUT]
- app.core.infra.ingress::resolve_public_link_base (POS: Public base of links opened elsewhere: running tunnel, else ingress)

[OUTPUT]
- build_web_chat_url: Plain `/{chatId}` URL for WebUI continuation
- resolve_web_handoff_components: default-style ActionButton row for IM replies

[POS]
Channel-to-frontend bridge. Points at the full WebUI conversation page, attached as a default-style
button on every IM reply produced in a stored chat so users can seamlessly continue in the browser.
Gracefully returns empty when no public base URL is configured.
No I/O beyond tunnel status and ingress lookup.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.channels.types.components import ActionButton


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
    "build_web_chat_url",
    "resolve_web_handoff_components",
]
