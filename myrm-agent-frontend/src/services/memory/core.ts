/**
 * [INPUT]
 * @/lib/api::apiRequest (POS: frontend API request helper)
 *
 * [OUTPUT]
 * Memory API DTOs and request helpers for memory CRUD, export, rating, status, taste summary,
 * trash, and working state.
 *
 * [POS]
 * Frontend Memory API client. Owns typed HTTP contracts for user memory CRUD and lightweight memory governance.
 */

import { apiRequest } from '@/lib/api';
import { getApiUrl } from '@/lib/api-url';

// ==================== 类型定义 ====================

export type MemoryType = 'profile' | 'semantic' | 'episodic' | 'procedural' | 'conversation' | 'claim' | 'task_digest';

export type MemoryStatusType = 'active' | 'disabled' | 'archived';

export type PendingMemoryStatus = 'pending' | 'approved' | 'rejected';

export type ConflictResolution = 'keep_old' | 'keep_new' | 'merge' | 'discard_both';

export interface PendingMemory {
  id: string;
  user_id: string;
  memory_type: MemoryType;
  content: string;
  extra_data?: Record<string, unknown>;
  source_chat_id?: string;
  source_message_id?: string;
  status: PendingMemoryStatus;
  created_at: string;
  resolved_at?: string;
  is_conflict?: boolean;
  conflict_old_memory_id?: string;
  conflict_old_content?: string;
  conflict_accuracy_score?: number;
  conflict_importance?: number;
  conflict_auto_resolve_at?: string | null;
  resolution_action?: 'store' | 'correct' | 'delete' | null;
  target_memory_id?: string | null;
  target_content?: string | null;
  confidence?: number;
  importance?: number;
  kind?: string;
  influence_explanation?: string;
  expected_valid_days?: number;
  tags?: string[];
}

export interface Memory {
  id: string;
  memory_type: MemoryType;
  content: string;
  importance?: number;
  confidence?: number;
  status: MemoryStatusType;
  created_at: string;
  updated_at: string;
  metadata?: Record<string, unknown>;
  projected_category?: string;
  projected_label?: string;
  influence_explanation?: string;
  key?: string;
  value?: string;
  trigger?: string;
  action?: string;
  reasoning?: string;
  application?: string;
  tool_name?: string;
  tool_rule_priority?: 'critical' | 'high' | 'normal';
  expected_valid_days?: number;
  is_user_locked?: boolean;
  is_exact_fact?: boolean;
  exact_identifiers?: string[];
  event_type?: string;
  related_entities?: string[];
  tags?: string[];
  last_accessed_at?: string;
  access_count?: number;
  correction_of?: string;
  merge_count?: number;
  merge_history?: string;
  source_error?: string;
  source_chat_id?: string;
  source_message_id?: string;
  source_channel_id?: string;
  quote_snippet?: string;
  author_id?: string;
  author_name?: string;
}

