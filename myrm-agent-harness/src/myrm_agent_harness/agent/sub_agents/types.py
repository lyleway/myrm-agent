"""Subagent system types and enums.

Self-update note: when this file changes, update its INPUT/OUTPUT/POS comments.

[INPUT]
- utils.token_economics.tracker::TokenUsage (POS: Token usage tracking type for prompt/completion/total tokens)
- .hitl_tool_policy::HITL_TOOL_POLICY (POS: HITL tool registry SSOT for subagent blocking)
- core.security.tool_registry::PARENT_BOUND_WRITER_TOOLS (POS: writers over the running agent's own todo file, goal and kanban board)
- .handover::HandoffFinding, AgentHandoverState (POS: Subagent subsystem handover data contract)

[OUTPUT]
- CouncilOpinion: Single expert opinion from one council round.
- CouncilResult: Structured result from a council orchestration session.
- VerificationSummary: Structured adversarial verification outcome for a subagent.
- SubAgentStatus: Subagent lifecycle status enum.
- SubagentBudgetExceededError: Subagent budget overrun exception.
- CancellationStrategy: Cancellation strategy enum.
- MemoryIsolationPolicy: Memory isolation policy enum.
- DelegateRole: Runtime delegation role enum.
- ControlScope: Trusted control-scope enum.
- DelegationCapabilityManifest: Single source of subagent delegation tool capability policy.
- WorkspacePolicy: Workspace policy enum.
- SubAgentResult: Structured subagent execution result.
- HandoffFinding: Structured finding with supporting evidence and confidence level.
- AgentHandoverState: Structured subagent handover state.
- ProgressCalculator: Custom progress calculator protocol.
- ModelResolver: Model name resolver protocol.
- AgentFactory: Agent construction factory protocol.
- SubagentConfig: Declarative subagent configuration.
- SubagentCatalog: Subagent config resolution protocol.
- DELEGATION_CAPABILITY_MANIFEST: Default delegation capability policy.
- _SUBAGENT_DEFAULT_BLACKLIST: Leaf blocked tool set derived from the default capability manifest.

[POS]
Subagent subsystem core type definitions. Defines all subagent-related data types, enums, and protocols.

"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from myrm_agent_harness.agent.sub_agents._config_types import (
    AgentFactory as AgentFactory,
)
from myrm_agent_harness.agent.sub_agents._config_types import (
    ModelResolver as ModelResolver,
)
from myrm_agent_harness.agent.sub_agents._config_types import (
    ProgressCalculator as ProgressCalculator,
)
from myrm_agent_harness.agent.sub_agents._config_types import (
    SubagentCatalog as SubagentCatalog,
)
from myrm_agent_harness.agent.sub_agents._config_types import (
    SubagentConfig as SubagentConfig,
)
from myrm_agent_harness.agent.sub_agents.handover import (
    AgentHandoverState as AgentHandoverState,
)
from myrm_agent_harness.agent.sub_agents.handover import (
    HandoffFinding as HandoffFinding,
)
from myrm_agent_harness.agent.sub_agents.hitl_tool_policy import HITL_TOOL_POLICY
from myrm_agent_harness.core.security.tool_registry import PARENT_BOUND_WRITER_TOOLS
from myrm_agent_harness.utils.token_economics.tracker import TokenUsage

# ---------------------------------------------------------------------------
# Subagent Types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DelegationCapabilityManifest:
    """Subagent delegation capability policy shared by filtering and injection."""

    leaf_blocked_tools: frozenset[str]
    orchestrator_child_tools: tuple[str, ...]
    privileged_skill_tools: frozenset[str]

    @classmethod
    def default(cls) -> DelegationCapabilityManifest:
        orchestrator_child_tools = (
            "delegate_task_tool",
            "subagent_control_tool",
        )
        privileged_skill_tools = frozenset({"skill_manage_tool", "skill_market_tool"})
        legacy_delegation_tools = frozenset(
            {
                "spawn_subagent_tool",
                "batch_delegate_tasks_tool",
                "list_subagents_tool",
                "cancel_subagent_tool",
                "steer_subagent_tool",
            }
        )
        # Memory writers are bound to the parent's MemoryManager and the goal and kanban writers to the parent's
        # own goal and board; no isolation policy can rebind either. The todo writer writes the child's own list.
        persistent_side_effect_tools = (
            frozenset({"cron_manage_tool", "memory_save_tool", "memory_manage_tool"}) | PARENT_BOUND_WRITER_TOOLS
        )
        hitl_tools = HITL_TOOL_POLICY.subagent_blocked
        return cls(
            leaf_blocked_tools=frozenset(orchestrator_child_tools)
            | privileged_skill_tools
            | legacy_delegation_tools
            | persistent_side_effect_tools
            | hitl_tools,
            orchestrator_child_tools=orchestrator_child_tools,
            privileged_skill_tools=privileged_skill_tools,
        )


DELEGATION_CAPABILITY_MANIFEST = DelegationCapabilityManifest.default()
_SUBAGENT_DEFAULT_BLACKLIST: frozenset[str] = DELEGATION_CAPABILITY_MANIFEST.leaf_blocked_tools


class SubAgentStatus(StrEnum):
    """Subagent lifecycle status."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    CANCELLED_BY_BUDGET = "cancelled_by_budget"
    PENDING_APPROVAL = "pending_approval"
    YIELDED = "yielded"
    INTERRUPTED = "interrupted"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class CouncilOpinion:
    """A single expert's opinion from one round of a council session."""

    expert_id: str
    agent_type: str
    round_num: int
    content: str
    success: bool
    duration_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class CouncilResult:
    """Structured result from a council orchestration session.

    Captures consensus points, divergences, and the chair's synthesis
    across multiple rounds of independent analysis and cross-review.
    """

    success: bool
    synthesis: str
    consensus_points: tuple[str, ...] = ()
    divergences: tuple[str, ...] = ()
    action_items: tuple[str, ...] = ()
    opinions: tuple[CouncilOpinion, ...] = ()
    rounds_completed: int = 0
    total_duration_seconds: float = 0.0
    error: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "success": self.success,
            "synthesis": self.synthesis,
            "consensus_points": list(self.consensus_points),
            "divergences": list(self.divergences),
            "action_items": list(self.action_items),
            "rounds_completed": self.rounds_completed,
            "total_duration_seconds": round(self.total_duration_seconds, 3),
            "opinions": [
                {
                    "expert_id": o.expert_id,
                    "agent_type": o.agent_type,
                    "round_num": o.round_num,
                    "content": o.content,
                    "success": o.success,
                    "duration_seconds": round(o.duration_seconds, 3),
                }
                for o in self.opinions
            ],
            **({"error": self.error} if self.error else {}),
        }


