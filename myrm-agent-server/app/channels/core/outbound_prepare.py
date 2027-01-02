"""Outbound message preparation: correlation lineage, capability downgrade, risk gate and delivery verdicts.

[INPUT]
- channels.core.outbound_attachment_guard::withhold_sensitive_attachments (POS: key/credential attachment guard)
- channels.i18n::channel_t, get_locale_from_metadata (POS: channel-scoped localized text)
- channels.types::OutboundMessage, ChannelCapabilities, CorrelationContext, MediaType, METADATA_SYSTEM_LINKS_KEY (POS: channel message value types)
- services.risk.detection::get_detection_service, RiskMatch (POS: stateful risk detection engine with compiled regex cache; the match record it returns)

[OUTPUT]
- set_correlation_context / get_correlation_context: implicit routing lineage across async tasks
- apply_correlation_context: corrects drifted routes from the active lineage
- prepare_outbound: sensitive-attachment guard + capability downgrade + risk gate, the one preparation step shared by every outbound path
- downgrade_components: interactive component and media downgrade (appends text fallback when channel lacks support, writing no link or media URL on a ``spoken`` route; names the links it wrote from link buttons in ``metadata[METADATA_SYSTEM_LINKS_KEY]``)
- apply_outbound_risk_gate: content safety detection before send (reuses RiskDetectionService)
- delivery_unconfirmed: whether a ``send()`` result proves delivery on the channel's declared contract
- undelivered_part / partial_failure_note: the attachments-only remainder and in-band note after a partial delivery

[POS]
Pure message transformations shared by the outbound paths. Outbound messages are auto-downgraded
before dispatch for channels lacking interactive component support: components are rendered as
text appended to content (no link or media URL on a ``spoken`` route, whose text is read aloud);
quick_replies only downgrade ``required=True`` items, silently dropping non-required ones. Callers
pass the capabilities of the route actually used (control-plane egress is text-only), never the
channel object, so the downgrade stays independent of provider instances.
"""

from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import logging
import uuid
from typing import TYPE_CHECKING

from app.channels.core.outbound_attachment_guard import withhold_sensitive_attachments
from app.channels.i18n import channel_t, get_locale_from_metadata
from app.channels.types import (
    METADATA_SYSTEM_LINKS_KEY,
    ActionButton,
    ChannelCapabilities,
    ComponentRow,
    CorrelationContext,
    MediaAttachment,
    MediaType,
    OutboundMessage,
    SelectMenu,
    render_components_as_text,
    render_quick_replies_as_text,
)

if TYPE_CHECKING:
    from app.services.risk.detection import RiskMatch

logger = logging.getLogger(__name__)


# Global context var for implicit routing lineage across async tasks
_correlation_context_var: contextvars.ContextVar[CorrelationContext | None] = contextvars.ContextVar(
    "correlation_context", default=None
)


def set_correlation_context(
    ctx: CorrelationContext | None,
) -> contextvars.Token[CorrelationContext | None]:
    """Set the current correlation context for the async execution flow."""
    return _correlation_context_var.set(ctx)


def get_correlation_context() -> CorrelationContext | None:
    """Get the current correlation context for the async execution flow."""
    return _correlation_context_var.get()


def apply_correlation_context(msg: OutboundMessage) -> OutboundMessage:
    """Apply the active correlation context to an outbound message, correcting drifted routes."""
    ctx = msg.correlation_context or get_correlation_context()
    if not ctx:
        return msg

    # If the message already has the exact same context, no need to replace
    if msg.correlation_context == ctx and msg.channel == ctx.channel and msg.recipient_id == ctx.chat_id:
        return msg

    # Correct the routing using the immutable lineage context
    return dataclasses.replace(
        msg,
        channel=ctx.channel,
        recipient_id=ctx.chat_id or msg.recipient_id,
        correlation_context=ctx,
    )


def apply_outbound_risk_gate(msg: OutboundMessage) -> OutboundMessage:
    """Apply risk detection to outbound message content before sending to IM channels.

    Uses the global RiskDetectionService (compiled regex cache, <1ms).
    If blocked, replaces content with a safe i18n message and fires audit asynchronously.
    Returns the original message unchanged when no rules match or service has zero rules.
    """
    if not msg.content:
        return msg

    from app.services.risk.detection import get_detection_service

    service = get_detection_service()
    if service.rule_count == 0:
        return msg

    result = service.detect(msg.content)
    if not result.blocked:
        return msg

    locale = get_locale_from_metadata(msg.metadata)
    blocked_content = channel_t(locale, "risk_outbound_blocked")

    logger.info(
        "Outbound risk gate blocked message on channel '%s': rules=%s",
        msg.channel,
        [m.display_name for m in result.matches],
    )

    asyncio.ensure_future(_record_outbound_risk_hits(result.matches, msg))
    from app.database.models.outbound_action_ledger import schedule_outbound_ledger_write

    corr = msg.correlation_context or get_correlation_context()
    # The ledger keeps no message text in any outcome, so a blocked attempt carries only its target, route and rule names.
    schedule_outbound_ledger_write(
        channel=msg.channel,
        target=msg.recipient_id,
        session_id=(corr.chat_id if corr and getattr(corr, "chat_id", None) else None) or msg.recipient_id or "",
        trace_id=(corr.trace_id if corr else None) or "",
        agent_id=(getattr(corr, "agent_id", None) if corr else None) or msg.user_id or "",
        outcome="blocked",
        error_detail="; ".join(m.display_name for m in result.matches),
    )

    return dataclasses.replace(msg, content=blocked_content)


