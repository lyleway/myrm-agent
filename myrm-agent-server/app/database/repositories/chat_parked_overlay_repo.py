"""[INPUT]
- app.database.models::ChatParkedOverlay (POS: 停靠回合安全覆盖表，以聊天 id 为键)
- sqlalchemy.ext.asyncio::AsyncSession (POS: async database session)

[OUTPUT]
- ChatParkedOverlayRepository: read and replace the security overlay a parked turn keeps for its chat

[POS]
停靠回合安全覆盖仓储。只管存取 ChatParkedOverlay 的 JSON 形态（SecurityOverlaySpec）；解析与取舍在
    ``app.services.agent.parked_overlay``。删除随会话永久删除发生，见 ChatsMixin.permanently_delete_chat。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import ChatParkedOverlay


class ChatParkedOverlayRepository:
    @staticmethod
    async def get(db: AsyncSession, chat_id: str) -> dict[str, object] | None:
        """The stored overlay as stored, or ``None`` when no turn of the chat has parked."""
        return (
            await db.execute(select(ChatParkedOverlay.security_overlay).where(ChatParkedOverlay.chat_id == chat_id))
        ).scalar_one_or_none()

    @staticmethod
    async def put(db: AsyncSession, chat_id: str, overlay: dict[str, object]) -> None:
        """Replace the chat's overlay: each park supersedes the one kept before it."""
        await db.merge(ChatParkedOverlay(chat_id=chat_id, security_overlay=overlay))
