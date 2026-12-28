"""
[INPUT] channels.types::InboundMessage, ContextEntry, models.channel_message::ChannelMessageModel, myrm_agent_harness.api::redact_sensitive_text (POS: 凭据脱敏 SSOT), routing.identity_scope::is_untrusted_sender (POS: 访客 / 配对成员判定), core.utils.time_utils::as_utc (POS: SQLite 读回的时间不带偏移，取 epoch 前先固定为 UTC), database.factory::acquire_write_lock (POS: 写入路径在第一条语句前取 SQLite 写锁)
[OUTPUT] ChannelDataPlaneService: 渠道数据平面核心服务
[POS] 渠道消息数据平面（Channel Data Plane）。负责入站消息脱敏、确定性抗噪打标、持久化明细落盘、自产回复追溯与上下文提取。
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from myrm_agent_harness.api import redact_sensitive_text

if TYPE_CHECKING:
    from myrm_agent_harness.api import (
        DistillationCandidate,
    )

from app.channels.routing.identity_scope import is_untrusted_sender
from app.channels.types import ContextEntry, InboundMessage
from app.core.utils.time_utils import as_utc
from app.database.connection import get_session
from app.database.factory import acquire_write_lock
from app.database.models.channel_message import ChannelMessageModel
from app.database.repositories.channel_message_repo import ChannelMessageRepository

logger = logging.getLogger(__name__)

# Keywords identifying automated monitoring or broadcast bots
_BOT_SENDER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"bot\b", re.IGNORECASE),
    re.compile(r"(sentry|prometheus|grafana|alertmanager|webhook|monitor|ci[-_]?cd)", re.IGNORECASE),
    re.compile(r"(机器人|系统通知|告警|打卡|提醒助手)"),
)

# The ledger keeps only the sender-timezone keys that extract_channel_message_offset_minutes reads. Document text,
# image and video references and contact cards stay in the turn's metadata, out of rows kept for 30 days. No channel
# writes these keys into msg.metadata, so the rows carry no metadata.
_LEDGER_METADATA_KEYS: frozenset[str] = frozenset({"offset_minutes", "tz_offset", "timezone", "tz"})


def is_learning_eligible(content: str, sender_name: str | None = None) -> bool:
    """Determine whether a message represents high-signal human context suitable for memory.

    Filters out slash commands, pure noise/emojis, and automated system bot alerts.
    """
    if not content:
        return False

    stripped = content.strip()
    # Skip slash commands and control inputs
    if stripped.startswith(("/", "!", "#")):
        return False

    # Skip extremely short noise
    if len(stripped) < 2:
        return False

    # Check if sender matches bot signatures
    if sender_name:
        for pattern in _BOT_SENDER_PATTERNS:
            if pattern.search(sender_name):
                return False

    return True


class ChannelDataPlaneService:
    """Channel Data Plane service coordinating message persistence and context reconstruction."""

    @staticmethod
    async def record_inbound(
        msg: InboundMessage,
        *,
        is_trigger: bool,
        is_command: bool = False,
        is_authenticated: bool = False,
        received_at: datetime | None = None,
    ) -> ChannelMessageModel | None:
        """Sanitize, tag, and persist an inbound message to the channel DWD ledger.

        ``is_command`` marks a command the router answers without a turn (a diagnostic command, a thread mute). Its row
        is kept, as a message addressed to the bot, and it takes no slot of the daily quota.

        ``received_at`` is the time the row is stamped with, and defaults to the write time. The group context buffer
        passes its own receipt time, so a buffered message and its row carry the same timestamp.

        Only the keys in ``_LEDGER_METADATA_KEYS`` are persisted from ``msg.metadata``. Document text, image and video
        references and contact cards stay out of the row. Transcripts (voice, and the audio of a video) and sticker
        descriptions are part of ``msg.content``, so they are stored like typed text, after the same masking.

        Security gate, fail closed: a row is learning_eligible only when the caller sets ``is_authenticated`` (a
        direct-message turn of an identity that is neither a guest nor a paired member), the sender is not untrusted,
        and the heuristics pass. Group rows are written without it, because their sender identity is not resolved at
        write time, so the behavioral measurement never reads another person's words into the owner's profile.
        """
        try:
            chat_id = msg.chat_id or msg.sender_id
            if not chat_id:
                return None

            raw_content = str(msg.content or "")
            redacted_content = redact_sensitive_text(raw_content)
            trusted = is_authenticated and not is_untrusted_sender(msg.user_id or "", msg)
            eligible = trusted and is_learning_eligible(redacted_content, msg.sender_name)

            message_id = msg.message_id or f"msg_{uuid.uuid4().hex[:16]}"
            kept_metadata = {k: v for k, v in (msg.metadata or {}).items() if k in _LEDGER_METADATA_KEYS}
            meta_str = json.dumps(kept_metadata, ensure_ascii=False) if kept_metadata else None

            entry = ChannelMessageModel(
                id=message_id,
                channel=msg.channel,
                chat_id=chat_id,
                thread_id=msg.thread_id,
                sender_id=msg.sender_id or "unknown",
                sender_name=msg.sender_name,
                content=redacted_content,
                is_trigger=is_trigger,
                is_command=is_command,
                is_self=False,
                is_group=bool(msg.is_group),
                learning_eligible=eligible,
                metadata_json=meta_str,
                created_at=received_at or datetime.now(timezone.utc),
            )

            async with get_session() as session:
                # Take the write lock first: record_message's savepoint has to open after it (see its docstring).
                await acquire_write_lock(session)
                await ChannelMessageRepository.record_message(session, entry)
                await session.commit()

            return entry
        except Exception as exc:
            # Data plane persistence must never crash the primary message dispatch pipeline
            logger.warning(
                "ChannelDataPlane: failed to persist inbound message for %s/%s: %s",
                msg.channel,
                msg.chat_id,
                exc,
            )
            return None

    @staticmethod
    async def record_outbound(
        channel: str,
        chat_id: str,
        content: str,
        *,
        thread_id: str | None = None,
        reply_to_id: str | None = None,
    ) -> ChannelMessageModel | None:
        """Persist an agent's outbound reply to prevent multi-round conversational amnesia."""
        try:
            redacted_content = redact_sensitive_text(content)
            message_id = f"out_{uuid.uuid4().hex[:16]}"
            meta = {"reply_to_id": reply_to_id} if reply_to_id else None

            entry = ChannelMessageModel(
                id=message_id,
                channel=channel,
                chat_id=chat_id,
                thread_id=thread_id,
                sender_id="agent",
                sender_name="Assistant",
                content=redacted_content,
                is_trigger=False,
                is_self=True,
                is_group=True,
                learning_eligible=False,
                metadata_json=json.dumps(meta) if meta else None,
                created_at=datetime.now(timezone.utc),
            )

            async with get_session() as session:
                # Take the write lock first: record_message's savepoint has to open after it (see its docstring).
                await acquire_write_lock(session)
                await ChannelMessageRepository.record_message(session, entry)
                await session.commit()

            return entry
        except Exception as exc:
            logger.warning(
                "ChannelDataPlane: failed to persist outbound reply for %s/%s: %s",
                channel,
                chat_id,
                exc,
            )
            return None

    @staticmethod
    async def get_recent_context_entries(
        channel: str,
        chat_id: str,
        limit: int = 20,
        *,
        since: datetime | None = None,
    ) -> list[tuple[str, ContextEntry]]:
        """Fetch chronological observed messages created after ``since`` as ``(ledger message id, ContextEntry)`` pairs.

        Messages addressed to the bot are left out: they either started a turn (the session transcript carries them)
        or were turned away (quota, full queue), and a turned-away sender's text must not reach another turn's prompt.
        """
        try:
            async with get_session() as session:
                rows = await ChannelMessageRepository.get_recent_context(
                    session,
                    channel=channel,
                    chat_id=chat_id,
                    limit=limit,
                    since=since,
                    observed_only=True,
                )

            entries: list[tuple[str, ContextEntry]] = []
            from myrm_agent_harness.api import is_alert_or_bot_sender

            for row in rows:
                # Observed-context hygiene: bot/alert chatter (monitor feeds,
                # other agents) crowds out human context and can seed bot-to-bot
                # loops. Same predicate as the distillation layer.
                if row.sender_name and is_alert_or_bot_sender(row.sender_name):
                    continue
                entries.append(
                    (
                        row.id,
                        ContextEntry(
                            sender_id=row.sender_id,
                            content=row.content,
                            timestamp=as_utc(row.created_at).timestamp(),
                            sender_name=row.sender_name,
                        ),
                    )
                )
            return entries
        except Exception as exc:
            logger.warning(
                "ChannelDataPlane: failed to load recent context for %s/%s: %s",
                channel,
                chat_id,
                exc,
            )
            return []

    @staticmethod
    def to_distillation_candidate(model: ChannelMessageModel) -> DistillationCandidate:
        """Convert a channel message model to a Harness DistillationCandidate.

        Maps channel-level properties (is_self, sender, bot signals) to the
        tri-state identity and provenance structure enforced by distillation guards.
        """
        from myrm_agent_harness.api import (
            DistillationCandidate,
            DistillationOrigin,
            EvidenceReference,
            SelfIdentityState,
            is_alert_or_bot_sender,
        )

        is_bot = not model.learning_eligible or is_alert_or_bot_sender(model.sender_name)
        is_agent = model.sender_id == "agent" or (model.is_self and model.sender_name == "Assistant")

        if is_agent:
            origin = DistillationOrigin.AGENT
            identity = SelfIdentityState.OTHER
        elif is_bot:
            origin = DistillationOrigin.BOT
            identity = SelfIdentityState.OTHER
        else:
            origin = DistillationOrigin.USER
            if model.is_self is True:
                identity = SelfIdentityState.SELF
            elif model.is_self is False:
                # Private non-self messages without confirmed identity are UNCONFIRMED; group peers are OTHER
                identity = SelfIdentityState.UNCONFIRMED if not model.is_group else SelfIdentityState.OTHER
            else:
                identity = SelfIdentityState.UNCONFIRMED

        evidence = [
            EvidenceReference(
                source_id=f"channel:{model.channel}:{model.chat_id}",
                message_id=model.id,
                channel_id=model.channel,
                timestamp=model.created_at,
                quote_snippet=model.content[:160] if model.content else None,
                author_id=model.sender_id,
            )
        ]

        candidate = DistillationCandidate(
            content=model.content,
            origin=origin,
            is_self=identity,
            is_bot_or_alert=is_bot,
            sender_name=model.sender_name,
            evidence=evidence,
        )

        from myrm_agent_harness.api import check_distillable

        from app.services.agent.memory_brief_telemetry.metrics import record_distillation_rejection

        check = check_distillable(candidate)
        if not check.allowed and check.rejection_code:
            record_distillation_rejection(check.rejection_code.value)

        return candidate
