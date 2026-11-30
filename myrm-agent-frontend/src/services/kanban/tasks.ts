/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 * - ./types::BlockKind, CompletionCriteria, ExternalPermissionMode, KanbanTask, TaskPriority, TaskStatus (POS: 看板服务的领域类型层)
 *
 * [OUTPUT]
 * - 类型：PromoteResult / ReclaimResult / BulkAction / BulkActionResult
 * - 常量：KANBAN_SOURCE_CHAT_METADATA_KEY / KANBAN_COMPLETION_INTENT_KEY
 * - 函数：hasKanbanCompletionIntent
 * - 请求：listTasks / getExternalAgentAvailability / createTask / getTask / updateTask / moveTask / promoteTask /
 *   reclaimTask / deleteTask / approveTask / rejectTask / retryTask / bulkAction
 *
 * [POS]
 * 任务（Task）的增删改查、状态流转、审批与批量操作请求，以及任务元数据里两个约定键。
 */

import { apiRequest } from '@/lib/api';
import type {
  BlockKind,
  CompletionCriteria,
  ExternalPermissionMode,
  KanbanTask,
  TaskPriority,
  TaskStatus,
} from './types';

// ==================== Task API ====================

export const KANBAN_SOURCE_CHAT_METADATA_KEY = 'source_chat_id'; // SSOT: harness types.py
export const KANBAN_COMPLETION_INTENT_KEY = 'completion_intent'; // SSOT: harness types.py

export function hasKanbanCompletionIntent(metadata: Record<string, unknown> | undefined): boolean {
  return metadata?.[KANBAN_COMPLETION_INTENT_KEY] === true;
}

export async function listTasks(
  boardId: string,
  opts?: { status?: TaskStatus; agent_id?: string; source_chat_id?: string; limit?: number; offset?: number },
): Promise<{ items: KanbanTask[]; total: number }> {
  const params = new URLSearchParams();
  if (opts?.status) {
    params.set('status_filter', opts.status);
  }
  if (opts?.agent_id) {
    params.set('agent_id', opts.agent_id);
  }
  if (opts?.source_chat_id) {
    params.set('source_chat_id', opts.source_chat_id);
  }
  if (opts?.limit) {
    params.set('limit', String(opts.limit));
  }
  if (opts?.offset) {
    params.set('offset', String(opts.offset));
  }
  const qs = params.toString();
  return apiRequest(`/kanban/boards/${boardId}/tasks${qs ? `?${qs}` : ''}`);
}

/**
 * Whether this connection may run a task on an external agent. A remote connection is refused by the server, and in
 * some deployments the browser treats that refusal as a lost login, so the choice is offered only on a yes. A failed
 * question counts as no: the choice is an extra, the built-in worker always works.
 */
export async function getExternalAgentAvailability(): Promise<boolean> {
  try {
    const body = await apiRequest<{ available: boolean }>('/kanban/external-agents/availability', { silent: true });
    return body.available;
  } catch {
    return false;
  }
}

export async function createTask(
  boardId: string,
  data: {
    title: string;
    description?: string;
    priority?: TaskPriority;
    agent_id?: string;
    model_override?: string;
    external_agent?: string;
    /** Only with `external_agent`; left out, the agent asks first. */
    external_permission_mode?: ExternalPermissionMode;
    max_retries?: number;
    depends_on?: string[];
    extra_skill_ids?: string[];
    attachment_ids?: string[];
    completion_criteria?: CompletionCriteria;
    max_runtime_seconds?: number;
    goal_mode?: boolean;
    goal_max_turns?: number;
    require_approval?: boolean;
    initial_status?: TaskStatus;
    workspace_path?: string;
    branch?: string;
    extra_repos?: string[];
  },
): Promise<KanbanTask> {
  return apiRequest(`/kanban/boards/${boardId}/tasks`, { method: 'POST', body: JSON.stringify(data) });
}

export async function getTask(taskId: string): Promise<KanbanTask> {
  return apiRequest(`/kanban/tasks/${taskId}`);
}

