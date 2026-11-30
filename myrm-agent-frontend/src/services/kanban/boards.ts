/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 * - ./types::BoardSummary, KanbanBoard (POS: 看板服务的领域类型层)
 *
 * [OUTPUT]
 * - 请求：listBoards / createBoard / getBoard / updateBoard / deleteBoard / getBoardSummary
 *
 * [POS]
 * 看板（Board）的增删改查与摘要请求；`listBoards` 带项目 ID 时只列该项目的看板。
 */

import { apiRequest } from '@/lib/api';
import type { BoardSummary, KanbanBoard } from './types';

export async function listBoards(opts?: {
  projectId?: string | null;
}): Promise<{ items: KanbanBoard[]; total: number }> {
  const projectId = opts?.projectId?.trim();
  if (!projectId) {
    return apiRequest('/kanban/boards');
  }
  const params = new URLSearchParams({ project_id: projectId });
  return apiRequest(`/kanban/boards?${params.toString()}`);
}

export async function createBoard(data: {
  name: string;
  description?: string;
  project_id?: string;
  milestone_id?: string;
  max_concurrent_tasks?: number;
  default_workdir?: string;
  block_recurrence_limit?: number;
}): Promise<KanbanBoard> {
  return apiRequest('/kanban/boards', { method: 'POST', body: JSON.stringify(data) });
}

export async function getBoard(boardId: string): Promise<KanbanBoard> {
  return apiRequest(`/kanban/boards/${boardId}`);
}

export async function updateBoard(
  boardId: string,
  data: {
    name?: string;
    description?: string;
    max_concurrent_tasks?: number;
    default_workdir?: string | null;
    block_recurrence_limit?: number;
  },
): Promise<KanbanBoard> {
  return apiRequest(`/kanban/boards/${boardId}`, { method: 'PATCH', body: JSON.stringify(data) });
}

export async function deleteBoard(boardId: string): Promise<void> {
  return apiRequest(`/kanban/boards/${boardId}`, { method: 'DELETE' });
}

export async function getBoardSummary(boardId: string): Promise<BoardSummary> {
  return apiRequest(`/kanban/boards/${boardId}/summary`);
}
