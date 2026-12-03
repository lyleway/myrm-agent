import { apiRequest } from '@/lib/api';
import type { ExportData } from '@/lib/utils/chat-export';
import { Message } from '@/store/chat/types';
import { requestManager } from '@/lib/utils/requestManager';
import { parseServerTimestamp } from '@/lib/utils/timeUtils';
import type { TurnOutlineItem } from './chat/trajectory';

// Chat REST client by concern; this module stays the one import path for all of it.
export * from './chat/branching';
export * from './chat/references';
export * from './chat/sharing';
export * from './chat/stream';
export * from './chat/trajectory';
export * from './chat/workspace';

export interface ChatItem {
  id: string;
  title: string;
  firstMessage: string;
  lastMessage: string;
  actionMode: string;
  source: string;
  isCompacted?: boolean;
  isPinned?: boolean;
  pinOrder?: number;
  projectId?: string | null;
  tags?: string[];
  updatedAt: Date;
  createdAt: Date;
}

export interface PaginationInfo {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface ChatHistoryResponse {
  items: ChatItem[];
  pagination: PaginationInfo;
}

/**
 * 获取聊天历史列表（支持分页、来源、项目和多维度标签过滤）
 */
export const getChatHistory = async (
  page: number = 1,
  pageSize: number = 20,
  source?: string,
  projectId?: string | null,
  keyword?: string,
  tags?: string[],
  matchMode: 'any' | 'all' = 'any',
): Promise<ChatHistoryResponse> => {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (source) {
    params.set('source', source);
  }
  if (projectId) {
    params.set('project_id', projectId);
  }
  if (projectId === null) {
    params.set('unassigned', 'true');
  }
  if (keyword) {
    params.set('keyword', keyword);
  }
  if (tags && tags.length > 0) {
    tags.forEach((tag) => params.append('tags', tag));
    params.set('match_mode', matchMode);
  }
  const data = (await apiRequest(`/chats?${params}`)) as {
    items?: unknown[];
    pagination?: PaginationInfo;
  };

  // 从新的响应格式中提取数据
  const items = data.items || [];
  const pagination = data.pagination || {
    page: 1,
    page_size: pageSize,
    total: 0,
    total_pages: 0,
    has_next: false,
    has_prev: false,
  };

  const chatItems = (items as Record<string, unknown>[]).map((chat) => ({
    id: chat.id as string,
    title: (chat.title || chat.firstMessage || 'Untitled Chat') as string,
    firstMessage: (chat.firstMessage || '') as string,
    lastMessage: (chat.lastMessage || '') as string,
    actionMode: (chat.actionMode || 'fast') as string,
    source: (chat.source || 'web') as string,
    isCompacted: Boolean(chat.isCompacted),
    isPinned: Boolean(chat.isPinned),
    pinOrder: (chat.pinOrder as number) || 0,
    projectId: (chat.projectId as string | null) ?? null,
    tags: Array.isArray(chat.tags) ? (chat.tags as string[]) : [],
    updatedAt: parseServerTimestamp((chat.updated_at || chat.created_at) as string),
    createdAt: parseServerTimestamp((chat.created_at || chat.updated_at) as string),
  }));

  return {
    items: chatItems,
    pagination,
  };
};

/** 获取最近聊天历史列表，返回 ChatItem 数组。 */
export const getChatHistoryLegacy = async (): Promise<ChatItem[]> => {
  const response = await getChatHistory(1, 50); // 默认获取前50条
  return response.items;
};

/**
 * 更新会话的多维度层级标签 (Item 156)
 */
export const updateChatTags = async (chatId: string, tags: string[]): Promise<{ chatId: string; tags: string[] }> => {
  return apiRequest(`/chats/${chatId}/tags`, {
    method: 'PATCH',
    body: JSON.stringify({ tags }),
  });
};

/**
 * 获取聊天元数据（不含消息）
 */
export const getChatDetail = async (
  chatId: string,
  silent: boolean = false,
): Promise<{
  chat: {
    id: string;
    title: string | null;
    actionMode: string;
    activeMoaPresetId?: string | null;
    agent_id: string | null;
    is_incognito: boolean;
    compacted_summary: string | null;
    compacted_before_id: string | null;
    workspace_dir: string | null;
    session_loaded_skill_names: string[] | null;
    session_access_roots: Array<{
      path: string;
      writable: boolean;
      label?: string;
      source?: string;
    }> | null;
    created_at: string;
    updated_at: string;
  };
  message_count: number;
  turn_outline: TurnOutlineItem[];
}> => {
  return apiRequest(`/chats/${chatId}`, { silent });
};

/**
 * Set or clear session-level skill override for a chat.
 * Pass null to clear the override (revert to agent defaults).
 */
export const updateSessionSkills = async (
  chatId: string,
  skillNames: string[] | null,
): Promise<{ session_loaded_skill_names: string[] | null }> => {
  return apiRequest(`/chats/${chatId}/session-skills`, {
    method: 'PATCH',
    body: JSON.stringify({ skill_names: skillNames }),
  });
};

/** Persist session MoA preset for a chat (null clears). Skipped for incognito on server. */
export const updateChatActiveMoaPreset = async (
  chatId: string,
  presetId: string | null,
): Promise<{ active_moa_preset_id: string | null }> => {
  return apiRequest(`/chats/${chatId}/active-moa-preset`, {
    method: 'PATCH',
    body: JSON.stringify({ active_moa_preset_id: presetId }),
  });
};

/**
 * Update per-chat working directory
 */
export const updateChatWorkspaceDir = async (
  chatId: string,
  workspaceDir: string | null,
): Promise<{ workspace_dir: string | null }> => {
  return apiRequest(`/chats/${chatId}/workspace`, {
    method: 'PATCH',
    body: JSON.stringify({ workspace_dir: workspaceDir }),
  });
};

/** Re-run memory extraction for the latest user/assistant turn in a chat. */
export const retryChatMemoryExtract = async (
  chatId: string,
): Promise<{ status: 'scheduled' | 'already_in_flight'; chat_id: string }> => {
  return apiRequest(`/chats/${chatId}/memory/retry-extract`, {
    method: 'POST',
  });
};

export interface CursorPage {
  messages: Message[];
  has_more: boolean;
  next_cursor: string | null;
}

/**
 * Cursor-paginated message loading
 */
export const getMessages = async (
  chatId: string,
  options?: { before?: string; limit?: number; silent?: boolean },
): Promise<CursorPage> => {
  const params = new URLSearchParams();
  if (options?.before) {
    params.set('before', options.before);
  }
  if (options?.limit) {
    params.set('limit', String(options.limit));
  }
  const qs = params.toString();
  return apiRequest(`/chats/${chatId}/messages${qs ? `?${qs}` : ''}`, { silent: options?.silent });
};

/**
 * 获取后续建议（搜索模式和 Agent 模式通用）
 *
 * 后端从 UserConfig 表读取 filter model 配置。
 */
export const getSuggestions = async (
  chatHistory: [string, string][],
  abortController?: AbortController,
): Promise<string[]> => {
  const controller = abortController || new AbortController();
  requestManager.registerRequest(controller);

  try {
    const data = (await apiRequest('/agents/suggestions', {
      method: 'POST',
      body: JSON.stringify({ chat_history: chatHistory }),
      signal: controller.signal,
    })) as { suggestions?: string[] };

    return data.suggestions || [];
  } finally {
    requestManager.unregisterRequest(controller);
  }
};

/**
 * 更新聊天标题
 */
export const updateChatTitle = async (chatId: string, title: string): Promise<void> => {
  await apiRequest(`/chats/${chatId}/title`, {
    method: 'PUT',
    body: JSON.stringify({ title }),
  });
};

/**
 * 删除聊天
 */
export const deleteChat = async (chatId: string): Promise<void> => {
  await apiRequest(`/chats/${chatId}`, {
    method: 'DELETE',
  });
};

export const batchDeleteChats = async (ids: string[]): Promise<{ deleted: number; failed: number }> => {
  const data = await apiRequest('/chats/batch-delete', {
    method: 'POST',
    body: JSON.stringify({ ids }),
  });
  return data as { deleted: number; failed: number };
};

export interface ExportChatOptions {
  redactSecrets?: boolean;
}

/**
 * Fetch all chat data for export (metadata + messages).
 */
export const exportChat = async (chatId: string, options?: ExportChatOptions): Promise<ExportData> => {
  const params = new URLSearchParams();
  if (options?.redactSecrets !== undefined) {
    params.set('redact_secrets', String(options.redactSecrets));
  }
  const query = params.toString();
  const url = query ? `/chats/${chatId}/export?${query}` : `/chats/${chatId}/export`;
  return apiRequest(url) as Promise<ExportData>;
};

/**
 * 生成聊天标题
 *
 * API Key 不经 HTTP 传输，后端从 UserConfig 表读取 filter model 配置。
 */
export const generateChatTitle = async (messages: Message[], abortController?: AbortController): Promise<string> => {
  const controller = abortController || new AbortController();
  requestManager.registerRequest(controller);

  try {
    const data = (await apiRequest('/chats/generate-title', {
      method: 'POST',
      body: JSON.stringify({ messages }),
      signal: controller.signal,
    })) as { title?: string };

    return data.title || 'Untitled Chat';
  } finally {
    requestManager.unregisterRequest(controller);
  }
};

/** Wire format of a message persisted in the pre-compaction workspace backup. */
export interface ArchivedChatMessage {
  id: string;
  role: string;
  content: string;
  created_at: string | null;
}

/**
 * Retrieve all archived messages from the workspace backup files.
 */
export const getChatArchive = async (chatId: string): Promise<{ messages: ArchivedChatMessage[] }> => {
  return apiRequest(`/chats/${chatId}/archive`);
};

/**
 * Update the compacted summary for a chat (Intervention API).
 */
export const updateCompactionSummary = async (chatId: string, summary: string): Promise<void> => {
  await apiRequest(`/chats/${chatId}/compaction/summary`, {
    method: 'PUT',
    body: JSON.stringify({ summary }),
  });
};

export type CatchupStatus = 'completed' | 'running' | 'waiting_for_approval' | 'error' | 'stopped';
export type CatchupNeed = 'approval' | 'error' | 'question';

export interface CatchupBrief {
  chat_id: string;
  /** Empty when the chat has no title yet; the UI supplies the localized placeholder. */
  chat_title: string;
  updated_at: string;
  last_user_prompt: string;
  /** Bounded opening of the latest agent reply. */
  result_preview: string;
  files_touched: string[];
  tool_counts: Record<string, number>;
  needs_from_user: CatchupNeed | null;
  status: CatchupStatus;
}

export interface CatchupResponse {
  briefs: CatchupBrief[];
}

/**
 * Fetch a brief for every chat the user has not caught up with.
 */
export const getCatchupBriefs = async (): Promise<CatchupResponse> => {
  return apiRequest(`/chats/catchup?t=${Date.now()}`);
};

/**
 * Record the user's presence in a chat. `silent` suppresses the error toast for background stamping.
 */
export const markChatAsRead = async (chatId: string, options: { silent?: boolean } = {}): Promise<void> => {
  await apiRequest(`/chats/${chatId}/read`, {
    method: 'POST',
    silent: options.silent,
  });
};

// ── Pinned Threads ──────────────────────────────────────────────

export const pinChat = async (chatId: string): Promise<{ isPinned: boolean; pinOrder: number }> => {
  return apiRequest(`/chats/${chatId}/pin`, { method: 'PATCH' });
};

export const unpinChat = async (chatId: string): Promise<void> => {
  await apiRequest(`/chats/${chatId}/unpin`, { method: 'PATCH' });
};

export const reorderPinnedChats = async (items: { id: string; pin_order: number }[]): Promise<void> => {
  await apiRequest('/chats/pin-reorder', {
    method: 'PUT',
    body: JSON.stringify({ items }),
    headers: { 'Content-Type': 'application/json' },
  });
};
