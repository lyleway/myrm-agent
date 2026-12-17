/**
 * [INPUT]
 * - lib/api::apiRequest (POS: 前端 API 接入层。统一封装请求基址、超时、错误归一化、存储 URL 拼接以及安全拦截（全局强登出），避免脏配置污染请求链路。)
 * - services/contextHealth::ContextHealth (POS: Statistics context-health DTO layer. Defines compaction, pruning/archive restore, adaptive backoff, and prompt-cache health contracts for Session Analytics UI.)
 *
 * [OUTPUT]
 * - getUsageStatistics: retrieves global usage analytics.
 * - getSessionAnalytics: retrieves session analytics including context-health DTOs.
 *
 * [POS]
 * Statistics API client DTO layer. Defines usage, session analytics, and context-health response contracts.
 */

import { apiRequest } from '@/lib/api';
import type { ContextHealth } from './contextHealth';

export interface ModelBreakdown {
  calls: number;
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
  totalTokens: number;
  costUsd: number;
}

export interface TierStats {
  calls: number;
  totalTokens: number;
  costUsd: number;
}

export interface EstimatedSavings {
  actualCost: number;
  hypotheticalCost: number;
  savings: number;
  savingsPercent: number;
}

export interface StreamTtftStats {
  sampleCount: number;
  avgMs: number;
  p95Ms: number;
}

export interface UsageStats {
  calls: number;
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
  reasoningTokens: number;
  citationTokens: number;
  totalTokens: number;
  costUsd: number;
  cacheSavingsUsd?: number;
  cacheHitRate: number;
  modelBreakdown: Record<string, ModelBreakdown>;
  streamTtft?: StreamTtftStats;
  routingBreakdown?: Record<string, TierStats>;
  estimatedSavings?: EstimatedSavings;
  privacyRouteBreakdown?: Record<string, number>;
}

export interface DailyUsage {
  date: string;
  calls: number;
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
  reasoningTokens: number;
  citationTokens: number;
  totalTokens: number;
  costUsd: number;
  cacheSavingsUsd: number;
  cacheBreakCounts: Record<string, number>;
}

export interface DailyUsageResponse {
  days: number;
  timezone?: string;
  start: string;
  end: string;
  daily: DailyUsage[];
}

export interface SessionUsage extends UsageStats {
  chatId: string;
  title: string;
  actionMode: string;
  createdAt: string | null;
  messageCount: number;
}

export interface SessionUsageResponse {
  sessions: SessionUsage[];
}

export interface DailyActivity {
  date: string;
  day_of_week: number;
  session_count: number;
  tool_calls: number;
  duration_ms: number;
}

/**
 * Global activity patterns across all sessions.
 * Timestamps and day buckets are aligned with user specified or local timezone.
 */
export interface GlobalActivityPatterns {
  timezone: string; // Timezone identifier (e.g., "Asia/Shanghai", "UTC")
  daily_activities: DailyActivity[];
  by_day_of_week: Record<number, number>;
  by_hour: Record<number, number>;
  active_days: number;
  max_streak: number;
  busiest_day_of_week: number; // Day of week index (0=Monday, 6=Sunday)
  busiest_hour: number; // Hour of day (0-23 in user timezone)
}

/**
 * Resolve client timezone using browser Intl API.
 */
export function getUserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

export async function getUsageStatistics(start?: string, end?: string): Promise<UsageStats> {
  const params = new URLSearchParams();
  if (start) {
    params.set('start', start);
  }
  if (end) {
    params.set('end', end);
  }
  const query = params.toString();
  return apiRequest<UsageStats>(`/statistics/usage${query ? `?${query}` : ''}`);
}

export async function getDailyUsage(days = 30, timezone?: string): Promise<DailyUsageResponse> {
  const tz = timezone || getUserTimezone();
  const params = new URLSearchParams({
    days: days.toString(),
    timezone: tz,
  });
  return apiRequest<DailyUsageResponse>(`/statistics/usage/daily?${params.toString()}`);
}

