/**
 * [INPUT]
 * ./part1::AgentEventType, BaseAgentEvent (POS: SSE 事件类型前半段)
 * ../contextMetrics::ContextBudget (POS: 成本与上下文预算指标类型)
 *
 * [OUTPUT]
 * Goal/Subagent/Privacy/RateLimit 等 SSE 事件接口。
 *
 * [POS]
 * SSE 事件类型中段。
 */

import { AgentEventType } from './part1';
import type { BaseAgentEvent, ErrorKind } from './part1';
import type { CompletionStatus } from '../toolApproval';
import type { ProgressItem } from '../progress';
import type { TokenEconomicsSnapshot, TokenUsage } from '../tokens';
import type { ContextBudget, CostStatus } from '../contextMetrics';

export interface MemoryBriefData {
  snapshot_id: string;
  generated_at_ms: number;
  namespaces: string[];
  is_cold_start: boolean;
  stable: {
    working_state: boolean;
    profile_count: number;
    instruction_count: number;
    rule_count: number;
  };
}

export interface MemoryBriefStatus {
  state: 'ready' | 'skipped';
  reason?: 'timeout' | 'error';
  source?: 'preflight' | 'runtime_fallback';
  injection?: MemoryBriefInjectionStatus;
  /** Active same-chat preference overrides applied on the user-message tail (server SSOT). */
  session_ephemeral_delta_count?: number;
}

export interface MemoryBriefInjectionStatus {
  state: 'applied' | 'not_applied';
  source?: 'snapshot' | 'fallback';
  reason?:
    | 'missing_context'
    | 'not_injected'
    | 'recall_mode_tools'
    | 'load_error'
    | 'load_timeout'
    | 'static_error'
    | 'invalid_static_payload'
    | 'empty_context'
    | 'already_present';
}

export interface MemoryBriefStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.MEMORY_BRIEF;
  data: MemoryBriefData;
}

export interface GoalBudgetPayload {
  max_tokens?: number;
  max_usd?: number;
  max_time_seconds?: number;
  max_turns?: number;
  convergence_window?: number;
  loop_on_pause?: boolean;
  max_loop_restarts?: number;
}

export interface GoalStatusPayload {
  goal_id: string;
  objective: string;
  ui_summary?: string;
  status: import('@/components/features/chat-window/goals/goalStatusTypes').GoalStatus;
  tokens_used: number;
  time_used_seconds: number;
  cost_usd?: number;
  turns_used?: number;
  no_progress_streak?: number;
  loop_restarts?: number;
  budget?: GoalBudgetPayload;
  verdict?: string;
  reason?: string;
  wait_reason?: string;
  should_continue?: boolean;
  constraints?: string[];
  acceptance_criteria?: { type: string; command?: string; criteria?: string }[];
  checkpoint_mode?: string;
  subgoals?: import('@/components/features/chat-window/goals/goalStatusTypes').GoalSubgoal[];
  deliverables?: { id: string; filename: string }[];
  metadata?: {
    execution_summary?: {
      files_modified: string[];
      verifications: { cmd: string; passed: boolean }[];
      browser_checks: number;
      total_tokens: number;
      total_cost_usd: number;
      execution_duration_s: number;
      turns_used: number;
    };
    acceptance_results?: {
      label: string;
      passed: boolean;
      duration_ms: number;
      reason?: string;
      error_logs?: string;
    }[];
    acceptance_history?: {
      timestamp: string;
      results: {
        label: string;
        passed: boolean;
        duration_ms: number;
        reason?: string;
        error_logs?: string;
      }[];
    }[];
    [key: string]: unknown;
  };
}

export interface MessageEndStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.MESSAGE_END;
  usage?: TokenUsage;
  token_economics?: TokenEconomicsSnapshot;
  cost_usd?: number;
  cost_status?: CostStatus;
  completion_status?: CompletionStatus;
  model?: string;
  stream_ttft_ms?: number;
  wu_consumed?: number;
  context_budget?: ContextBudget;
  citations?: string[];
  memoryBudget?: {
    used: number;
    total: number;
    rulesConfigured?: number;
    rulesInjected?: number;
    rulesTruncated?: boolean;
  };
  memory_brief_snapshot_id?: string;
  memory_brief_status?: MemoryBriefStatus;
  goal_status?: GoalStatusPayload;
  consensus_meta?: {
    models_used: number;
    models_succeeded: number;
    aggregator_model: string;
    elapsed_seconds: number;
  };
  execution_lane?: string;
  wiki_confidence_score?: number;
  wiki_source_count?: number;
}

export interface ReasoningStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.REASONING;
  data: string;
}

export interface StatusStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.STATUS;
  step_key: string;
  data?: Record<string, unknown>;
  metadata?: Record<string, unknown>;
  items?: ProgressItem['items'];
  status?: ProgressItem['status'];
  attempt?: number;
  tokens_saved?: number;
  freed_tokens?: number;
  request_tokens?: number;
  strategy?: string;
  terminal_code?: string;
  stripped_count?: number;
  tool_name?: string | null;
  error_kind?: ErrorKind;
  fallback_model?: string;
  snapshot_path?: string;
  restart?: boolean;
}

