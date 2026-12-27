"""[INPUT]
- app.database.models::Chat, ChatParkedOverlay (POS: 聊天行与停靠回合安全覆盖表，后者以聊天 id 为外键）
- sqlalchemy::JSON, exists, literal, select (POS: SQL 构造）
- sqlalchemy.dialects.sqlite::insert (POS: SQLite 的 INSERT ... ON CONFLICT）
- sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
- ChatParkedOverlayRepository: read and replace the security overlay a parked turn keeps for its chat

[POS]
停靠回合安全覆盖仓储。只管存取 ChatParkedOverlay 的 JSON 形态（SecurityOverlaySpec）；解析与取舍在
``app.services.agent.parked_overlay``。删除由外键级联完成，随聊天行永久删除而清除。
"""

from __future__ import annotations

from sqlalchemy import JSON, exists, literal, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Chat, ChatParkedOverlay


class ChatParkedOverlayRepository:
    @staticmethod
    async def get(db: AsyncSession, chat_id: str) -> dict[str, object] | None:
        """The stored overlay as stored, or ``None`` when no turn of the chat has parked."""
        return (
            await db.execute(select(ChatParkedOverlay.security_overlay).where(ChatParkedOverlay.chat_id == chat_id))
        ).scalar_one_or_none()

    @staticmethod
    async def put(db: AsyncSession, chat_id: str, overlay: dict[str, object]) -> bool:
        """Replace the chat's overlay: each park supersedes the one kept before it.

        The chat's existence is checked by the statement that stores the overlay, so a chat deleted meanwhile gets no row
        back and the foreign key is never violated. Returns ``False`` and writes nothing when the chat has no row: the
        overlay belongs to the chat's row, so a chat without one has nothing to keep it for.
        """
        source = select(literal(chat_id).label("chat_id"), literal(overlay, JSON).label("security_overlay")).where(
            exists().where(Chat.id == chat_id)
        )
        upsert = sqlite_insert(ChatParkedOverlay).from_select(["chat_id", "security_overlay"], source)
        upsert = upsert.on_conflict_do_update(
            index_elements=["chat_id"], set_={"security_overlay": upsert.excluded.security_overlay}
        )
        return (await db.execute(upsert.returning(ChatParkedOverlay.chat_id))).scalar_one_or_none() is not None
