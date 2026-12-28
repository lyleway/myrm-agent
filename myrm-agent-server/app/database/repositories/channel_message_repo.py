"""
[INPUT] models.channel_message::ChannelMessageModel, sqlalchemy::AsyncSession
[OUTPUT] ChannelMessageRepository: 多渠道入站明细仓储层
[POS] 渠道数据平面（Channel Data Plane）持久化访问。提供极速单条追加、上下文拉取、知识学习候选集查询与 30 天冷热生命周期滚动修剪。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Sequence, cast

from sqlalchemy import Integer, delete, func, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.channel_message import ChannelMessageModel


class ChannelMessageRepository:
    """Repository managing channel inbound message records."""

    @staticmethod
    async def record_message(
        session: AsyncSession,
        message: ChannelMessageModel,
    ) -> ChannelMessageModel:
        """Persist one redacted and tagged channel message; a duplicate ``message_id`` is absorbed.

        The session must already hold the SQLite write lock (``factory.acquire_write_lock``) before its first statement.
        The savepoint has to open after the lock: taking the lock commits the transaction first, and that commit
        discards a savepoint opened before it, so the release fails. A duplicate rolls back only the savepoint.
        """
        try:
            if hasattr(session, "begin_nested"):
                nested = session.begin_nested()
                if hasattr(nested, "__aenter__"):
                    async with nested:
                        session.add(message)
                        await session.flush()
                else:
                    session.add(message)
                    await session.flush()
            else:
                session.add(message)
                await session.flush()
        except IntegrityError:
            # Idempotently absorb duplicate message_id on webhook retries
            pass
        return message

    @staticmethod
    async def get_recent_context(
        session: AsyncSession,
        channel: str,
        chat_id: str,
        limit: int = 30,
        *,
        since: datetime | None = None,
        observed_only: bool = False,
    ) -> list[ChannelMessageModel]:
        """Fetch the most recent N messages for a chat, ordered chronologically (oldest to newest).

        ``since`` keeps only rows created after it. ``observed_only`` drops the messages addressed to the bot
        (``is_trigger``): one either started a turn, whose transcript already carries it, or was answered or turned
        away without one (a command, quota, full queue), and none of them belongs in another turn's context.
        """
        conditions = [
            ChannelMessageModel.channel == channel,
            ChannelMessageModel.chat_id == chat_id,
            # Agent's own replies already live in the session transcript;
            # re-injecting them here would duplicate turns in the prompt.
            ChannelMessageModel.is_self.is_not(True),
        ]
        if since is not None:
            conditions.append(ChannelMessageModel.created_at > since)
        if observed_only:
            conditions.append(ChannelMessageModel.is_trigger.is_(False))
        stmt = select(ChannelMessageModel).where(*conditions).order_by(ChannelMessageModel.created_at.desc()).limit(limit)
        result = await session.execute(stmt)
        messages: Sequence[ChannelMessageModel] = result.scalars().all()
        # Return in ascending order for natural prompt turn reconstruction
        return list(reversed(messages))

    @staticmethod
    async def get_learning_candidates(
        session: AsyncSession,
        channel: str | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> list[ChannelMessageModel]:
        """Fetch messages eligible for knowledge extraction and background memory distillation."""
        stmt = select(ChannelMessageModel).where(
            ChannelMessageModel.learning_eligible.is_(True),
            ChannelMessageModel.is_self.is_(False),
        )
        if channel:
            stmt = stmt.where(ChannelMessageModel.channel == channel)
        if since:
            stmt = stmt.where(ChannelMessageModel.created_at >= since)

        stmt = stmt.order_by(ChannelMessageModel.created_at.asc()).limit(limit)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def prune_expired(
        session: AsyncSession,
        retention_days: int = 30,
    ) -> int:
        """Prune messages older than retention_days. Returns the number of pruned rows."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        stmt = delete(ChannelMessageModel).where(ChannelMessageModel.created_at < cutoff)
        result = cast(CursorResult[tuple[object, ...]], await session.execute(stmt))
        await session.flush()
        return int(result.rowcount or 0)

    @staticmethod
    async def get_daily_trigger_count(
        session: AsyncSession,
        channel: str,
        sender_id: str,
    ) -> int:
        """Count the messages a sender addressed to the bot today (UTC) that take a slot of the daily quota.

        A command answered without a turn takes none, so checking the quota does not use it up.
        """
        today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        stmt = select(func.count(ChannelMessageModel.id)).where(
            ChannelMessageModel.channel == channel,
            ChannelMessageModel.sender_id == sender_id,
            ChannelMessageModel.is_trigger.is_(True),
            ChannelMessageModel.is_command.is_(False),
            ChannelMessageModel.created_at >= today_start,
        )
        result = await session.execute(stmt)
        return int(result.scalar() or 0)

    @staticmethod
    async def get_messages_for_behavioral_analysis(
        session: AsyncSession,
        channel: str | None = None,
        since: datetime | None = None,
        limit: int = 2000,
    ) -> list[ChannelMessageModel]:
        """Fetch chronological interaction messages for pure-deterministic routine measurement."""
        stmt = select(ChannelMessageModel).where(
            ChannelMessageModel.learning_eligible.is_(True),
        )
        if channel:
            stmt = stmt.where(ChannelMessageModel.channel == channel)
        if since:
            stmt = stmt.where(ChannelMessageModel.created_at >= since)

        stmt = stmt.order_by(ChannelMessageModel.created_at.asc()).limit(limit)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def get_channel_stats(
        session: AsyncSession,
        channel: str | None = None,
    ) -> dict[str, int]:
        """Get aggregate counts for channel data plane monitoring."""
        stmt = select(
            func.count(ChannelMessageModel.id),
            func.sum(func.cast(ChannelMessageModel.learning_eligible, Integer)),
            func.sum(func.cast(ChannelMessageModel.is_trigger, Integer)),
        )
        if channel:
            stmt = stmt.where(ChannelMessageModel.channel == channel)

        result = await session.execute(stmt)
        row = result.first()
        total_count = int(row[0] or 0) if row else 0
        learning_count = int(row[1] or 0) if row and row[1] is not None else 0
        trigger_count = int(row[2] or 0) if row and row[2] is not None else 0

        return {
            "total_messages": total_count,
            "learning_eligible": learning_count,
            "trigger_messages": trigger_count,
        }

    @staticmethod
    async def clear_chat_history(
        session: AsyncSession,
        channel: str,
        chat_id: str | None = None,
    ) -> int:
        """GDPR Right to be Forgotten: delete a channel's ledger rows, or one chat's, triggers and ambient messages alike."""
        stmt = delete(ChannelMessageModel).where(ChannelMessageModel.channel == channel)
        if chat_id:
            stmt = stmt.where(ChannelMessageModel.chat_id == chat_id)
        result = cast(CursorResult[tuple[object, ...]], await session.execute(stmt))
        await session.flush()
        return int(result.rowcount or 0)