export interface CaptchaStreamEvent extends BaseAgentEvent {
  type:
    | typeof AgentEventType.CAPTCHA_DETECTED
    | typeof AgentEventType.CAPTCHA_RESOLVED
    | typeof AgentEventType.CAPTCHA_TIMEOUT;
  data?: {
    reason?: string;
    captcha_type?: string;
  };
}

export interface ModelFailoverStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.MODEL_FAILOVER;
  data?: {
    fromModel?: string;
    toModel?: string;
    reason?: string;
    errorMessage?: string;
    cooldownMs?: number;
    attemptCount?: number;
    availableCandidates?: string[];
    scenario?: string;
  };
}

export interface ModelRecoveryStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.MODEL_RECOVERY;
  data?: {
    model?: string;
    downtimeMs?: number;
    probeCount?: number;
    wasInCooldown?: boolean;
  };
}

export interface RoutingDecisionStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.ROUTING_DECISION;
  data: {
    tier?: string;
  };
  metadata?: Record<string, unknown>;
}

export interface ToolSnapshotItem {
  name: string;
  summary: string;
  description: string;
  source: string;
  provider: string | null;
  layer: string;
  parameters_schema: Record<string, unknown> | null;
  builtin_tool_id?: string | null;
}

export type SubagentMetadataValue =
  string | number | boolean | null | SubagentMetadataValue[] | { [key: string]: SubagentMetadataValue };

export interface ToolsSnapshotStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.TOOLS_SNAPSHOT;
  data: ToolSnapshotItem[];
}

export type SensitivityLevel = 's1' | 's2' | 's3';

export interface PrivacyLevelStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.PRIVACY_LEVEL;
  data: {
    current_turn_level: SensitivityLevel;
    highest_level: SensitivityLevel;
    action?: string;
  };
}

export interface PrivacyRouteStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.PRIVACY_ROUTE;
  data: {
    route?: string;
    level?: string;
  };
}

export interface SubagentStartStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SUBAGENT_START;
  data: {
    task_id: string;
    parent_task_id?: string;
    agent_type: string;
    description: string;
    role?: string;
    control_scope?: string;
    budget?: Record<string, SubagentMetadataValue>;
    effective_model?: string;
  };
}

export interface SubagentProgressStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SUBAGENT_PROGRESS;
  data: {
    task_id?: string;
    agent_type?: string;
    agent_instance?: string;
    message?: string;
    progress?: number;
    current_tokens?: number;
    token_usage?: TokenUsage;
    budget_tokens?: number;
    tool_count?: number;
    is_estimated?: boolean;
    current_step?: string;
    eta_seconds?: number;
    eta_readable?: string;
  };
}

export interface SubagentLogStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SUBAGENT_LOG;
  data: {
    task_id?: string;
    agent_type?: string;
    agent_instance?: string;
    level?: string;
    message?: string;
    tool_name?: string | null;
    duration_ms?: number;
    error?: string;
    cancel_reason?: string;
    timeout_seconds?: number;
    attempt?: number;
    max_attempts?: number;
    elapsed_ms?: number;
    backoff_seconds?: number;
    reason?: string;
    reasoning_content?: string;
    step_key?: string;
  };
}

export interface SubagentCompletionStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SUBAGENT_COMPLETION;
  data: string;
}

export interface SubagentStaleStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.SUBAGENT_STALE;
  data?: {
    task_id?: string;
    agent_type?: string;
    stale_duration_seconds?: number;
    wasted_tokens?: number;
  };
}

export interface VerificationVerdictStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.VERIFICATION_VERDICT;
  data: {
    passed: boolean;
    summary: string;
    confidence: string;
    round: number;
    max_rounds: number;
    worker_type: string;
    has_workspace_diff: boolean;
    findings: Array<{ severity: string; description: string }>;
  };
}

export interface CouncilPhaseStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.COUNCIL_PHASE;
  data: {
    phase: 'independent' | 'cross_review' | 'synthesis';
    round: number;
    max_rounds: number;
    expert_count: number;
    detail?: string;
  };
}

export interface IterationLimitReachedStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.ITERATION_LIMIT_REACHED;
  data?: {
    rounds_used?: number;
    round_budget?: number;
  };
}

export interface ContextOverflowResetStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.CONTEXT_OVERFLOW_RESET;
  terminal_code?: string;
  data?: {
    chat_id?: string;
  };
}

/** What the server states about the `@` references of a turn; the client words each code (`chat.fileMention.warning.*`). */
export type ContextReferenceWarningCode = 'reference_limit' | 'workspace_unavailable' | 'injection_over_budget';

export interface ContextReferenceWarningStreamEvent extends BaseAgentEvent {
  type: typeof AgentEventType.CONTEXT_REFERENCE_WARNING;
  data: {
    code: ContextReferenceWarningCode;
    /** The numbers behind the code, named as the `{placeholders}` of its message. */
    params: Record<string, number>;
  };
}

export interface GoalStatusStreamEvent {
  type: typeof AgentEventType.GOAL_STATUS;
  messageId?: string;
  data: GoalStatusPayload;
}

export type { CatchupSnapshotStreamEvent } from './part2Catchup';
