/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 * - ./types::TaskPriority (POS: 看板服务的领域类型层)
 *
 * [OUTPUT]
 * - 类型：TaskDependency / PlanRevisionItem / PlanRevisionRequest / PlanRevisionResult
 * - 请求：listBoardEdges / listDependencies / listDependents / addDependency / removeDependency / reviseBoardPlan
 *
 * [POS]
 * 任务之间的依赖边与计划修订（重排依赖图）的请求。
 */

import { apiRequest } from '@/lib/api';
import type { TaskPriority } from './types';

// ==================== Dependency API ====================

export interface TaskDependency {
  parent_task_id: string;
  child_task_id: string;
}

export async function listBoardEdges(boardId: string): Promise<{ items: TaskDependency[]; total: number }> {
  return apiRequest(`/kanban/boards/${boardId}/edges`);
}

export async function listDependencies(taskId: string): Promise<{ items: string[]; total: number }> {
  return apiRequest(`/kanban/tasks/${taskId}/dependencies`);
}

export async function listDependents(taskId: string): Promise<{ items: string[]; total: number }> {
  return apiRequest(`/kanban/tasks/${taskId}/dependents`);
}

export async function addDependency(childTaskId: string, parentTaskId: string): Promise<TaskDependency> {
  return apiRequest(`/kanban/tasks/${childTaskId}/dependencies`, {
    method: 'POST',
    body: JSON.stringify({ parent_task_id: parentTaskId }),
  });
}

export async function removeDependency(childTaskId: string, parentTaskId: string): Promise<void> {
  return apiRequest(`/kanban/tasks/${childTaskId}/dependencies/${parentTaskId}`, {
    method: 'DELETE',
  });
}

// ==================== Formal Replanner (DAG Revision) ====================

export interface PlanRevisionItem {
  action: 'add' | 'update' | 'remove';
  task_id?: string;
  title?: string;
  description?: string;
  priority?: TaskPriority;
  agent_id?: string;
  model_override?: string;
  extra_skill_ids?: string[];
  depends_on?: string[];
}

export interface PlanRevisionRequest {
  board_id: string;
  rationale: string;
  task_changes: PlanRevisionItem[];
  add_edges?: [string, string][];
  remove_edges?: [string, string][];
  author?: string;
}

export interface PlanRevisionResult {
  ok: boolean;
  board_id: string;
  reason: string;
  added_task_ids: string[];
  updated_task_ids: string[];
  removed_task_ids: string[];
  added_edges: [string, string][];
  removed_edges: [string, string][];
  persisted: boolean;
}

export async function reviseBoardPlan(boardId: string, data: PlanRevisionRequest): Promise<PlanRevisionResult> {
  return apiRequest(`/kanban/boards/${boardId}/replan`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}
