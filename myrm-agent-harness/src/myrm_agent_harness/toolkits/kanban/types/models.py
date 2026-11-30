"""[INPUT]
- .enums::TaskStatus / BlockKind / TaskPriority (POS: 看板枚举)
- .enums::_ACTIVE_STATUSES / _TERMINAL_STATUSES / _PRIORITY_ORDER (POS: 派生状态集合)
- （标准库 dataclasses / datetime / typing）

[OUTPUT]
- 任务、看板、依赖边与附件的数据模型；ExternalPermissionMode 外部 Agent 无人询问时的放行档位

[POS]
`kanban/types/` 的值对象层；字段即持久化与 API 契约。任务被认领、执行、留痕产生的记录在 `records.py`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from .enums import (
    _ACTIVE_STATUSES,
    _PRIORITY_ORDER,
    _TERMINAL_STATUSES,
    BlockKind,
    TaskPriority,
    TaskStatus,
)

# How much an external agent may do without asking the person first. The host gives each value its meaning.
ExternalPermissionMode = Literal["safe", "allow_all"]


@dataclass(frozen=True, slots=True)
class TaskAttachment:
    """Immutable file attachment associated with a kanban task.

    ``content_ref`` is a polymorphic reference supporting:
      - HTTP URL: ``https://host/files/abc``  (sandbox-local access)
      - Vault pointer: ``vault://<uuid>``     (zero-copy large files)
      - Inline data: ``data:image/png;base64,...`` (small previews)
    """

    file_id: str
    filename: str
    mime_type: str
    size_bytes: int
    content_ref: str

    def to_dict(self) -> dict[str, object]:
        return {
            "file_id": self.file_id,
            "filename": self.filename,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "content_ref": self.content_ref,
        }


@dataclass(frozen=True, slots=True)
class BoardSettings:
    """Tunable knobs for a KanbanBoard.

    Defaults are conservative — suitable for a personal single-machine setup.

    Specifier knobs:
        specify_max_tokens: hard ceiling on completion tokens for the
            triage→spec LLM call (prevents runaway spend on a single task).
            Default 6000.
        auto_specify_on_create: when True, tasks created with
            ``initial_status=TRIAGE`` are scheduled for an immediate Specifier
            pass without explicit user action. Off by default to keep token
            spend predictable and let users batch-review previews.
    """

    max_concurrent_tasks: int = 3
    heartbeat_interval_seconds: int = 30
    zombie_timeout_seconds: int = 120
    max_retries_per_task: int = 3
    auto_block_after_consecutive_failures: int = 5
    specify_max_tokens: int = 6000
    auto_specify_on_create: bool = False
    default_workdir: str | None = None
    block_recurrence_limit: int = 2


@dataclass
class KanbanBoard:
    """Top-level grouping entity for kanban tasks."""

    board_id: str
    name: str
    description: str = ""
    settings: BoardSettings = field(default_factory=BoardSettings)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, object]:
        return {
            "board_id": self.board_id,
            "name": self.name,
            "description": self.description,
            "settings": {
                "max_concurrent_tasks": self.settings.max_concurrent_tasks,
                "heartbeat_interval_seconds": self.settings.heartbeat_interval_seconds,
                "zombie_timeout_seconds": self.settings.zombie_timeout_seconds,
                "max_retries_per_task": self.settings.max_retries_per_task,
                "auto_block_after_consecutive_failures": self.settings.auto_block_after_consecutive_failures,
                "specify_max_tokens": self.settings.specify_max_tokens,
                "auto_specify_on_create": self.settings.auto_specify_on_create,
                "default_workdir": self.settings.default_workdir,
                "block_recurrence_limit": self.settings.block_recurrence_limit,
            },
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class KanbanTask:
    """Unit of work on a board."""

    task_id: str
    board_id: str
    title: str
    description: str = ""
    status: TaskStatus = TaskStatus.BACKLOG
    priority: TaskPriority = TaskPriority.NORMAL

    # Agent binding — allows different tasks to use different agent profiles
    agent_id: str | None = None

    # Model override — per-task LLM model; overrides the agent profile default.
    # Optional — when None, the task inherits the resolved profile model.
    model_override: str | None = None

    # External agent — name of the agent runtime the host registered under that name; when set, the host runs the task
    # there instead of on its own worker (so ``agent_id`` and ``model_override`` do not apply). The host gives the name
    # its meaning; the harness only carries it.
    external_agent: str | None = None
    # What that agent may do without asking, fixed by the person for this very task: a task made for another purpose
    # (a sub-task, a race lane, one the model wrote) starts at ``safe``. Meaningful only while ``external_agent`` is set;
    # the host decides what each mode lets the agent do, the harness only carries it.
    external_permission_mode: ExternalPermissionMode = "safe"

    # Hierarchy — simple parent-child, no complex DAG
    parent_task_id: str | None = None

    # Workspace isolation — per-task git worktree for parallel coding tasks
    workspace_path: str | None = None
    branch: str | None = None
    # Further repositories the task spans besides ``workspace_path``. The host decides what a repository is and how the
    # task works in each; the harness only carries the list.
    extra_repos: list[str] = field(default_factory=list)

    # Goal loop — autonomous multi-turn execution until objective is met
    goal_mode: bool = False
    goal_max_turns: int | None = None

    # Human approval gate — when True, a successfully verified task lands in
    # IN_REVIEW and waits for an operator approve/reject before completion.
    require_approval: bool = False

    # Execution tracking
    max_runtime_seconds: int | None = None
    extra_skill_ids: list[str] = field(default_factory=list)
    retry_count: int = 0
    max_retries: int = 3
    consecutive_failures: int = 0
    block_cycle_count: int = 0
    last_heartbeat_at: datetime | None = None
    progress_note: str | None = None
    blocked_reason: str | None = None
    block_kind: BlockKind | None = None
    scheduled_until: datetime | None = None
    result: str = ""
    error: str = ""

    # Attachments — images/documents for multimodal task context
    attachments: list[TaskAttachment] = field(default_factory=list)

    # Metadata
    metadata: dict[str, object] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    @property
    def is_active(self) -> bool:
        return self.status in _ACTIVE_STATUSES

    @property
    def is_retriable(self) -> bool:
        return self.retry_count < self.max_retries

    @property
    def priority_order(self) -> int:
        return _PRIORITY_ORDER.get(self.priority, 2)

    def set_external_agent(self, name: str | None) -> None:
        """Hand the task to another external agent, or back to the host's own worker with ``None``.

        What the person allowed one agent to do unasked is not allowed to another, so a different agent starts
        at ``safe``; naming the agent the task already has changes nothing.
        """
        if name != self.external_agent:
            self.external_agent = name
            self.external_permission_mode = "safe"

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "task_id": self.task_id,
            "board_id": self.board_id,
            "title": self.title,
            "description": self.description,
            "status": self.status.value,
            "priority": self.priority.value,
            "agent_id": self.agent_id,
            "model_override": self.model_override,
            "external_agent": self.external_agent,
            "external_permission_mode": self.external_permission_mode,
            "parent_task_id": self.parent_task_id,
            "workspace_path": self.workspace_path,
            "branch": self.branch,
            "extra_repos": self.extra_repos,
            "goal_mode": self.goal_mode,
            "goal_max_turns": self.goal_max_turns,
            "require_approval": self.require_approval,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "consecutive_failures": self.consecutive_failures,
            "block_cycle_count": self.block_cycle_count,
            "max_runtime_seconds": self.max_runtime_seconds,
            "extra_skill_ids": self.extra_skill_ids,
            "blocked_reason": self.blocked_reason,
            "block_kind": self.block_kind.value if self.block_kind else None,
            "scheduled_until": (self.scheduled_until.isoformat() if self.scheduled_until else None),
            "result": self.result,
            "error": self.error,
            "attachments": [a.to_dict() for a in self.attachments],
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "completed_at": (self.completed_at.isoformat() if self.completed_at else None),
        }
        if self.last_heartbeat_at:
            data["last_heartbeat_at"] = self.last_heartbeat_at.isoformat()
        if self.progress_note:
            data["progress_note"] = self.progress_note
        return data


@dataclass(frozen=True, slots=True)
class TaskEdge:
    """Directed dependency edge: child depends on parent.

    Forms a DAG — cycles are rejected at insertion time via DFS.
    """

    parent_task_id: str
    child_task_id: str

    def to_dict(self) -> dict[str, str]:
        return {
            "parent_task_id": self.parent_task_id,
            "child_task_id": self.child_task_id,
        }