@dataclass(frozen=True, slots=True)
class VerificationSummary:
    """Structured adversarial verification result for a subagent.

    Attached to a ``SubAgentResult`` when the worker output was independently
    verified by an adversarial verifier. Distinct from execution status: a
    completed subagent may still fail verification, and a failed worker never
    produces a summary.
    """

    passed: bool
    rounds: int
    max_rounds: int
    confidence: str
    summary: str = ""
    findings: tuple[dict[str, str], ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "rounds": self.rounds,
            "max_rounds": self.max_rounds,
            "confidence": self.confidence,
            "summary": self.summary,
            "findings": [dict(f) for f in self.findings],
        }


class SubagentBudgetExceededError(Exception):
    """Raised when a subagent exceeds its configured budget (tokens or USD)."""

    pass


class CancellationStrategy(StrEnum):
    """Subagent cancellation strategy.

    IMMEDIATE: Force immediate cancellation (default asyncio behavior)
    GRACEFUL: Wait for current tool call to complete before cancelling
    CHECKPOINT: Save intermediate state before cancelling (for resumable tasks)
    """

    IMMEDIATE = "immediate"
    GRACEFUL = "graceful"
    CHECKPOINT = "checkpoint"


class MemoryIsolationPolicy(StrEnum):
    """Subagent memory isolation policy."""

    EPHEMERAL_SESSION = "ephemeral_session"
    READ_ONLY_GLOBAL = "read_only_global"
    COLLABORATIVE_SESSION = "collaborative_session"


class DelegateRole(StrEnum):
    """Runtime delegation role requested by the delegating agent."""

    LEAF = "leaf"
    ORCHESTRATOR = "orchestrator"


class ControlScope(StrEnum):
    """Maximum control scope allowed by trusted configuration."""

    ORCHESTRATOR = "orchestrator"
    LEAF = "leaf"


class WorkspacePolicy(StrEnum):
    """A child runs on its parent's executor, so it writes the parent's one workspace (INHERIT) or only reads it."""

    INHERIT = "inherit"
    READ_ONLY_SANDBOX = "read_only_sandbox"


@dataclass
class SubAgentResult:
    """Structured subagent execution result."""

    success: bool
    task_id: str
    agent_type: str
    result: str = ""
    error: str = ""
    token_usage: TokenUsage | None = None
    duration_seconds: float = 0.0
    completed_at: float = 0.0
    status: SubAgentStatus = SubAgentStatus.COMPLETED
    trace_id: str = ""
    checkpoint_data: dict[str, object] | None = None
    """Checkpointer thread (``{"thread_id": task_id}``) of a subagent that yielded for Swarm Fission"""
    payload: dict[str, object] | None = None
    """Interrupt payload if status is PENDING_APPROVAL"""
    handover_state: AgentHandoverState | None = None
    """Structured handover state generated by the agent upon completion."""
    accumulated_duration_seconds: float | None = None
    """Total runtime across interruptions (previous + current duration)."""
    still_running: bool = False
    """True when a wait timeout fired but the agent continues in background."""
    verification: VerificationSummary | None = None
    """Independent adversarial verification outcome, when the worker was verified."""
    internal: bool = False
    """True for framework-internal subagents (verification workers/verifiers).

    Internal nodes are hidden from user-facing subagent trees (REST list,
    SSE events) so business tasks stay the only visible delegation units.
    """

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "success": self.success,
            "task_id": self.task_id,
            "agent_type": self.agent_type,
            "result": self.result,
            "status": self.status.value,
            "duration_seconds": round(self.duration_seconds, 3),
        }
        if self.internal:
            data["internal"] = True
        if not self.still_running:
            data["completed_at"] = self.completed_at
        if self.trace_id:
            data["trace_id"] = self.trace_id
        if self.error:
            data["error"] = self.error
        if self.token_usage:
            data["token_usage"] = self.token_usage.to_dict()
        if self.payload:
            data["payload"] = self.payload
        if self.checkpoint_data:
            data["checkpoint_data"] = self.checkpoint_data
        if self.handover_state:
            data["handover_state"] = self.handover_state.to_dict()
        if self.accumulated_duration_seconds is not None:
            data["accumulated_duration_seconds"] = round(self.accumulated_duration_seconds, 3)
        if self.still_running:
            data["still_running"] = True
        if self.verification:
            data["verification"] = self.verification.to_dict()
        return data