async def _record_outbound_risk_hits(matches: tuple[RiskMatch, ...], msg: OutboundMessage) -> None:
    """Fire-and-forget: persist risk hit records for outbound blocked messages."""
    try:
        from app.platform_utils import get_session_factory
        from app.services.risk.detection import get_detection_service

        service = get_detection_service()
        session_factory = get_session_factory()
        # Link the hit to the routing lineage that produced it: the correlation context's
        # trace_id and the chat the outbound was prepared for — the hit must answer
        # "which session tried to send this", not invent a fresh UUID and a recipient.
        corr = get_correlation_context()
        trace_id = (corr.trace_id if corr else None) or str(uuid.uuid4())
        session_id = (corr.chat_id if corr and getattr(corr, "chat_id", None) else None) or msg.recipient_id
        async with session_factory() as db:
            await service.record_hits(
                db,
                matches,
                trace_id=trace_id,
                session_id=session_id,
            )
            await db.commit()
    except Exception:
        # Delivery must not wait on the audit write, but a lost record leaves a blocked message without an audit
        # trail, so the failure has to reach production logs (DEBUG is off there).
        logger.warning("Failed to record outbound risk hits; the blocked message has no hit record", exc_info=True)


def prepare_outbound(msg: OutboundMessage, capabilities: ChannelCapabilities, *, channel_name: str) -> OutboundMessage:
    """Make ``msg`` safe and sendable for a route.

    Order matters: key material is withheld first so the recipient is told the real reason (not "unsupported"),
    then components and media are downgraded to the route's capabilities, then the content risk gate runs.
    """
    guarded = withhold_sensitive_attachments(msg)
    return apply_outbound_risk_gate(downgrade_components(guarded, capabilities, channel_name=channel_name))


def _button_links(row: ComponentRow) -> list[str]:
    """The links of the link buttons of ``row``: what ``render_components_as_text`` writes into the content for it."""
    return [c.url for c in row if isinstance(c, ActionButton) and c.url]


def _note_name(media: MediaAttachment, *, links: bool) -> str:
    """Name for the "attachment not sent" note: ``display_name`` falls back to the URL, which a route without links must not write."""
    name = media.display_name
    return media.media_type.value if not links and name == media.url else name


def _lacking_component(row: ComponentRow, caps: ChannelCapabilities) -> str | None:
    """The capability ``row`` needs and the route lacks (``select_menus`` first), ``None`` when the route shows it natively."""
    if not caps.select_menus and any(isinstance(c, SelectMenu) for c in row):
        return "select_menus"
    if not caps.buttons and any(isinstance(c, ActionButton) for c in row):
        return "buttons"
    return None