export async function getSessionUsage(limit = 20): Promise<SessionUsageResponse> {
  return apiRequest<SessionUsageResponse>(`/statistics/usage/sessions?limit=${limit}`);
}

export async function getGlobalActivityPatterns(
  timeRangeDays?: number,
  timezone?: string,
): Promise<GlobalActivityPatterns> {
  const tz = timezone || getUserTimezone();
  const params = new URLSearchParams();
  if (timeRangeDays) {
    params.set('time_range_days', timeRangeDays.toString());
  }
  params.set('timezone', tz);
  return apiRequest<GlobalActivityPatterns>(`/statistics/activity?${params.toString()}`);
}

export interface ToolStabilityDaily {
  date: string;
  tool_name: string;
  total_calls: number;
  success_count: number;
  failure_count: number;
  timeout_count: number;
  avg_duration_ms: number;
  p90_duration_ms: number;
  p99_duration_ms: number;
  failure_rate: number;
  failure_reasons: Record<string, number>;
}

export interface ToolStabilityAnalytics {
  daily_stability: ToolStabilityDaily[];
  global_total_calls: number;
  global_failure_rate: number;
  global_avg_duration_ms: number;
  busiest_tool: string;
  most_failed_tool: string;
}

export async function getToolStability(toolName?: string, timeRangeDays = 30): Promise<ToolStabilityAnalytics> {
  const params = new URLSearchParams();
  if (toolName) {
    params.set('tool_name', toolName);
  }
  params.set('time_range_days', timeRangeDays.toString());
  return apiRequest<ToolStabilityAnalytics>(`/statistics/tool-stability?${params.toString()}`);
}

/**
 * Top session record for Top N analytics (A3).
 */
export interface TopSession {
  session_id: string;
  metric_value: number;
  metric_type: 'duration' | 'messages' | 'tokens' | 'tool_calls';
  started_at: number; // UTC timestamp
  duration_ms: number;
  message_count: number;
  total_tokens: number;
  tool_calls: number;
}

export async function getTopSessions(
  metric: 'duration' | 'messages' | 'tokens' | 'tool_calls' = 'duration',
  limit = 10,
  timeRangeDays?: number,
): Promise<TopSession[]> {
  const params = new URLSearchParams();
  params.set('metric', metric);
  params.set('limit', limit.toString());
  if (timeRangeDays) {
    params.set('time_range_days', timeRangeDays.toString());
  }
  return apiRequest<TopSession[]>(`/statistics/top-sessions?${params.toString()}`);
}

/**
 * Tool breakdown for a session.
 */
export interface ToolBreakdown {
  tool_name: string;
  call_count: number;
  total_duration_ms: number;
}

/**
 * LLM call durations for a session, bucketed by model.
 */
export interface LlmBreakdown {
  model_name: string;
  call_count: number;
  total_duration_ms: number;
}

/**
 * Event in session timeline.
 */
export interface SessionEvent {
  type: string;
  timestamp: number;
}

export interface ContextHotspot {
  tool_name: string;
  tokens: number;
  step_sequence: number;
  status: 'auto_pruned' | 'active' | 'error';
  summary?: string;
}

export interface ContextBreakdown {
  system_tokens: number;
  chat_tokens: number;
  tool_tokens: number;
  file_tokens: number;
  total_context_tokens: number;
  health_score: number;
  diagnosis_status: 'healthy' | 'warning' | 'critical';
  diagnosis_message: string;
  hotspots: ContextHotspot[];
}

/**
 * Comprehensive analytics for a single session.
 */
