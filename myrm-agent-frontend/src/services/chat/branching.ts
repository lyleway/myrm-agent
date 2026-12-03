import { apiRequest } from '@/lib/api';

export const getContextPins = async (chatId: string): Promise<{ files: string[] }> => {
  const response = (await apiRequest(`/chats/${chatId}/context/pins`, { silent: true })) as {
    files: string[];
  };
  return { files: response.files ?? [] };
};

export interface ContextBranchRecord {
  branch_id: string;
  label: string;
  snapshot_path: string;
  created_at: string;
}

export const listContextBranches = async (chatId: string): Promise<ContextBranchRecord[]> => {
  const response = (await apiRequest(`/chats/${chatId}/context/branches`, { silent: true })) as {
    branches: ContextBranchRecord[];
  };
  return response.branches ?? [];
};

export const createContextBranch = async (
  chatId: string,
  payload: { snapshot_path: string; label?: string },
): Promise<ContextBranchRecord> => {
  return (await apiRequest(`/chats/${chatId}/context/branches`, {
    method: 'POST',
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  })) as ContextBranchRecord;
};

export interface BranchForkResult {
  new_chat_id: string;
  parent_chat_id: string;
  branch_id: string;
  message_count: number;
}

export const forkContextBranch = async (
  chatId: string,
  branchId: string,
  newTitle?: string,
): Promise<BranchForkResult> => {
  const body = newTitle ? JSON.stringify({ new_title: newTitle }) : undefined;
  return (await apiRequest(`/chats/${chatId}/context/branches/${branchId}/fork`, {
    method: 'POST',
    timeout: 120000,
    ...(body ? { body, headers: { 'Content-Type': 'application/json' } } : {}),
  })) as BranchForkResult;
};

export const setContextPins = async (chatId: string, files: string[]): Promise<{ files: string[] }> => {
  return (await apiRequest(`/chats/${chatId}/context/pins`, {
    method: 'PUT',
    body: JSON.stringify({ files }),
    headers: { 'Content-Type': 'application/json' },
  })) as { files: string[] };
};

export const focusFlushChat = async (chatId: string): Promise<{ cleared: boolean }> => {
  return (await apiRequest(`/chats/${chatId}/messages`, {
    method: 'DELETE',
  })) as { cleared: boolean };
};

export interface RegenerateResult {
  success: boolean;
  query: string;
  sibling_group_id: string;
  instruction?: string | null;
}

/**
 * Regenerate: mark old assistant messages as inactive siblings and return the query.
 */
export const regenerateLastTurn = async (chatId: string, instruction?: string): Promise<RegenerateResult> => {
  return (await apiRequest(`/chats/${chatId}/regenerate`, {
    method: 'POST',
    body: JSON.stringify(instruction ? { instruction } : {}),
  })) as RegenerateResult;
};

/**
 * Switch the active sibling in a sibling group.
 */
export const switchSibling = async (
  chatId: string,
  siblingGroupId: string,
  targetMessageId: string,
): Promise<{ success: boolean }> => {
  return (await apiRequest(`/chats/${chatId}/switch-sibling`, {
    method: 'POST',
    body: JSON.stringify({ sibling_group_id: siblingGroupId, target_message_id: targetMessageId }),
  })) as { success: boolean };
};

export interface SiblingInfo {
  id: string;
  is_active: boolean;
  created_at: string;
}

/**
 * Get all siblings in a group.
 */
export const getSiblings = async (chatId: string, siblingGroupId: string): Promise<{ siblings: SiblingInfo[] }> => {
  return (await apiRequest(`/chats/${chatId}/siblings/${siblingGroupId}`)) as { siblings: SiblingInfo[] };
};

export interface TruncateResult {
  success: boolean;
  deleted_count: number;
}

export interface RewindResult {
  success: boolean;
  deleted_count: number;
  composer_text: string;
  message_index: number;
  goal_paused: boolean;
  reverted_files?: string[];
  file_warnings?: string[];
  skipped_files?: string[];
}

/**
 * Truncate: delete a message and everything after it.
 * Used by edit-resend to sync backend before re-sending the edited message. Silent: the caller decides what the
 * user is told, so a failure is not also reported by the request layer.
 */
export const truncateAfterMessage = async (chatId: string, messageId: string): Promise<TruncateResult> => {
  return (await apiRequest(`/chats/${chatId}/truncate-after`, {
    method: 'POST',
    body: JSON.stringify({ message_id: messageId }),
    silent: true,
  })) as TruncateResult;
};

/**
 * Rewind conversation to before a user message and seed the composer.
 * scope: "conversation" (messages only) or "both" (also revert file changes).
 * Silent: the caller decides what the user is told, so a failure is not also reported by the request layer.
 */
export const rewindToMessage = async (
  chatId: string,
  messageId: string,
  scope: 'conversation' | 'both' = 'conversation',
): Promise<{ data: RewindResult } & RewindResult> => {
  return (await apiRequest(`/chats/${chatId}/rewind`, {
    method: 'POST',
    body: JSON.stringify({ message_id: messageId, scope }),
    silent: true,
  })) as { data: RewindResult } & RewindResult;
};
