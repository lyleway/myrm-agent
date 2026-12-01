/**
 * [INPUT]
 * ../artifacts::Artifact (POS: 聊天工件契约)
 * ../sources::Source (POS: 消息引用来源与 citation 契约)
 * ../tokens::TokenUsage (POS: Token 用量与经济学快照)
 *
 * [OUTPUT]
 * AgentEventType, BaseAgentEvent, 核心 SSE 事件接口（消息/工具前半）。
 *
 * [POS]
 * SSE 事件类型前半段；与后端 AgentEventType 对齐。等人答复的事件（审批、澄清）在 part1Approval.ts。
 */

import type { Artifact } from '../artifacts';
import type { RecoveryAction } from '../progress';
import type { Source } from '../sources';
import type { TokenUsage } from '../tokens';
// ---------------------------------------------------------------------------
// SSE 事件类型系统（与后端 AgentEventType StrEnum 对齐）
// ---------------------------------------------------------------------------

export const AgentEventType = {
  ERROR: 'error',
  AGENT_CANCELLED: 'agent_cancelled',
  TASKS_STEPS: 'tasks_steps',
  PLAN_UPDATE: 'plan_update',
  TOOL_HEARTBEAT: 'tool_heartbeat',
  SOURCES: 'sources',
  MESSAGE: 'message',
  MESSAGE_END: 'message_end',
  ARTIFACTS: 'artifacts',
  ARTIFACT_FOCUS: 'artifact_focus',
  ARTIFACT_CONTENT: 'artifact_content',
  UI_UPDATE: 'ui_update',
  TOOL_START: 'tool_start',
  TOOL_END: 'tool_end',
  TOOL_FAILURE: 'tool_failure',
  TOOL_STDOUT_CHUNK: 'tool_stdout_chunk',
  TOOL_EVICTED_REF: 'tool_evicted_ref',
  TOOL_CANCELLED: 'tool_cancelled',
  TOKEN_USAGE: 'token_usage',
  TOOL_APPROVAL_REQUEST: 'tool_approval_request',
  APPROVAL_REQUIRED: 'approval_required',
  CLARIFICATION_REQUIRED: 'clarification_required',
  GOAL_STATUS: 'goal_status',
  RATE_LIMIT_UPDATED: 'rate_limit_updated',
  RATE_LIMIT_WARNING: 'rate_limit_warning',
  RATE_LIMIT_THROTTLED: 'rate_limit_throttled',
  CATCHUP_SNAPSHOT: 'catchup_snapshot',
  MEMORY_BRIEF: 'memory_brief',
  REASONING: 'reasoning',
  STATUS: 'status',
  TOOLS_SNAPSHOT: 'tools_snapshot',
  ROUTING_DECISION: 'routing_decision',
  PRIVACY_LEVEL: 'privacy_level',
  PRIVACY_ROUTE: 'privacy_route',
  SUBAGENT_START: 'subagent_start',
  SUBAGENT_PROGRESS: 'subagent_progress',
  SUBAGENT_LOG: 'subagent_log',
  SUBAGENT_COMPLETION: 'subagent_completion',
  SUBAGENT_STALE: 'subagent_stale',
  FILE_DIFF: 'file_diff',
  ITERATION_LIMIT_REACHED: 'iteration_limit_reached',
  CONTEXT_OVERFLOW_RESET: 'context_overflow_reset',
  STEERING: 'steering',
  STEERING_UNREAD: 'steering_unread',
  REDIRECTED: 'redirected',
  CONTEXT_REFERENCE_WARNING: 'context_reference_warning',
  CAPTCHA_DETECTED: 'captcha_detected',
  CAPTCHA_RESOLVED: 'captcha_resolved',
  CAPTCHA_TIMEOUT: 'captcha_timeout',
  MODEL_FAILOVER: 'model_failover',
  MODEL_RECOVERY: 'model_recovery',
  FILE_MUTATION_FAILED: 'file_mutation_failed',
  TOOL_IMAGE_OUTPUT: 'tool_image_output',
  BROWSER_VIEW_UPDATE: 'browser_view_update',
  DESKTOP_VIEW_UPDATE: 'desktop_view_update',
  DESKTOP_CONTROL_APPROVAL_REQUEST: 'desktop_control_approval_request',
  DESKTOP_ENVELOPE_PROGRESS: 'desktop_envelope_progress',
  PTC_NOTIFY: 'ptc_notify',
  FISSION_TOPOLOGY: 'fission_topology',
  BROWSER_TAKEOVER_REQUESTED: 'browser_takeover_requested',
  BROWSER_TAKEOVER_COMPLETED: 'browser_takeover_completed',
  SESSION_RECORDING: 'session_recording',
  RISK_BLOCKED: 'risk_blocked',
  VERIFICATION_VERDICT: 'verification_verdict',
  COUNCIL_PHASE: 'council_phase',
  CAPABILITY_GAP: 'capability_gap',
  SKILL_GAP: 'skill_gap',
  PHASE_TRANSITION: 'phase_transition',
  // Frames the server's stream layer emits itself, outside the harness event enum.
  PROGRESS: 'progress',
  PRIVACY_LADDER_BLOCKED: 'privacy_ladder_blocked',
  MISSING_SEMANTICS_BLOCKED: 'missing_semantics_blocked',
} as const;