export interface SessionAnalytics {
  session_id: string;
  title: string;
  action_mode: string;
  created_at: string | null;
  duration_ms: number;
  message_count: number;
  user_messages: number;
  assistant_messages: number;
  // Token & Cost
  calls: number;
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
  reasoningTokens: number;
  citationTokens: number;
  totalTokens: number;
  costUsd: number;
  cacheHitRate: number;
  modelBreakdown: Record<string, ModelBreakdown>;
  // Tool usage
  tool_breakdown: ToolBreakdown[];
  // LLM call durations, bucketed by model
  llm_breakdown?: LlmBreakdown[];
  // Events timeline
  events_timeline: SessionEvent[];
  // Task metrics
  task_metrics: Record<string, unknown>;
  context_health: ContextHealth;
  context_breakdown?: ContextBreakdown;
  token_economics?: TokenEconomicsSnapshot;
  streamTtft?: StreamTtftStats;
  security_audit?: {
    total: number;
    breakdown: Record<string, number>;
  };
}

export interface TokenEconomicsSnapshot {
  usage: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    cached_tokens?: number;
    reasoning_tokens?: number;
  };
  call_count: number;
  total_cost_usd: number;
  error_count: number;
  latency: {
    avg_ms: number;
    p95_ms: number;
    min_ms: number;
    max_ms: number;
    avg_ttft_ms: number;
    p95_ttft_ms: number;
    avg_tokens_per_second: number;
  };
  model_breakdown?: Record<
    string,
    {
      prompt_tokens: number;
      completion_tokens: number;
      total_tokens: number;
      cost_usd: number;
    }
  >;
  tool_breakdown?: Record<
    string,
    {
      total_tokens: number;
      cost_usd: number;
    }
  >;
}

const sessionAnalyticsCache = new Map<string, { data: SessionAnalytics; timestamp: number }>();
const CACHE_TTL_MS = 30000; // 30 seconds

/**
 * Get comprehensive analytics for a single session.
 */
export async function getSessionAnalytics(sessionId: string, forceRefresh = false): Promise<SessionAnalytics> {
  const now = Date.now();
  if (!forceRefresh) {
    const cached = sessionAnalyticsCache.get(sessionId);
    if (cached && now - cached.timestamp < CACHE_TTL_MS) {
      return cached.data;
    }
  }
  const data = await apiRequest<SessionAnalytics>(`/statistics/session/${sessionId}`);
  sessionAnalyticsCache.set(sessionId, { data, timestamp: now });
  return data;
}

// ── Execution Trace (Task-level Replay) ─────────────────────────────

export type TraceOutcome = 'success' | 'failure' | 'cancelled' | 'unknown';

export interface TraceMetadata {
  user_id: string | null;
  agent_id: string | null;
  task_type: string | null;
  trace_id: string | null;
}

export interface SecurityLabel {
  decision: string;
  reason: string;
  tainted: boolean;
  ts: number;
}

export interface TraceToolCall {
  sequence: number;
  tool_name: string;
  start_time: number;
  end_time: number | null;
  duration_ms: number | null;
  success: boolean;
  error: string | null;
  tool_call_id?: string | null;
  input_data?: Record<string, unknown>;
  output_summary?: string | null;
  output_data?: unknown;
  fault_side?: string | null;
  security_labels?: SecurityLabel[];
}

export interface TraceLLMCall {
  sequence: number;
  start_time: number;
  end_time?: number | null;
  model_name: string | null;
  prompt_preview?: string | null;
  message_count?: number;
  duration_ms: number | null;
  ttft_ms: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cache_read_tokens?: number;
  attempt?: number;
  retry_count?: number;
}

export interface GanttSpan {
  type: 'llm' | 'tool';
  label: string;
  start_time: number;
  end_time: number;
  duration_ms: number;
  ttft_ms?: number | null;
  cache_read_tokens?: number;
  status: 'success' | 'error';
  error?: string | null;
  attempt?: number;
  retry_count?: number;
}

export interface TracePerformanceSummary {
  llm_duration_ms: number;
  tool_duration_ms: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_cache_read_tokens: number;
  prompt_cache_hit_ratio: number;
  gantt_spans: GanttSpan[];
}

