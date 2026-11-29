/**
 * Conversation Fork API Client
 *
 * Provides API wrappers for conversation forking endpoints.
 */

import { apiRequest } from '@/lib/api';
import type { IsolationWire } from './sessionWorktreeTypes';

export type ForkMode = 'full_clone' | 'acceptance_verifier';

/**
 * Fork conversation request parameters
 */
export interface ForkConversationRequest {
  message_index: number;
  new_title?: string;
  fork_mode?: ForkMode;
  acceptance_scope?: string;
  isolate_workspace?: boolean;
}

export interface ForkOptions {
  /** Defaults to a regular branch that keeps the whole conversation. */
  mode?: ForkMode;
  /** What an acceptance fork audits; ignored by a regular branch. */
  acceptanceScope?: string;
  /** Cut the branch copies of its own of the repositories the conversation works in (regular branches only). */
  isolateWorkspace?: boolean;
}

/**
 * Fork conversation response
 */
export interface ForkConversationResponse {
  success: boolean;
  data: {
    new_chat_id: string;
    parent_chat_id: string;
    fork_point: number;
    /** The copies the branch works in, when it has any. */
    isolation: IsolationWire | null;
  };
}

/**
 * Fork info response
 */
export interface ForkInfoResponse {
  success: boolean;
  data: {
    parent_chat_id: string | null;
    fork_point: number | null;
    root_chat_id?: string | null;
    depth?: number;
    children: Array<{
      chat_id: string;
      title: string;
      created_at: string;
    }>;
  };
}

/**
 * Fork conversation from specific message index.
 * Silent: every caller words its own failure in the user's language, which the global toast would repeat in the server's English.
 */
export async function forkConversation(
  chatId: string,
  messageIndex: number,
  newTitle?: string,
  options: ForkOptions = {},
): Promise<ForkConversationResponse> {
  const request: ForkConversationRequest = {
    message_index: messageIndex,
    new_title: newTitle,
    fork_mode: options.mode ?? 'full_clone',
    acceptance_scope: options.acceptanceScope,
    isolate_workspace: options.isolateWorkspace,
  };
  return apiRequest<ForkConversationResponse>(`/chats/${chatId}/fork`, {
    method: 'POST',
    body: JSON.stringify(request),
    silent: true,
  });
}

/**
 * Get fork relationship information.
 * Silent: the only reader is a header link that simply stays hidden when the read fails.
 */
export async function getForkInfo(chatId: string): Promise<ForkInfoResponse> {
  return apiRequest<ForkInfoResponse>(`/chats/${chatId}/fork-info`, { silent: true });
}
