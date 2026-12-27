"""
[INPUT] models.base::Base (POS: ORM 模型基类)
[OUTPUT] ChatParkedOverlay: the security overlay of a chat's newest turn that parked at an interrupt
[POS] 停靠回合安全覆盖。以聊天 id（即 LangGraph 线程 id）为键，外键指向 chats 并级联删除：永久删除聊天时随之清除，进回收站则保留。
"""

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ChatParkedOverlay(Base):
    """The security overlay of the newest turn that parked at an interrupt waiting for the user's answer.

    Keyed by the chat id, which is also the LangGraph thread id. The foreign key cascades, so permanently deleting the
    chat removes the overlay with its row; a trashed chat keeps it, so a restore still resumes the pending interrupt under
    the posture it parked with. A turn whose chat has no row keeps no overlay (see ``app.services.agent.parked_overlay``).
    """

    __tablename__ = "chat_parked_overlays"

    chat_id: Mapped[str] = mapped_column(String(255), ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True)
    security_overlay: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