export interface TraceMemoryEvent {
  id: string;
  kind?: string;
  phase: string;
  status: string;
  timestamp: number;
  title: string;
  summary: string;
  target_kind: string | null;
  target_id: string | null;
  influence_count: number;
  metadata?: Record<string, unknown>;
}

export interface TraceRecoveryAction {
  id: string;
  label: string;
  url: string;
}

export interface TraceError {
  timestamp: number;
  error: string;
  error_type: string;
  /** Deterministic fault-side attribution (harness FaultSide token). */
  fault_side?: string | null;
  /** LLM error classification (ErrorKind token). */
  error_kind?: string | null;
  /** Recovery action buttons surfaced in the trace error card. */
  recovery_actions?: TraceRecoveryAction[];
  /** Localized diagnostic payload from the harness LLMErrorDiagnostic. */
  diagnostic_result?: {
    error_type: string;
    user_message: string;
    resolution_steps: string[];
    locale: string;
  } | null;
}

export interface TraceHumanFeedback {
  timestamp: number;
  tool_name: string | null;
  action: string | null;
  approved: boolean | null;
}

export interface TraceAnomaly {
  anomaly_type: 'tool_loop' | 'token_surge' | 'retry_backoff' | string;
  severity: 'warning' | 'critical' | string;
  message: string;
  tool_name?: string | null;
  step_sequence?: number | null;
  details?: Record<string, unknown>;
}

export interface ExecutionTrace {
  session_id: string;
  metadata: TraceMetadata;
  outcome: TraceOutcome;
  start_time: number;
  end_time: number;
  duration_ms: number;
  task_input: string;
  output: string;
  tool_calls: TraceToolCall[];
  llm_calls: TraceLLMCall[];
  errors: TraceError[];
  human_feedback: TraceHumanFeedback[];
  anomalies?: TraceAnomaly[];
  memory_events?: TraceMemoryEvent[];
  performance_summary?: TracePerformanceSummary;
  custom_states?: Record<string, Record<string, unknown>>;
  total_events: number;
  total_tokens: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  cache_read_tokens?: number;
  cache_hit_ratio?: number;
  /** Index into `errors` of the earliest unrecovered failure (first-irrecoverable). */
  first_irrecoverable_index?: number | null;
  /** Wall-clock timestamp (seconds) of the first irrecoverable error. */
  first_irrecoverable_timestamp?: number | null;
}

export interface TraceSearchResult {
  session_id: string;
  title: string;
  task_input: string;
  total_tokens?: number;
  cache_hit_ratio?: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface PromptCacheRadarData {
  days: number;
  sessions_tracked: number;
  total_prompt_tokens: number;
  fresh_input_tokens: number;
  total_cache_read_tokens: number;
  total_completion_tokens: number;
  prompt_cache_hit_ratio: number;
  estimated_savings_usd: number;
}

export async function getPromptCacheRadar(days = 7): Promise<PromptCacheRadarData> {
  return apiRequest<PromptCacheRadarData>(`/statistics/traces/prompt-cache-radar?days=${days}`);
}

export async function searchSessionTraces(query = '', limit = 20): Promise<TraceSearchResult[]> {
  const q = encodeURIComponent(query);
  return apiRequest<TraceSearchResult[]>(`/statistics/traces/search?query=${q}&limit=${limit}`);
}

export async function getSessionExecutionTrace(
  sessionId: string,
  options?: { silent?: boolean },
): Promise<ExecutionTrace> {
  return apiRequest<ExecutionTrace>(`/statistics/session/${sessionId}/trace`, {
    silent: options?.silent,
  });
}

// ── Growth Dashboard ────────────────────────────────────────────────

export interface GrowthSnapshot {
  total_memories: number;
  memory_by_type: Record<string, number>;
  memory_week_delta: number;
  total_skills: number;
  total_evolutions: number;
  evolutions_approved: number;
  evolutions_rejected: number;
  evolutions_pending: number;
  evolutions_apply_failed: number;
  active_days: number;
  max_streak: number;
  memory_health_score: number;
  memory_health_dimensions: Record<string, number>;
  memory_citations_7d: number;
}

export interface ActivityDay {
  date: string;
  count: number;
}

export interface WeeklySummary {
  cron_executions: number;
  conversations: number;
  messages_sent: number;
  tool_calls: number;