def downgrade_components(msg: OutboundMessage, capabilities: ChannelCapabilities, *, channel_name: str) -> OutboundMessage:
    """Downgrade interactive components and unsupported media to text when the route lacks native support.

    Returns the original message unchanged if no downgrade is needed.

    Per-row granularity: a row containing SelectMenu items is downgraded
    independently from rows containing only ActionButton items, allowing
    channels that support buttons but not select menus to keep the buttons.

    For quick_replies, only ``required=True`` items are rendered as text
    fallback (e.g. approval prompts). Non-required items (e.g. suggestions)
    are silently dropped to avoid cluttering text-only channels.

    Media the route cannot carry (``caps.media`` for non-documents, ``caps.file_upload`` for
    documents) becomes a ``[Image: url]`` text line when it has a URL, or a localized "attachment
    not sent" note when it only has a local path; with neither it is dropped.

    **Locale support**: Reads ``msg.metadata["locale"]`` (default: "en" for framework
    internationalization compliance). Business layer should inject user's preferred
    locale via metadata (e.g., from UserConfig or browser Accept-Language header).
    Fallback messages are rendered in the specified language:
    - "zh": "选项", "回复数字选择"
    - "en": "Options", "Reply with a number to select"

    **Logging**: When components or media are downgraded, an INFO-level log is emitted:
    ``Downgrading components/media for channel 'whatsapp': buttons, quick_replies(2) → text fallback``

    **Example**::

        # Original message with a link button
        msg = OutboundMessage(
            channel="whatsapp",
            recipient_id="user123",
            content="Your report is ready:",
            components=(
                (ActionButton(label="Open report", action_id="report:open", url="https://example.com/r/1"),),
            ),
        )

        # After downgrade (WhatsApp doesn't support buttons)
        result = downgrade_components(msg, whatsapp_channel.capabilities, channel_name="whatsapp")
        # result.content = "Your report is ready:\\n\\n• Open report → https://example.com/r/1"
        # result.components = ()

    A button without a ``url`` has no text equivalent and is dropped with its row; use a required
    ``QuickReply`` when the reply can be typed. A route that reads its text aloud (``caps.spoken``)
    writes no link either: its link buttons are dropped the same way and name no system link, and its
    media with a URL becomes the "attachment not sent" note, named by file name or type, never by the URL.
    """
    if not msg.components and not msg.quick_replies and not msg.media:
        return msg

    caps = capabilities
    locale = get_locale_from_metadata(msg.metadata)
    changed = False
    fallback_parts: list[str] = []
    system_links: list[str] = []
    kept_rows: list[ComponentRow] = []
    downgraded_types: list[str] = []

    # A route that reads its text aloud writes no link into it: a URL spoken character by character is noise.
    links = not caps.spoken
    for row in msg.components:
        lacking = _lacking_component(row, caps)
        if lacking is None:
            kept_rows.append(row)
            continue
        text = render_components_as_text((row,), locale=locale, links=links)
        if text:
            fallback_parts.append(text)
            if links:
                system_links.extend(_button_links(row))
        changed = True
        if lacking not in downgraded_types:
            downgraded_types.append(lacking)

    keep_quick_replies = msg.quick_replies
    if msg.quick_replies and not caps.quick_replies:
        required_qrs = tuple(qr for qr in msg.quick_replies if qr.required)
        if required_qrs:
            text = render_quick_replies_as_text(required_qrs, locale=locale)
            if text:
                fallback_parts.append(text)
            downgraded_types.append(f"quick_replies({len(required_qrs)})")
        keep_quick_replies = ()
        changed = True

    keep_media = msg.media
    if msg.media:
        media_fallback_parts = []
        keep_media_list = []

        for m in msg.media:
            is_document = m.media_type == MediaType.DOCUMENT
            should_strip = (is_document and not caps.file_upload) or (not is_document and not caps.media)

            if should_strip:
                if m.url and links:
                    media_fallback_parts.append(f"[{m.media_type.value.capitalize()}: {m.url}]")
                elif m.url or m.path:
                    name = _note_name(m, links=links)
                    media_fallback_parts.append(str(channel_t(locale, "attachment_omitted_note", name=name)))
            else:
                keep_media_list.append(m)

        if media_fallback_parts:
            fallback_parts.extend(media_fallback_parts)
            downgraded_types.append(f"media({len(media_fallback_parts)})")
            changed = True

        keep_media = tuple(keep_media_list)

    if not changed:
        return msg

    logger.info(
        "Downgrading components/media for channel '%s': %s → text fallback",
        channel_name,
        ", ".join(downgraded_types),
    )

    suffix = "\n\n" + "\n".join(fallback_parts) if fallback_parts else ""
    metadata = msg.metadata
    if system_links:
        written = metadata.get(METADATA_SYSTEM_LINKS_KEY) if metadata else None
        earlier = tuple(written) if isinstance(written, (tuple, list)) else ()
        metadata = {**(metadata or {}), METADATA_SYSTEM_LINKS_KEY: (*earlier, *system_links)}
    return dataclasses.replace(
        msg,
        content=msg.content + suffix,
        components=tuple(kept_rows),
        quick_replies=keep_quick_replies,
        media=keep_media,
        metadata=metadata,
    )


def delivery_unconfirmed(capabilities: ChannelCapabilities, msg: OutboundMessage, result: str | None) -> bool:
    """True when ``send()`` returned nothing although the channel promises ids for this message.

    Channels declaring ``message_ids=False`` never return ids, so ``None`` is their success.
    Media-only sends are exempt: providers such as Slack and Telegram return no id for them.
    """
    return result is None and capabilities.message_ids and bool(msg.content)


def undelivered_part(msg: OutboundMessage, failed_names: tuple[str, ...]) -> OutboundMessage:
    """Attachments-only remainder of ``msg`` after a partial delivery.

    Selects the attachments reported as failed (all of them when none of the names matches) so a
    later re-send never duplicates text or attachments the recipient already received.
    """
    failed = tuple(m for m in msg.media if m.display_name in failed_names) or msg.media
    return dataclasses.replace(msg, content="", media=failed, components=(), quick_replies=())


def partial_failure_note(msg: OutboundMessage, failed_names: tuple[str, ...]) -> OutboundMessage:
    """In-band note telling the recipient which attachments did not arrive."""
    locale = get_locale_from_metadata(msg.metadata)
    note = str(channel_t(locale, "attachment_failed_note", names=", ".join(failed_names)))
    metadata = {"locale": msg.metadata["locale"]} if msg.metadata and "locale" in msg.metadata else None
    return OutboundMessage(
        channel=msg.channel,
        recipient_id=msg.recipient_id,
        content=note,
        user_id=msg.user_id,
        metadata=metadata,
        reply_to_id=msg.reply_to_id,
        thread_id=msg.thread_id,
        priority=msg.priority,
    )
