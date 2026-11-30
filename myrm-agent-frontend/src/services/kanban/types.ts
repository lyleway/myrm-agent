/**
 * [INPUT]
 * - 无外部依赖
 *
 * [OUTPUT]
 * - 类型：TaskStatus / TaskPriority / BlockKind / ExternalPermissionMode / BoardSettings / KanbanBoard /
 *   DiagnosticSummary / DiagnosticAction / TaskDiagnostic / AttachmentInfo / AcceptanceResultItem /
 *   CompletionCriterion / CompletionCriteria / KanbanTask / AgentTaskCounts / BoardSummary / TaskRun / TaskEvent
 * - 函数：completionCriteriaToText
 *
 * [POS]
 * 看板服务的领域类型层：看板、任务、运行记录与事件的形状，以及验收标准的文本渲染。各接口分片共享这些类型，字段名与服务端一致（snake_case）。
 */

// ==================== Types ====================

export type TaskStatus =
  'triage' | 'backlog' | 'ready' | 'running' | 'blocked' | 'in_review' | 'completed' | 'failed' | 'archived';
export type TaskPriority = 'low' | 'normal' | 'high' | 'urgent';
export type BlockKind = 'human' | 'scheduled' | 'external';
/** `safe` asks the user before the external agent acts; `allow_all` lets it act on its own. */
export type ExternalPermissionMode = 'safe' | 'allow_all';

export interface BoardSettings {
  max_concurrent_tasks: number;
  heartbeat_interval_seconds: number;
  zombie_timeout_seconds: number;
  max_retries_per_task: number;
  auto_block_after_consecutive_failures: number;
  specify_max_tokens: number;
  auto_specify_on_create: boolean;
  default_workdir?: string | null;
  block_recurrence_limit?: number;
}

export interface KanbanBoard {
  board_id: string;
  name: string;
  description: string;
  settings: BoardSettings;
  created_at: string;
  updated_at: string;
}

export interface DiagnosticSummary {
  count: number;
  max_severity: 'warning' | 'error' | 'critical' | null;
}

export interface DiagnosticAction {
  kind: string;
  label: string;
  payload: Record<string, string>;
  suggested: boolean;
}

export interface TaskDiagnostic {
  rule_id: string;
  severity: 'warning' | 'error' | 'critical';
  title: string;
  detail: string;
  actions: DiagnosticAction[];
}

export interface AttachmentInfo {
  file_id: string;
  filename: string;
  content_type: string;
  url: string;
}

export interface AcceptanceResultItem {
  label: string;
  passed: boolean;
  duration_ms?: number;
  reason?: string;
  error_logs?: string;
}

export interface CompletionCriterion {
  type: string;
  criteria?: string;
  command?: string;
  timeout_seconds?: number;
}

export type CompletionCriteria = string | CompletionCriterion[] | null;

/** Render completion_criteria as a markdown-friendly string.
 *
 * Plain-string criteria are returned verbatim; structured arrays are expanded
 * to a ``- item`` checklist so the existing markdown view stays usable.
 */
export function completionCriteriaToText(value: CompletionCriteria | undefined): string {
  if (typeof value === 'string') {
    return value;
  }
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (typeof item === 'string') {
          return `- ${item}`;
        }
        const text = item.criteria ?? item.command ?? '';
        return text ? `- ${text}` : null;
      })
      .filter((line): line is string => Boolean(line))
      .join('\n');
  }
  return '';
}

export interface KanbanTask {
  task_id: string;
  board_id: string;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  agent_id?: string | null;
  model_override?: string | null;
  /** The user's external agent the task runs on instead of the built-in worker; never set together with `agent_id`, `model_override` or `goal_mode`. */
  external_agent?: string | null;
  /** What that agent may do without asking the user; chosen when the task is made, `safe` (ask first) unless the user chose otherwise. */
  external_permission_mode?: ExternalPermissionMode;
  parent_task_id?: string | null;
  workspace_path?: string | null;
  branch?: string | null;
  /** Further repositories the task works in besides its working folder, in the order given at creation; fixed once the task exists. */
  extra_repos?: string[];
  retry_count: number;
  max_retries: number;
  consecutive_failures: number;
  blocked_reason?: string | null;
  block_kind?: BlockKind | null;
  scheduled_until?: string | null;
  progress_note?: string | null;
  result: string;
  error: string;
  metadata: Record<string, unknown>;
  extra_skill_ids: string[];
  attachment_ids: string[];
  attachments: AttachmentInfo[];
  max_runtime_seconds?: number | null;
  goal_mode?: boolean;
  goal_max_turns?: number | null;
  require_approval?: boolean;
  completion_criteria?: CompletionCriteria;
  dep_count: number;
  children_total: number;
  children_done: number;
  comment_count: number;
  diagnostics_summary?: DiagnosticSummary | null;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
}

export interface AgentTaskCounts {
  agent_id: string | null;
  counts: Record<string, number>;
  total: number;
}

export interface BoardSummary {
  board: KanbanBoard;
  task_counts: Record<string, number>;
  total_tasks: number;
  dispatcher_active: boolean;
  by_agent: AgentTaskCounts[];
  oldest_ready_age_seconds: number | null;
  stale_running_count: number;
}

// ==================== Run & Event Types ====================

export interface TaskRun {
  run_id: string;
  task_id: string;
  worker_id: string;
  started_at: string;
  ended_at?: string | null;
  outcome?: string | null;
  summary: string;
  error: string;
  duration_seconds?: number | null;
  token_usage?: {
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
    [key: string]: number | undefined;
  } | null;
  cost_usd?: number | null;
}

export interface TaskEvent {
  event_id: number;
  task_id: string;
  kind: string;
  payload?: Record<string, unknown> | null;
  run_id?: string | null;
  created_at: string;
}
