/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 *
 * [OUTPUT]
 * - 类型：SpecifyOutcome / SpecifyAllResult / DecomposeChildSpec / DecomposeOutcome
 * - 请求：specifyTask / applySpec / specifyAllTriage / decomposeTask / applyDecompose
 *
 * [POS]
 * 分诊（TRIAGE）阶段的两种改写请求：把需求改写成规格，或拆成子任务图。
 */

import { apiRequest } from '@/lib/api';

// ==================== Specify (TRIAGE → spec rewrite) ====================

export interface SpecifyOutcome {
  task_id: string;
  ok: boolean;
  reason: string;
  new_title: string | null;
  new_body: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  persisted: boolean;
}

export interface SpecifyAllResult {
  items: SpecifyOutcome[];
  total: number;
  persisted: boolean;
}

export async function specifyTask(taskId: string, opts?: { dryRun?: boolean }): Promise<SpecifyOutcome> {
  const dryRun = opts?.dryRun ?? true;
  return apiRequest(`/kanban/tasks/${taskId}/specify?dry_run=${dryRun}`, {
    method: 'POST',
  });
}

export async function applySpec(
  taskId: string,
  data: {
    new_title: string | null;
    new_body: string;
    prompt_tokens?: number | null;
    completion_tokens?: number | null;
  },
): Promise<SpecifyOutcome> {
  return apiRequest(`/kanban/tasks/${taskId}/apply-spec`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function specifyAllTriage(boardId: string, opts?: { dryRun?: boolean }): Promise<SpecifyAllResult> {
  const dryRun = opts?.dryRun ?? true;
  return apiRequest(`/kanban/boards/${boardId}/specify-all?dry_run=${dryRun}`, {
    method: 'POST',
  });
}

// ==================== Decompose (TRIAGE → child task graph) ====================

export interface DecomposeChildSpec {
  title: string;
  body: string;
  assignee: string | null;
  parent_indices: number[];
  extra_skill_ids: string[];
}

export interface DecomposeOutcome {
  task_id: string;
  ok: boolean;
  fanout: boolean;
  children: DecomposeChildSpec[];
  rationale: string;
  reason: string;
  new_title: string | null;
  new_body: string | null;
  new_assignee: string | null;
  child_ids: string[];
  prompt_tokens: number | null;
  completion_tokens: number | null;
  persisted: boolean;
}

export async function decomposeTask(taskId: string): Promise<DecomposeOutcome> {
  return apiRequest(`/kanban/tasks/${taskId}/decompose`, { method: 'POST' });
}

export async function applyDecompose(
  taskId: string,
  data: {
    fanout?: boolean;
    children?: DecomposeChildSpec[];
    new_title?: string | null;
    new_body?: string | null;
    new_assignee?: string | null;
    rationale?: string;
    prompt_tokens?: number | null;
    completion_tokens?: number | null;
  },
): Promise<DecomposeOutcome> {
  return apiRequest(`/kanban/tasks/${taskId}/apply-decompose`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}
