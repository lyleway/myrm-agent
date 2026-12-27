"""
[INPUT] models.base::Base (POS: ORM 模型基类)
[OUTPUT] ChatParkedOverlay: the security overlay of a chat's newest turn that parked at an interrupt
[POS] 停靠回合安全覆盖。以聊天 id（即 LangGraph 线程 id）为键，独立于 chats 行：新会话的行在第一次生成事件时才提交，停靠可能早于它。
"""

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ChatParkedOverlay(Base):
    """The security overlay of the newest turn that parked at an interrupt waiting for the user's answer.

    Keyed by the chat id, which is also the LangGraph thread id, and without a foreign key to ``chats``: a turn can park
    before its chat row exists, since a new chat's row is committed at its first generation event. Each park replaces the
    row, and only a resume reads it. Permanently deleting the chat removes it; a trashed chat keeps it, so a restore
    still resumes its pending interrupt under the posture it parked with.
    """

    __tablename__ = "chat_parked_overlays"

    chat_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    security_overlay: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
