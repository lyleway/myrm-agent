"""
[INPUT] models.base::Base (POS: ORM 模型基类)
[OUTPUT] ChatWorktree: 会话的隔离工作副本（一个会话在一个仓库里的 git worktree）
[POS] 会话隔离副本登记。每行记下一个会话从哪个仓库、哪个提交切出了哪个目录与分支，
以及撤销隔离时把会话的工作目录还原成什么。
"""

from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ChatWorktree(Base):
    """One repository's isolated working copy of a chat.

    No foreign key to ``chats``: the row outlives the chat row, because the teardown of a permanently deleted chat runs
    after its database rows are gone and still has to know which directory and branch to clean up.
    """

    __tablename__ = "chat_worktrees"
    __table_args__ = (UniqueConstraint("chat_id", "source_root", name="uq_chat_worktrees_chat_source"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    # Real path of the repository's working tree the copy was cut from; the copy is delivered back to this repository.
    source_root: Mapped[str] = mapped_column(Text, nullable=False)
    # Real path of the copy, below the host-owned worktrees directory.
    path: Mapped[str] = mapped_column(Text, nullable=False)
    branch: Mapped[str] = mapped_column(String(255), nullable=False)
    # The branch the source repository had checked out when the copy was cut; ``None`` on a detached HEAD.
    base_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The commit everything the chat changed is measured against.
    base_commit: Mapped[str] = mapped_column(String(64), nullable=False)
    # Where the chat's working directory sits inside the copy (``""`` is the copy's root); ``None`` when the chat's
    # working directory is not in this repository.
    workspace_subpath: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the chat's working directory field held before it pointed into the copy (``None``: nothing, the project's
    # folder applied); only meaningful when ``workspace_subpath`` is set.
    previous_workspace_dir: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
