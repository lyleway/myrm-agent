"""
[INPUT] models.base::Base (POS: ORM 模型基类)
[OUTPUT] Chat: 聊天会话, Message: 消息, ConversationFork: 对话分支, SYSTEM_NOTICE_EXTRA_KEYS: 系统通知行的 extra_data 标记键, WAKEUP_NOTICE_KEY / WAKEUP_NOTICE_{FOLLOWUP,DEGRADED,SUPPRESSED} / WAKEUP_NOTICE_INERT_KINDS: 后台完成通知用户行的标记及其种类（降级、抑制两种不起回合）, WAKEUP_NOTICE_KIND / NOT_WAKEUP_NOTICE: 通知行标记的 SQL 表达式及「不是通知行」谓词
[POS] 会话与消息域模型。管理聊天会话、消息记录和对话分支。
"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base

# `extra_data` keys that mark an assistant row as a system notice (the server appended it; the model did not answer
# with it). A notice is never a version of a turn's answer, so retry and version counting leave it alone.
BACKGROUND_JOB_NOTICE_KEY = "background_job"
VOICE_BACKGROUND_TASK_NOTICE_KEY = "voice_background_task"
SYSTEM_NOTICE_EXTRA_KEYS: tuple[str, ...] = (BACKGROUND_JOB_NOTICE_KEY, VOICE_BACKGROUND_TASK_NOTICE_KEY)

# `extra_data` key of the user row the server appends for a settled background task; its value is what the wake router
# did with the settlement. A followup starts a wake turn that answers the row. A degraded or suppressed settlement starts
# none, so such a row is a note for the next turn and never "the last thing the user said".
WAKEUP_NOTICE_KEY = "wakeup_notice"
WAKEUP_NOTICE_FOLLOWUP = "followup"
WAKEUP_NOTICE_DEGRADED = "degraded"
WAKEUP_NOTICE_SUPPRESSED = "suppressed"
WAKEUP_NOTICE_INERT_KINDS: tuple[str, ...] = (WAKEUP_NOTICE_DEGRADED, WAKEUP_NOTICE_SUPPRESSED)


class Chat(Base):
    """聊天会话表"""

    __tablename__ = "chats"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    agent_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    first_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_mode: Mapped[str] = mapped_column(String(50), default="fast", nullable=False)
    active_moa_preset_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    source: Mapped[str] = mapped_column(String(50), default="web", nullable=False, index=True)
    channel_session_key: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)

    compacted_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    compacted_before_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    compacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    compacted_tokens_saved: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compaction_failure_cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    compaction_failure_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    compression_ineffective_streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # Digest of the conversation (active branch + compacted summary) the agent's checkpoint thread held when the last
    # turn completed. The thread is trusted only while this still equals the digest of the stored conversation: NULL
    # (new, upgraded or forked chat) or a stale value (a turn that did not complete, an edit, a compaction) makes the
    # next turn rebuild the thread from the stored messages.
    history_sync_token: Mapped[str | None] = mapped_column(String(64), nullable=True)

    session_notes_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Store JIT ephemeral subagents for session resume and crash recovery
    ephemeral_subagents: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)

    # Persisted loaded skill names for session skill contract (survives compaction / history trim)
    session_loaded_skill_names: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    # Per-chat working directory: agent CWD and sandbox boundary
    workspace_dir: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    # HITL-granted extra directory roots for this chat session
    session_access_roots: Mapped[list[dict[str, object]] | None] = mapped_column(JSON, nullable=True)

    # CLI-native session ids of external agents (Claude Code ``--resume``) keyed by harness session id, so a
    # restart of the server resumes the same external conversation: {session_id: {cli_session_id, cwd}}.
    # Never stored for incognito chats and never copied to forks; a context flush resets it.
    external_cli_sessions: Mapped[dict[str, dict[str, str]] | None] = mapped_column(JSON, nullable=True)

    # Standing answers the person gave to external agents' permission requests in this chat (see
    # ``app.services.external_agents.permission_rules``): a list of rule entries that each lapse after a few hours.
    # Never stored for incognito chats and never copied to forks; a context flush leaves them, the rules list shows them.
    external_agent_permission_rules: Mapped[list[dict[str, object]] | None] = mapped_column(JSON, nullable=True)

    # Project grouping: organize chats into user-defined projects
    project_id: Mapped[str | None] = mapped_column(
        String(255),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Pinned thread support: user can pin up to 9 chats for quick access
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pin_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Incognito mode: hide from sidebar, do not persist to memory
    is_incognito: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="0")

    # Session Tags: Multi-dimensional hierarchical or custom categorical tags
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False, server_default="[]")

    # Usage Analytics Summary (Updated by Server on session end/sync)
    total_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Share: NULL = not revoked (share link active if token valid), non-NULL = revoked at
    share_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Fingerprint of the currently active share token (written on create).
    share_token_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Fingerprints of share tokens that were revoked or replaced by a newer link
    # and must never become valid again. Monotonic append-only JSON list:
    # recreating a share for the same chat issues a fresh token but cannot
    # resurrect a link that was revoked or replaced.
    share_revoked_fingerprints: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    # Unix seconds at which the active share token expires. Persisted on create
    # so the GUI can rebuild and display the link deterministically (same payload
    # + expiry yields the same token) without ever storing the raw token.
    share_token_expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # True when the active share is password-protected. Password tokens cannot
    # be rebuilt (the password is never persisted), so the GUI shows a status
    # instead of a link rather than attempting a credential-less rebuild.
    share_token_protected: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Soft-delete: NULL = active, non-NULL = trashed at this timestamp
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    messages: Mapped[list["Message"]] = relationship(
        "Message", back_populates="chat", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (UniqueConstraint("channel_session_key", name="uq_chat_channel_session"),)


class Message(Base):
    """消息表"""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_chat_id_created_at", "chat_id", "created_at"),
        Index("ix_messages_sent_at", "sent_at"),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(255), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=False)
    sent_timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    extra_data: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)

    sibling_group_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="1")

    chat: Mapped["Chat"] = relationship("Chat", back_populates="messages")


# What a notice row says it is (NULL on every row a person or the agent wrote): the SQL twin of ``is_wakeup_notice``.
WAKEUP_NOTICE_KIND = func.json_extract(Message.extra_data, f"$.{WAKEUP_NOTICE_KEY}")
# Leaves out the system's notes about settled background tasks; among user rows, what remains is what a person typed.
NOT_WAKEUP_NOTICE = WAKEUP_NOTICE_KIND.is_(None)


class ConversationFork(Base):
    """对话分支表

    Direct Copy (非COW): O(1)查询性能，牺牲少量存储。
    child_chat_id 为主键：每个子会话唯一对应一个父会话。
    """

    __tablename__ = "conversation_forks"

    child_chat_id: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("chats.id", ondelete="CASCADE"),
        primary_key=True,
    )
    parent_chat_id: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("chats.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fork_checkpoint_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fork_message_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InterruptedTurnMarker(Base):
    """Write-ahead marker for crash auto-continue.

    Written before the agent stream starts, and cleared when the turn's stream ends or the user stops the turn.
    A surviving marker belongs to a turn that was cut off (a process crash, or a failure before its stream ran)
    and is resumed automatically on the next startup.
    """

    __tablename__ = "interrupted_turn_markers"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    chat_id: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("chats.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    action_mode: Mapped[str] = mapped_column(String(50), nullable=False, default="fast")
    agent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    serialized_params: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