export interface BaseAgentEvent {
  messageId: string;
}

export type ErrorKind =
  | 'context_overflow'
  | 'rate_limit'
  | 'overloaded'
  | 'billing'
  | 'timeout'
  | 'auth'
  | 'session_expired'
  | 'model_not_found'
  | 'format_error'
  | 'safety_block'
  | 'response_format_error'
  | 'concurrency_limit'
  | 'wake_turn_failed'
  | 'unknown';

export interface DiagnosticResult {
  error_type: string;
  user_message: string;
  resolution_steps: string[];
  locale: string;
}

export interface ErrorStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.ERROR;
  error?: string;
  data?: string;
  metadata?: Record<string, unknown>;
  error_kind?: ErrorKind;
  /** Provider-stated wait; already worded in the diagnostic message. */
  cooldown_remaining_ms?: number;
  recovery_actions?: RecoveryAction[];
  default_hint?: string;
  diagnostic_result?: DiagnosticResult;
  /** Deterministic fault-side attribution (harness FaultSide token). */
  fault_side?: string;
}

export interface RateLimitUpdatedStreamEvent {
  type: 'rate_limit_updated';
  messageId?: string;
}

export interface RateLimitWarningStreamEvent {
  type: 'rate_limit_warning';
  messageId?: string;
  data: {
    provider: string;
    model: string;
    usage_pct: number;
  };
}

export interface RateLimitThrottledStreamEvent {
  type: 'rate_limit_throttled';
  messageId?: string;
  data: {
    wait_seconds: number;
  };
}

export interface AgentCancelledStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.AGENT_CANCELLED;
  /** The server's own event carries `{ reason }`; the harness's `cancelled` event (aliased to this type) carries text. */
  data?: { reason?: string } | string;
}

export interface TasksStepsStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TASKS_STEPS;
  step_key: string;
  parent_step_key?: string;
  tool_name?: string;
  tool_call_id?: string;
  agent_instance?: string;
  display_name?: string;
  theme_color?: string;
  data: Array<{ text: string }>;
  count?: number;
  status?: string;
  error?: string;
  error_category?: string;
  error_hint?: string;
  recovery_actions?: RecoveryAction[];
  /** Deterministic fault-side attribution (harness FaultSide token). */
  fault_side?: string;
  progress_percent?: number;
  completed_count?: number;
  failed_count?: number;
  partial_success?: boolean;
  duration_ms?: number;
  metadata?: Record<string, unknown>;
  skill_mutation_batch_id?: string;
}

/** The whole plan after a todo_write. A signal to re-read the plan the server serves, not state to apply. */
export interface PlanUpdateStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.PLAN_UPDATE;
  data: {
    goal: string | null;
    revision: number;
    todos: Array<{ id: string; content: string; status: string }>;
  };
}

export interface ToolHeartbeatStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_HEARTBEAT;
  step_key: string;
  tool_name: string;
  tool_call_id: string;
  elapsed_ms: number;
}

export interface SourcesStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SOURCES;
  data: Source[];
}

export interface SteeringStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.STEERING;
  data?: { count?: number; messages?: string[] } | string;
}

