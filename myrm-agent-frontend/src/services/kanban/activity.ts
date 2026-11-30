/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 * - ./types::TaskDiagnostic, TaskEvent, TaskRun (POS: 看板服务的领域类型层)
 *
 * [OUTPUT]
 * - 类型：BoardEvent
 * - 请求：listRuns / listEvents / listBoardEvents / addComment / getTaskDiagnostics
 *
 * [POS]
 * 任务与看板上发生过的事：运行记录、事件流、评论与诊断的请求。
 */

import { apiRequest } from '@/lib/api';
import type { TaskDiagnostic, TaskEvent, TaskRun } from './types';

// ==================== Run & Event API ====================

export async function listRuns(taskId: string): Promise<{ items: TaskRun[]; total: number }> {
  return apiRequest(`/kanban/tasks/${taskId}/runs`);
}

export async function listEvents(
  taskId: string,
  opts?: { sinceId?: number },
): Promise<{ items: TaskEvent[]; total: number }> {
  const params = new URLSearchParams();
  if (opts?.sinceId != null) {
    params.set('since_id', String(opts.sinceId));
  }
  const qs = params.toString();
  return apiRequest(`/kanban/tasks/${taskId}/events${qs ? `?${qs}` : ''}`);
}

// ==================== Board Events API ====================

export interface BoardEvent {
  event_id: number;
  task_id: string;
  task_title: string;
  task_assignee: string;
  kind: string;
  payload?: Record<string, unknown> | null;
  run_id?: string | null;
  created_at: string;
}

export async function listBoardEvents(
  boardId: string,
  opts?: {
    kinds?: string[];
    assignee?: string;
    sinceId?: number;
    sinceTime?: string;
    limit?: number;
  },
): Promise<{ items: BoardEvent[]; total: number }> {
  const params = new URLSearchParams();
  if (opts?.kinds?.length) {
    params.set('kinds', opts.kinds.join(','));
  }
  if (opts?.assignee) {
    params.set('assignee', opts.assignee);
  }
  if (opts?.sinceId != null) {
    params.set('since_id', String(opts.sinceId));
  }
  if (opts?.sinceTime) {
    params.set('since_time', opts.sinceTime);
  }
  if (opts?.limit != null) {
    params.set('limit', String(opts.limit));
  }
  const qs = params.toString();
  return apiRequest(`/kanban/boards/${boardId}/events${qs ? `?${qs}` : ''}`);
}

// ==================== Comment API ====================

export async function addComment(taskId: string, body: string, author: string = 'user'): Promise<TaskEvent> {
  return apiRequest(`/kanban/tasks/${taskId}/comments`, {
    method: 'POST',
    body: JSON.stringify({ body, author }),
  });
}

// ==================== Diagnostics API ====================

export async function getTaskDiagnostics(taskId: string): Promise<{ task_id: string; diagnostics: TaskDiagnostic[] }> {
  return apiRequest(`/kanban/tasks/${taskId}/diagnostics`);
}