export async function updateTask(
  taskId: string,
  data: {
    title?: string;
    description?: string;
    priority?: TaskPriority;
    agent_id?: string | null;
    model_override?: string | null;
    external_agent?: string | null;
    extra_skill_ids?: string[];
    attachment_ids?: string[];
    max_runtime_seconds?: number | null;
    completion_criteria?: CompletionCriteria;
    require_approval?: boolean;
    result?: string;
    metadata?: Record<string, unknown>;
  },
): Promise<KanbanTask> {
  return apiRequest(`/kanban/tasks/${taskId}`, { method: 'PATCH', body: JSON.stringify(data) });
}

export async function moveTask(
  taskId: string,
  status: TaskStatus,
  opts?: {
    force?: boolean;
    block_kind?: BlockKind;
    blocked_reason?: string;
    scheduled_until?: string;
    result?: string;
    metadata?: Record<string, unknown>;
    assignee_agent_id?: string;
  },
): Promise<KanbanTask> {
  const { force = false, ...rest } = opts ?? {};
  return apiRequest(`/kanban/tasks/${taskId}/move`, {
    method: 'POST',
    body: JSON.stringify({ status, force, ...rest }),
  });
}

export interface PromoteResult {
  promoted: boolean;
  forced: boolean;
  reason: string | null;
  unmet_parents: { task_id: string; title: string; status: string }[];
}

export async function promoteTask(taskId: string, force = false, reason?: string): Promise<PromoteResult> {
  return apiRequest(`/kanban/tasks/${taskId}/promote`, {
    method: 'POST',
    body: JSON.stringify({ force, reason: reason ?? null }),
  });
}

export interface ReclaimResult {
  reclaimed: boolean;
  task: KanbanTask | null;
}

export async function reclaimTask(taskId: string, reason?: string, newAgentId?: string): Promise<ReclaimResult> {
  return apiRequest(`/kanban/tasks/${taskId}/reclaim`, {
    method: 'POST',
    body: JSON.stringify({
      reason: reason ?? null,
      new_agent_id: newAgentId ?? null,
    }),
  });
}

export async function deleteTask(taskId: string): Promise<void> {
  return apiRequest(`/kanban/tasks/${taskId}`, { method: 'DELETE' });
}

export async function approveTask(taskId: string, approver?: string): Promise<KanbanTask> {
  return apiRequest(`/kanban/tasks/${taskId}/approve`, {
    method: 'POST',
    body: JSON.stringify({ approver: approver ?? null }),
  });
}

export async function rejectTask(taskId: string, reason: string, approver?: string): Promise<KanbanTask> {
  return apiRequest(`/kanban/tasks/${taskId}/reject`, {
    method: 'POST',
    body: JSON.stringify({ reason, approver: approver ?? null }),
  });
}

/** FAILED → READY：以全新的重试预算再跑一次；非 FAILED 的任务原样返回（幂等）。 */
export async function retryTask(taskId: string): Promise<KanbanTask> {
  return apiRequest(`/kanban/tasks/${taskId}/retry`, { method: 'POST' });
}

// ==================== Bulk Actions ====================

export type BulkAction = 'move' | 'archive' | 'reassign' | 'delete';

export interface BulkActionResult {
  results: { task_id: string; success: boolean; error?: string }[];
  total: number;
  succeeded: number;
  failed: number;
}

export async function bulkAction(
  boardId: string,
  taskIds: string[],
  action: BulkAction,
  params: Record<string, string> = {},
  confirm = false,
): Promise<BulkActionResult> {
  return apiRequest(`/kanban/boards/${boardId}/tasks/bulk-action`, {
    method: 'POST',
    body: JSON.stringify({ task_ids: taskIds, action, params, confirm }),
    // runBulkAction reports a failed request once, in the user's language. The request-level toast would add the
    // server's raw message and a retry button that replays only the last chunk.
    silent: true,
  });
}
