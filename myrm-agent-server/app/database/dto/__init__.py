"""Data transfer objects.

[INPUT]
- .literals / .message / .chat / .chat_worktree / .pagination / .agent / .agent_config (POS: DTO modules)

[OUTPUT]
- every DTO, Literal alias, TypeVar and normalize_workspace_policy, re-exported.

[POS]
Aggregate exit of the DTO package; `app.database.dto` keeps its import path for 120 modules.
"""

from __future__ import annotations

from .agent import (
    AgentBase,
    AgentCreate,
    AgentListItem,
    AgentProfileSnapshotItem,
    AgentResponse,
    AgentUpdate,
)
from .agent_config import (
    AgentMemoryPolicyConfig,
    AgentSessionPolicyConfig,
    CommandBindingConfig,
    ModelSelection,
    SkillConfig,
    ToolGatewayConfigDTO,
)
from .chat import (
    ChatBase,
    ChatCreate,
    ChatDetail,
    ChatDetailData,
    ChatDTO,
    ChatListItem,
    GenerateTitleRequest,
    TurnOutlineItem,
    UpdateSummaryRequest,
    UpdateTitleRequest,
    _TitleModelConfig,
)
from .chat_worktree import ChatWorktreeDTO
from .literals import (
    AgentTypeLiteral,
    MemoryDecayProfileLiteral,
    MemoryExtractionPresetLiteral,
    PromptModeLiteral,
    SecurityPresetLiteral,
    SessionResetModeLiteral,
    WorkspacePolicyLiteral,
    normalize_workspace_policy,
)
from .message import (
    CursorPage,
    MessageBase,
    MessageCreate,
    MessageDTO,
    MessageResponse,
)
from .pagination import (
    PaginatedResponse,
    PaginationMeta,
    PaginationParams,
    T,
)

__all__ = [
    "MemoryDecayProfileLiteral",
    "MemoryExtractionPresetLiteral",
    "PromptModeLiteral",
    "SecurityPresetLiteral",
    "WorkspacePolicyLiteral",
    "normalize_workspace_policy",
    "AgentTypeLiteral",
    "T",
    "MessageBase",
    "MessageDTO",
    "ChatDTO",
    "ChatWorktreeDTO",
    "MessageCreate",
    "MessageResponse",
    "ChatBase",
    "ChatCreate",
    "_TitleModelConfig",
    "GenerateTitleRequest",
    "ChatListItem",
    "ChatDetail",
    "UpdateSummaryRequest",
    "TurnOutlineItem",
    "ChatDetailData",
    "CursorPage",
    "UpdateTitleRequest",
    "PaginationParams",
    "PaginationMeta",
    "PaginatedResponse",
    "ModelSelection",
    "AgentMemoryPolicyConfig",
    "SessionResetModeLiteral",
    "AgentSessionPolicyConfig",
    "SkillConfig",
    "CommandBindingConfig",
    "ToolGatewayConfigDTO",
    "AgentBase",
    "AgentCreate",
    "AgentUpdate",
    "AgentResponse",
    "AgentProfileSnapshotItem",
    "AgentListItem",
]