  previous_cron_executions: number;
  previous_conversations: number;
  previous_messages_sent: number;
  previous_tool_calls: number;
}

export interface SkillEvolutionEvent {
  skill_id: string | null;
  skill_name: string;
  source: 'draft' | 'evolution';
  status:
    'PENDING_REVIEW' | 'AUTO_APPLIED' | 'FAILED_SCAN' | 'BLOCKED_LOCKED' | 'APPROVED' | 'REJECTED' | 'APPLY_FAILED';
  growth_type: string;
  created_at: string;
  change_summary: string;
}

export interface CostSummary {
  total_cost_usd: number;
  cache_savings_usd: number;
  routing_savings: number;
  routing_savings_percent: number;
  total_savings_usd: number;
}

export interface SkillTrendPoint {
  date: string;
  /** null when no run of the day had an observable outcome. */
  success_rate: number | null;
  /** Runs of the day whose outcome was observed: the evidence behind success_rate. */
  observed_count: number;
  call_count: number;
}

export interface SkillTrendSeries {
  skill_name: string;
  data_points: SkillTrendPoint[];
  /** True when the skill's kept history starts inside the requested range, so its earlier runs may be missing. */
  truncated: boolean;
}

export interface SkillHealthItem {
  skill_name: string;
  health_score: number;
  status: string;
  call_count_7d: number;
  call_count_total: number;
  /** Runs of the week whose outcome was observed: the evidence behind the status. */
  observed_count_7d: number;
  /** Observed outcomes needed before the success rate and a quality status are shown. */
  min_observed_count: number;
  /** null until min_observed_count outcomes were observed. */
  success_rate_7d: number | null;
  /** True when the skill ran more often than its history keeps, so call_count_7d is a lower bound. */
  truncated: boolean;
  actionable_recommendation?: string | null;
}

export interface GrowthDashboardData {
  snapshot: GrowthSnapshot;
  activity_heatmap: ActivityDay[];
  weekly_summary: WeeklySummary;
  skill_events: SkillEvolutionEvent[];
  cost_summary: CostSummary | null;
  skill_trends: SkillTrendSeries[];
  skill_health: SkillHealthItem[];
}

export async function getGrowthDashboard(days = 84, timezone?: string): Promise<GrowthDashboardData> {
  const params = new URLSearchParams({ days: days.toString(), timezone: timezone || getUserTimezone() });
  return apiRequest<GrowthDashboardData>(`/statistics/growth-dashboard?${params.toString()}`);
}

// ── Model-Specific Session Drilldown ────────────────────────────────
export interface ModelSessionItem {
  chatId: string;
  title: string;
  actionMode: string;
  createdAt: string | null;
  calls: number;
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
  totalTokens: number;
  costUsd: number;
  lastUsedAt: string | null;
}

export async function getModelSessions(model: string, days = 30): Promise<ModelSessionItem[]> {
  return apiRequest<ModelSessionItem[]>(
    `/statistics/usage/model-sessions?model=${encodeURIComponent(model)}&days=${days}`,
  );
}

// ── Daily Journal ───────────────────────────────────────────────────

export interface DailyJournalSession {
  chat_id: string;
  title: string;
  action_mode: string;
  source: string;
  agent_id: string | null;
  started_at: string | null;
  message_count: number;
  total_tokens: number;
  total_usd: number;
  total_calls: number;
}

export interface DailyJournalApproval {
  id: string;
  action_type: string;
  status: string;
  severity: string;
  reason: string;
  created_at: string | null;
  resolved_at: string | null;
}

export interface DailyJournalCronRun {
  id: string;
  job_id: string;
  status: string;
  duration_ms: number;
  started_at: string | null;
  tokens: number;
  trigger_source: string | null;
}

export interface DailyJournalKanbanEvent {
  id: number;
  task_id: string;
  kind: string;
  created_at: string | null;
}

export interface DailyJournalTimelineItem {
  time: string | null;
  type: 'session' | 'approval' | 'cron_run' | 'kanban';
  title: string;
  detail: Record<string, unknown>;
}

export interface DailyJournalOverview {
  total_sessions: number;
  total_tokens: number;
  total_cost_usd: number;
  total_tool_calls: number;
  total_approvals: number;
  total_cron_runs: number;
  total_kanban_events: number;
  sessions_by_source: Record<string, number>;
}

export interface DailyJournalData {
  date: string;
  overview: DailyJournalOverview;
  sessions: DailyJournalSession[];
  approvals: DailyJournalApproval[];
  cron_runs: DailyJournalCronRun[];
  kanban_events: DailyJournalKanbanEvent[];
  timeline: DailyJournalTimelineItem[];
}

export async function getDailyJournal(date: string, agentId?: string): Promise<DailyJournalData> {
  const params = new URLSearchParams({ date, timezone: getUserTimezone() });
  if (agentId) {
    params.set('agent_id', agentId);
  }
  return apiRequest<DailyJournalData>(`/statistics/daily-journal?${params.toString()}`);
}

// ── Per-Agent Usage ─────────────────────────────────────────────────

export interface AgentSparklinePoint {
  date: string;
  tokens: number;
  usd: number;
}

export interface AgentSourceAttribution {
  webUsd: number;
  cronUsd: number;
  channelUsd: number;
  subagentsUsd: number;
  webTokens: number;
  cronTokens: number;
  channelTokens: number;
  subagentsTokens: number;
}

export interface AgentUsageItem {
  agentId: string;
  name: string;
  avatar: string | null;
  totalTokens: number;
  totalUsd: number;
  totalCalls: number;
  sessions: number;
  percentTokens: number;
  percentUsd: number;
  sparkline: AgentSparklinePoint[];
  attribution?: AgentSourceAttribution;
}

export interface AgentUsageResponse {
  agents: AgentUsageItem[];
  total_agents: number;
  grand_total_tokens: number;
  grand_total_usd: number;
}

export async function getAgentUsage(days = 7): Promise<AgentUsageResponse> {
  return apiRequest<AgentUsageResponse>(`/statistics/usage/by-agent?days=${days}`);
}

// ── Daily Wrap (AI Summary) ─────────────────────────────────────────

export interface DailyWrapData {
  date: string;
  summary: string | null;
  keywords: string[];
  suggestions: string[];
  generated_at: string | null;
  cached?: boolean;
  reason?: 'no_activity' | 'lite_model_not_configured';
}

export async function getDailyWrap(date: string): Promise<DailyWrapData> {
  const params = new URLSearchParams({ date, timezone: getUserTimezone() });
  return apiRequest<DailyWrapData>(`/statistics/daily-wrap?${params.toString()}`);
}

export async function regenerateDailyWrap(date: string): Promise<DailyWrapData> {
  const params = new URLSearchParams({ date, timezone: getUserTimezone() });
  return apiRequest<DailyWrapData>(`/statistics/daily-wrap/regenerate?${params.toString()}`, { method: 'POST' });
}

// ── Learning Timeline (Unified Memory + Skill Stream) ───────────────

export type TimelineNodeKind =
  'fact_memory' | 'preference_memory' | 'procedural_memory' | 'episodic_memory' | 'skill_evolution' | 'skill_draft';

export interface LearningTimelineItem {
  id: string;
  kind: TimelineNodeKind;
  title: string;
  content: string;
  created_at: string;
  agent_id: string | null;
  confidence: number;
  importance: number;
  is_user_protected: boolean;
  source_chat_id: string | null;
  status: string;
  metadata: Record<string, string | number | boolean>;
}

export interface LearningTimelineResponse {
  items: LearningTimelineItem[];
  total_count: number;
  has_more: boolean;
  next_cursor: string | null;
}

export interface TimelineMemoryUpdateRequest {
  content?: string;
  importance?: number;
  reasoning?: string;
  application?: string;
  tags?: string[];
}

export interface TimelineSkillArchiveResponse {
  skill_name: string;
  is_active: boolean;
  message: string;
}

export async function getLearningTimeline(params?: {
  days?: number;
  agent_id?: string;
  kind_filter?: string;
  limit?: number;
  cursor?: string;
}): Promise<LearningTimelineResponse> {
  const query = new URLSearchParams();
  if (params?.days) {
    query.set('days', String(params.days));
  }
  if (params?.agent_id) {
    query.set('agent_id', params.agent_id);
  }
  if (params?.kind_filter) {
    query.set('kind_filter', params.kind_filter);
  }
  if (params?.limit) {
    query.set('limit', String(params.limit));
  }
  if (params?.cursor) {
    query.set('cursor', params.cursor);
  }
  const qs = query.toString();
  return apiRequest<LearningTimelineResponse>(`/statistics/learning-timeline${qs ? `?${qs}` : ''}`);
}

export async function updateTimelineMemory(
  memoryType: string,
  memoryId: string,
  body: TimelineMemoryUpdateRequest,
): Promise<unknown> {
  return apiRequest(
    `/statistics/learning-timeline/memory/${encodeURIComponent(memoryType)}/${encodeURIComponent(memoryId)}`,
    {
      method: 'PUT',
      body: JSON.stringify(body),
    },
  );
}

export async function deleteTimelineMemory(
  memoryId: string,
  memoryType: string,
): Promise<{ deleted: boolean; memory_id: string; soft_delete?: boolean }> {
  return apiRequest<{ deleted: boolean; memory_id: string; soft_delete?: boolean }>(
    `/statistics/learning-timeline/memory/${encodeURIComponent(memoryId)}?memory_type=${encodeURIComponent(memoryType)}`,
    {
      method: 'DELETE',
    },
  );
}

export async function archiveTimelineSkill(skillName: string, active = false): Promise<TimelineSkillArchiveResponse> {
  return apiRequest<TimelineSkillArchiveResponse>(
    `/statistics/learning-timeline/skill/${encodeURIComponent(skillName)}/archive?active=${active}`,
    {
      method: 'POST',
    },
  );
}

// ── Learning Loop Five-Ring Status ────────────────────────────────────

/** Sessions recorded in the event log within the requested lookback window. */
export interface Ring1ReflectionStatus {
  sessions_in_window: number;
}

/** All-time skill-growth cases (same counters as the skill growth page) and those applied automatically. */
export interface Ring2DistillationStatus {
  cases_total: number;
  cases_auto_applied: number;
}

/** All-time skill-growth cases waiting for the user or stopped by the safety gate. */
export interface Ring3AdvancementStatus {
  cases_pending_review: number;
  cases_blocked: number;
}

export interface Ring4ConsolidationStatus {
  total_memories: number;
}

export interface Ring5ProfilingStatus {
  conversations: number;
  profile_entries: number;
}

/** A ring is null when one of its sources could not be read. */
export interface LearningLoopFiveRingStatusResponse {
  ring1_reflection: Ring1ReflectionStatus | null;
  ring2_distillation: Ring2DistillationStatus | null;
  ring3_advancement: Ring3AdvancementStatus | null;
  ring4_consolidation: Ring4ConsolidationStatus | null;
  ring5_profiling: Ring5ProfilingStatus | null;
}

export async function getLearningLoopStatus(days = 30): Promise<LearningLoopFiveRingStatusResponse> {
  return apiRequest<LearningLoopFiveRingStatusResponse>(`/statistics/learning-loop/status?days=${days}`);
}