/** The turn ended without reading these instructions: they go back to the sender's follow-up queue. */
export interface SteeringUnreadStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.STEERING_UNREAD;
  data?: { count?: number; messages?: string[] };
}

export interface RedirectedStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.REDIRECTED;
  data?: string;
}

export interface ArtifactFocusStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.ARTIFACT_FOCUS;
  data?: {
    short_file_id?: string;
    path?: string;
  };
}

export interface RiskBlockedStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.RISK_BLOCKED;
  data?: {
    rules?: Array<{ rule_id: string; display_name: string; severity: string }>;
  };
}

export interface SessionRecordingStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SESSION_RECORDING;
  data?: {
    filename?: string;
    preview_url?: string;
    content_type?: string;
  };
}

export interface ToolStartStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_START;
  /** LLM 工具调用检测路径不携带 tool_name，预执行钩子路径必带，故为可选。 */
  tool_name?: string;
}

export interface ToolEndStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_END;
  tool_name: string;
  /** MCP 工具视图事件（mcp/agent.py）不含 duration_ms，普通工具事件才携带，故为可选。 */
  duration_ms?: number;
  /** MCP Apps（ext-apps）视图元数据，仅 MCP 工具视图事件携带。 */
  mcp_app?: {
    resource_uri: string;
    server_name?: string;
    structured_content?: Record<string, unknown>;
    /** 产生该视图的会话所用凭据的归属方；资源读取需原样回传，仅归属方自己的连接才会响应。 */
    credential_owner?: string;
  };
  result?: unknown;
  cited_memory_ids?: string[];
  cited_memory_refs?: unknown[];
  /** 记忆检索 trace（内存召回工具事件携带，服务端 stream_collector 透传）。 */
  memory_retrieval_trace?: {
    degraded?: boolean;
    id?: string;
  };
  /** skill_manage 批次提交事件携带的撤销批次 id（服务端 ServerSkillManageBatchHook 广播；步骤仅含调用参数，不含结果）。 */
  skill_mutation_batch_id?: string;
}

export interface ToolFailureStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_FAILURE;
  tool_name: string;
  /** 与后端 ToolCallEventData.duration_ms 可选契约对齐，防御未来缺省。 */
  duration_ms?: number;
  error: string;
  /** Deterministic fault-side attribution (harness FaultSide token). */
  fault_side?: string;
}

export interface ToolStdoutChunkStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_STDOUT_CHUNK;
  data: string;
}

export interface ToolCancelledStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_CANCELLED;
  tool_name: string;
  /** 与后端 ToolCallEventData.duration_ms 可选契约对齐，防御未来缺省。 */
  duration_ms?: number;
  error: string;
  cancel_reason?: string; // "user_cancelled" | "timeout" | "session_ended" | "unknown"
}

export interface TokenUsageStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOKEN_USAGE;
  data: { usage: TokenUsage };
}

export interface MessageStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.MESSAGE;
  data: string;
  metadata?: Record<string, unknown>;
}

export interface ArtifactsStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.ARTIFACTS;
  data: Artifact[];
}

export interface ArtifactContentStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.ARTIFACT_CONTENT;
  subtype: 'start' | 'chunk' | 'complete' | 'end';
  artifactId?: string;
  content?: string;
  filename?: string;
  artifactType?: string;
  language?: string;
  artifact?: Artifact;
}

export interface UIUpdateStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.UI_UPDATE;
  subtype: string;
  data: unknown;
}

export interface ToolEvictedRefStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOL_EVICTED_REF;
  data: unknown;
}

export interface CapabilityGapStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.CAPABILITY_GAP;
  data?: {
    tool_id?: string;
    tool_group?: string;
  };
}

export interface SkillGapStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SKILL_GAP;
  data?: {
    skill_id?: string;
  };
}

export interface PhaseTransitionPayload {
  phase: 'planning' | 'executing' | 'verifying' | 'completed' | string;
  phase_index: number;
  active_lane: 'user' | 'agent' | 'skills' | 'llm' | 'mcp' | 'sandbox' | string;
  node_id: number;
  node_label: string;
  duration_ms?: number;
}

export interface PhaseTransitionStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.PHASE_TRANSITION;
  data: PhaseTransitionPayload;
}