export interface MemoryPaginationInfo {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface MemoryConflictPolicy {
  low_risk_auto_resolve_hours: number;
}

export interface PendingMemoryListResponse {
  items: PendingMemory[];
  total: number;
  policy?: MemoryConflictPolicy | null;
}

export interface MemoryListResponse {
  items: Memory[];
  pagination: MemoryPaginationInfo;
}

export interface ApproveMemoryRequest {
  edited_content?: string;
}

export interface BatchMemoryRequest {
  memory_ids: string[];
}

export interface BatchMemoryResponse {
  success_count: number;
  failed_count: number;
  failed_ids?: string[];
}

export interface UpdateMemoryRequest {
  content?: string;
  reasoning?: string;
  application?: string;
  importance?: number;
  tags?: string[];
  /** Procedural rules only: true protects the rule from agent edits/deletes, false releases it. */
  is_user_locked?: boolean;
  /** Exact facts: deterministic hard lock against forgetting or lossy compression. */
  is_exact_fact?: boolean;
}

export interface MemoryStatsResponse {
  total_memories: number;
  by_type: Record<MemoryType, number>;
}

export interface TagStatsItem {
  tag: string;
  count: number;
}

export interface TagStatsResponse {
  tags: TagStatsItem[];
  total_tagged: number;
}

export interface CreateMemoryRequest {
  memory_type: MemoryType;
  content: string;
  importance?: number;
  tags?: string[];
  key?: string;
  value?: string;
  trigger?: string;
  action?: string;
  related_entities?: string[];
}

// ==================== API 函数 ====================

export const createMemory = async (body: CreateMemoryRequest): Promise<Memory> => {
  return apiRequest<Memory>('/memory/', {
    method: 'POST',
    body: JSON.stringify(body),
  });
};

/** `silent` keeps a failed request from raising the global error toast, for callers that render their own error state. */
export const getPendingMemories = async ({
  userId,
  silent,
}: { userId?: string; silent?: boolean } = {}): Promise<PendingMemoryListResponse> => {
  const params = new URLSearchParams();
  if (userId) {
    params.append('user_id', userId);
  }
  const qs = params.toString();
  return apiRequest<PendingMemoryListResponse>(`/memory/pending${qs ? `?${qs}` : ''}`, { silent });
};

export const approveMemory = async (memoryId: string, editedContent?: string): Promise<void> => {
  const body: ApproveMemoryRequest = {};
  if (editedContent) {
    body.edited_content = editedContent;
  }
  await apiRequest(`/memory/pending/${memoryId}/approve`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
};

export const rejectMemory = async (memoryId: string): Promise<void> => {
  await apiRequest(`/memory/pending/${memoryId}/reject`, { method: 'POST' });
};

export const batchApproveMemories = async (memoryIds: string[]): Promise<BatchMemoryResponse> => {
  return apiRequest<BatchMemoryResponse>('/memory/pending/batch/approve', {
    method: 'POST',
    body: JSON.stringify({ memory_ids: memoryIds }),
  });
};

export const batchRejectMemories = async (memoryIds: string[]): Promise<BatchMemoryResponse> => {
  return apiRequest<BatchMemoryResponse>('/memory/pending/batch/reject', {
    method: 'POST',
    body: JSON.stringify({ memory_ids: memoryIds }),
  });
};

export const getConflicts = async (): Promise<PendingMemoryListResponse> => {
  return apiRequest<PendingMemoryListResponse>('/memory/conflicts');
};

export const resolveConflict = async (
  conflictId: string,
  resolution: ConflictResolution,
  mergedContent?: string,
): Promise<void> => {
  await apiRequest(`/memory/conflicts/${conflictId}/resolve`, {
    method: 'POST',
    body: JSON.stringify({ resolution, merged_content: mergedContent }),
  });
};

export type MemorySortBy = 'created_at' | 'updated_at' | 'importance';
export type MemorySortOrder = 'asc' | 'desc';

export const getMemories = async (
  params: {
    type?: MemoryType;
    page?: number;
    pageSize?: number;
    search?: string;
    tag?: string;
    sortBy?: MemorySortBy;
    sortOrder?: MemorySortOrder;
  } = {},
): Promise<MemoryListResponse> => {
  const searchParams = new URLSearchParams();
  if (params.type) {
    searchParams.append('type', params.type);
  }
  if (params.page) {
    searchParams.append('page', params.page.toString());
  }
  if (params.pageSize) {
    searchParams.append('page_size', params.pageSize.toString());
  }
  if (params.search) {
    searchParams.append('search', params.search);
  }
  if (params.tag) {
    searchParams.append('tag', params.tag);
  }
  if (params.sortBy) {
    searchParams.append('sort_by', params.sortBy);
  }
  if (params.sortOrder) {
    searchParams.append('sort_order', params.sortOrder);
  }
  const qs = searchParams.toString();
  return apiRequest<MemoryListResponse>(`/memory/${qs ? `?${qs}` : ''}`);
};

export const updateMemory = async (
  memoryType: MemoryType,
  memoryId: string,
  updates: UpdateMemoryRequest,
): Promise<Memory> => {
  return apiRequest<Memory>(`/memory/${memoryType}/${memoryId}`, {
    method: 'PUT',
    body: JSON.stringify(updates),
  });
};

export const deleteMemory = async (
  memoryId: string,
  memoryType: MemoryType,
  permanent: boolean = false,
): Promise<void> => {
  const permQuery = permanent ? '&permanent=true' : '';
  await apiRequest(`/memory/${memoryId}?memory_type=${memoryType}${permQuery}`, {
    method: 'DELETE',
  });
};

export const deleteAllMemories = async (memoryType?: MemoryType): Promise<{ deleted_count: number }> => {
  const qs = memoryType ? `?memory_type=${memoryType}` : '';
  return apiRequest(`/memory/all${qs}`, { method: 'DELETE' });
};

/** `silent` keeps a failed request from raising the global error toast, for callers that only decorate. */
export const getMemoryStats = async ({ silent }: { silent?: boolean } = {}): Promise<MemoryStatsResponse> => {
  return apiRequest<MemoryStatsResponse>('/memory/stats', { silent });
};

export const getMemoryTags = async (limit = 20): Promise<TagStatsResponse> => {
  return apiRequest<TagStatsResponse>(`/memory/tags?limit=${limit}`);
};

export const getMemoryContext = async (): Promise<Record<string, unknown>> => {
  return apiRequest<Record<string, unknown>>('/memory/context');
};

// ==================== 导出 ====================

export interface MemoryExportResponse {
  version: number;
  data: Record<string, Record<string, unknown>[]>;
  total_count: number;
}

export const exportMemories = async (): Promise<MemoryExportResponse> => {
  return apiRequest<MemoryExportResponse>('/memory/export');
};

export const exportMemoriesMarkdown = async (): Promise<void> => {
  const response = await fetch(getApiUrl('/memory/export/markdown'), {
    credentials: 'include',
  });
  if (!response.ok) {
    throw new Error('Export markdown failed');
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  const disposition = response.headers.get('Content-Disposition');
  a.download = disposition?.match(/filename="(.+)"/)?.[1] ?? 'memories_markdown.zip';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
};

export interface SafeRulePreviewItem {
  id: string;
  content: string;
  rendered: string;
}

export const previewRulesSafe = async (params: {
  ruleIds?: string[];
  format?: 'markdown' | 'json';
}): Promise<SafeRulePreviewItem[]> => {
  const qs = new URLSearchParams();
  if (params.ruleIds?.length) {
    qs.append('rule_ids', params.ruleIds.join(','));
  }
  if (params.format) {
    qs.append('output_format', params.format);
  }
  return apiRequest<SafeRulePreviewItem[]>(`/memory/export/rules-safe/preview?${qs.toString()}`);
};

export const exportRulesSafe = async (params: { ruleIds?: string[]; format?: 'markdown' | 'json' }): Promise<void> => {
  const qs = new URLSearchParams();
  if (params.ruleIds?.length) {
    qs.append('rule_ids', params.ruleIds.join(','));
  }
  if (params.format) {
    qs.append('output_format', params.format ?? 'markdown');
  }
  const response = await fetch(getApiUrl(`/memory/export/rules-safe?${qs.toString()}`), {
    credentials: 'include',
  });
  if (!response.ok) {
    throw new Error('Export rules failed');
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  const disposition = response.headers.get('Content-Disposition');
  a.download = disposition?.match(/filename="(.+)"/)?.[1] ?? 'rules_safe.zip';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
};

export interface RateMemoryResponse {
  success: boolean;
  memory_id: string;
  score: number;
}

export const rateMemory = async (memoryId: string, score: number): Promise<RateMemoryResponse> => {
  return apiRequest<RateMemoryResponse>(`/memory/${memoryId}/rate`, {
    method: 'POST',
    body: JSON.stringify({ score }),
  });
};

export interface TasteSummaryResponse {
  style_keywords: string[];
  preference_keywords: string[];
  avoid_keywords: string[];
  current_goals?: string[];
  reply_style?: string;
  technical_depth?: string;
  proactivity?: string;
  summary: string;
  memory_count: number;
}

export const getTasteSummary = async (): Promise<TasteSummaryResponse> => {
  return apiRequest<TasteSummaryResponse>('/memory/taste-summary');
};

export const updateMemoryStatus = async (memoryId: string, status: MemoryStatusType): Promise<Memory> => {
  return apiRequest<Memory>(`/memory/${memoryId}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ status }),
  });
};

// ==================== Trash (Soft Delete) ====================

export const getArchivedMemories = async (
  params: { type?: MemoryType; page?: number; pageSize?: number } = {},
): Promise<MemoryListResponse> => {
  const searchParams = new URLSearchParams();
  if (params.type) {
    searchParams.append('type', params.type);
  }
  if (params.page) {
    searchParams.append('page', params.page.toString());
  }
  if (params.pageSize) {
    searchParams.append('page_size', params.pageSize.toString());
  }
  const qs = searchParams.toString();
  return apiRequest<MemoryListResponse>(`/memory/trash${qs ? `?${qs}` : ''}`);
};

export const restoreMemory = async (memoryId: string): Promise<Memory> => {
  return apiRequest<Memory>(`/memory/trash/${memoryId}/restore`, {
    method: 'POST',
  });
};

export const purgeMemory = async (memoryId: string): Promise<void> => {
  await apiRequest(`/memory/trash/${memoryId}/purge`, {
    method: 'DELETE',
  });
};

// ==================== Working State ====================

export interface WorkingStateResponse {
  content: string | null;
  updated_at: string | null;
  ttl_days: number;
  expired: boolean;
}

/** `silent` keeps a failed request from raising the global error toast, for callers that only decorate. */
export const getWorkingState = async ({ silent }: { silent?: boolean } = {}): Promise<WorkingStateResponse> => {
  return apiRequest<WorkingStateResponse>('/memory/working-state', { silent });
};

export const updateWorkingState = async (content: string): Promise<WorkingStateResponse> => {
  return apiRequest<WorkingStateResponse>('/memory/working-state', {
    method: 'PUT',
    body: JSON.stringify({ content }),
  });
};

export const clearWorkingState = async (): Promise<WorkingStateResponse> => {
  return apiRequest<WorkingStateResponse>('/memory/working-state', {
    method: 'DELETE',
  });
};
