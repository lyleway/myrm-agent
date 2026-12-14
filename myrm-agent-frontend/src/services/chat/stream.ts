import { apiRequest, fetchWithTimeout } from '@/lib/api';
import type { ActionMode, ModelSelection } from '@/store/chat/types';
import { requestManager } from '@/lib/utils/requestManager';
import type { MentionReferencePayload } from './references';

interface AgentConfigPayload {
  skill_ids: string[];
  enabled_builtin_tools: string[];
  browser_source?: string;
  kanban_default_board_id?: string;
}

interface MigrationReadinessAnchorPayload {
  import_batch_id: string;
  readiness_status: 'ready' | 'warning' | 'critical';
}

export interface StreamRequestBody {
  query: string | object[];
  message_id: string;
  chat_id: string;
  action_mode: ActionMode;
  active_moa_preset_id?: string | null;
  auto_moa_reasoning?: boolean;
  auto_moa_preset_id?: string | null;
  search_depth?: 'normal' | 'deep';
  reasoning_display_mode?: 'off' | 'collapsed' | 'inline';
  model_selection?: ModelSelection;
  timezone: string;
  timestamp?: number;
  locale?: string;
  agent_id?: string;
  migration_readiness_anchor?: MigrationReadinessAnchorPayload;
  ephemeral_subagents?: Record<string, unknown>;
  user_instructions?: string;
  lite_model_selection?: ModelSelection;
  fallback_lite_model_selection?: ModelSelection;
  safety_fallback_model_selection?: ModelSelection;
  filter_model_selection?: ModelSelection;
  fallback_model_selection?: ModelSelection;
  fallback_filter_model_selection?: ModelSelection;
  light_model_selection?: ModelSelection;
  fallback_light_model_selection?: ModelSelection;
  reasoning_model_selection?: ModelSelection;
  fallback_reasoning_model_selection?: ModelSelection;
  vision_fallback_model_selection?: ModelSelection;
  mcp_cfg?: object[];
  fetch_raw_webpage?: boolean;
  enable_memory?: boolean;
  memory_require_confirmation?: boolean;
  enable_memory_auto_extraction?: boolean;
  agent_config?: AgentConfigPayload;
  force_external_agent?: string;
  /** 同意把本对话更早的消息交给 `force_external_agent` 指定的外部 Agent（对话里从未用过它时才需要）。 */
  external_history?: boolean;
  privacy_enabled?: boolean;
  privacy_s2_action?: string;
  privacy_s3_action?: string;
  privacy_routing?: object;
  privacy_custom_keywords_s2?: string[];
  privacy_custom_keywords_s3?: string[];
  privacy_custom_patterns_s2?: string[];
  privacy_custom_patterns_s3?: string[];
  privacy_sensitive_tools_s2?: string[];
  privacy_sensitive_tools_s3?: string[];
  privacy_deep_scan?: boolean;
  user_id?: string;
  sibling_group_id?: string;
  regenerate_instruction?: string;
  goal?: {
    max_tokens?: number;
    max_usd?: number;
    max_time_seconds?: number;
    max_turns?: number;
    convergence_window?: number;
    loop_on_pause?: boolean;
    checkpoint_mode?: string;
    acceptance_criteria?: Array<Record<string, unknown>>;
    constraints?: string[];
    protected_paths?: string[];
  };
  mention_references?: MentionReferencePayload[];
  mentioned_agent_ids?: string[];
  /** The passage the user selected in an earlier message, which the model reads as context for this message only. */
  quote?: string;
  resume_value?: unknown;
}

/**
 * 创建 AI 搜索流式请求（SSE）。
 * SSE 流式连接的生命周期由 AbortController 控制（用户取消），不设置超时。
 */
export const createAISearchStream = async (
  requestBody: StreamRequestBody,
  abortController?: AbortController,
): Promise<Response> => {
  const controller = abortController || new AbortController();
  requestManager.registerRequest(controller);

  const endpoint = '/agents/agent-stream';

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };

  if (requestBody.chat_id) {
    headers['X-Chat-ID'] = requestBody.chat_id;
  }

  const fetchOptions: RequestInit = {
    method: 'POST',
    headers,
    body: JSON.stringify(requestBody),
    signal: controller.signal,
  };

  try {
    return await fetchWithTimeout(endpoint, fetchOptions, 0);
  } finally {
    requestManager.unregisterRequest(controller);
  }
};

/**
 * 取消正在运行的Agent请求
 *
 * @param messageId - 要取消的消息ID
 * @returns 取消操作的响应
 */
export const cancelAgentRequest = async (messageId: string): Promise<{ cancelled: boolean }> => {
  return apiRequest(`/agents/agent/${messageId}/cancel`, {
    method: 'POST',
  });
};

/**
 * Cancel the active agent run for a chat (mobile remote / no workspace pane).
 */
export const cancelActiveChatAgent = async (chatId: string): Promise<{ cancelled: boolean; chat_id: string }> => {
  const { isMobileRemoteSurface, mobileRemotePost } = await import('@/lib/mobileRemote');
  if (isMobileRemoteSurface()) {
    return mobileRemotePost<{ cancelled: boolean; chat_id: string }>(`/api/v1/agents/chats/${chatId}/cancel`, {});
  }
  return apiRequest(`/agents/chats/${chatId}/cancel`, {
    method: 'POST',
  });
};

export type ChatTurnPrewarmRequest = {
  agentId?: string | null;
  actionMode?: string;
  incognitoMode?: boolean;
};

export const startChatTurnPrewarm = async (
  chatId: string,
  request: ChatTurnPrewarmRequest,
): Promise<{ started: boolean; chat_id: string }> => {
  const { isMobileRemoteSurface, mobileRemotePost } = await import('@/lib/mobileRemote');
  const body = {
    agent_id: request.agentId ?? null,
    action_mode: request.actionMode ?? 'agent',
    incognito_mode: request.incognitoMode ?? false,
  };
  if (isMobileRemoteSurface()) {
    return mobileRemotePost<{ started: boolean; chat_id: string }>(`/api/v1/agents/chats/${chatId}/prewarm`, body);
  }
  return apiRequest(`/agents/chats/${chatId}/prewarm`, {
    method: 'POST',
    body: JSON.stringify(body),
    silent: true,
  });
};

export const cancelChatTurnPrewarm = async (
  chatId: string,
  agentId?: string | null,
): Promise<{ cancelled: boolean; chat_id: string }> => {
  const { isMobileRemoteSurface, mobileApiRequest } = await import('@/lib/mobileRemote');
  const query = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : '';
  if (isMobileRemoteSurface()) {
    return mobileApiRequest<{ cancelled: boolean; chat_id: string }>(`/api/v1/agents/chats/${chatId}/prewarm${query}`, {
      method: 'DELETE',
    });
  }
  return apiRequest(`/agents/chats/${chatId}/prewarm${query}`, {
    method: 'DELETE',
    silent: true,
  });
};

/**
 * Submit the user's response to an orchestrator plan confirmation gate.
 * @param action - "confirm" (use as-is), "edit" (use modified plan), "skip" (skip gate)
 */
export const submitPlanConfirmResponse = async (
  messageId: string,
  action: 'confirm' | 'edit' | 'skip',
  modifiedPlan?: string,
): Promise<void> => {
  await apiRequest('/agents/plan-confirm-response', {
    method: 'POST',
    body: JSON.stringify({ messageId, action, modifiedPlan }),
  });
};

/**
 * Submit user's answer to a Dynamic Workflow mid-run human gate.
 */
export const submitHumanGateResponse = async (messageId: string, answer: string): Promise<void> => {
  await apiRequest('/agents/human-gate-response', {
    method: 'POST',
    body: JSON.stringify({ messageId, answer }),
  });
};

/**
 * Resume a General Agent plan confirmation interrupt via the main SSE stream.
 * Uses the same resume_value mechanism as tool approval. Rejects when the request cannot be sent, so the card never
 * reads an unsent answer as confirmed; rejects with `ApprovalAlreadyResolvedError` when the plan was already answered.
 */
export const resumePlanConfirmStream = async (
  messageId: string,
  resumeValue: Record<string, unknown>,
): Promise<void> => {
  const { default: useChatStore } = await import('@/store/useChatStore');
  const chatState = useChatStore.getState();
  if (!chatState.chatId) {
    throw new Error('Plan confirm resume needs an open chat');
  }

  const { getModelSelection, getLiteModelSelection } = await import('@/store/chat/messageRequest');
  const { getBrowserTimezone } = await import('@/lib/utils/messageUtils');

  const modelSelection = getModelSelection(chatState.actionMode, chatState.agentConfig);
  if (!modelSelection) {
    throw new Error('Plan confirm resume needs a selected model');
  }

  const liteModelSelection = getLiteModelSelection();

  const requestBody = {
    query: '',
    message_id: messageId,
    chat_id: chatState.chatId,
    action_mode: chatState.actionMode,
    resume_value: resumeValue,
    model_selection: modelSelection,
    timezone: getBrowserTimezone(),
    ...(liteModelSelection && { lite_model_selection: liteModelSelection }),
    ...(chatState.agentConfig && {
      agent_config: {
        skill_ids: chatState.agentConfig.selectedSkillIds,
        enabled_builtin_tools: chatState.agentConfig.enabledBuiltinTools ?? [],
      },
    }),
  };

  const { AgentBusyError, ApprovalAlreadyResolvedError, isAgentBusySseEvent } =
    await import('@/store/chat/streamErrors');
  const response = await createAISearchStream(requestBody, chatState.abortController || undefined);
  if (!response.ok) {
    if (response.status === 409) {
      throw new ApprovalAlreadyResolvedError();
    }
    throw new Error(`Plan confirm resume failed: HTTP ${response.status}`);
  }

  const { handleMessageStream } = await import('@/store/chat/messageStreamHandler');
  const { AdaptiveScheduler } = await import('@/store/chat/adaptiveScheduler');
  const reader = response.body?.getReader();
  const decoder = new TextDecoder();
  if (!reader) {
    throw new Error('Plan confirm resume stream has no body');
  }

  const sources: import('@/store/chat/types').Source[] = [];
  const scheduler = new AdaptiveScheduler();
  let added = false;
  let recievedMessage = '';

  const streamState = {
    messages: chatState.messages,
    messageAppeared: chatState.messageAppeared,
    loading: chatState.loading,
    scheduler,
  };

  const setMessagesAdapter = (
    updater: (state: import('@/store/chat/messageStreamHandler').StreamMutableState) => void,
  ) => {
    useChatStore.setState((draft) => {
      updater(draft);
    });
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    const chunk = decoder.decode(value, { stream: true });
    const lines = chunk.split('\n').filter((line) => line.trim().startsWith('data:'));
    for (const line of lines) {
      try {
        const json = JSON.parse(line.replace(/^data:\s*/, ''));
        if (isAgentBusySseEvent(json as { type: string } & Record<string, unknown>)) {
          throw new AgentBusyError('Agent is busy processing another request for this session.');
        }
        const result = await handleMessageStream(json, '', sources, added, recievedMessage, streamState, {
          setMessages: setMessagesAdapter,
          setMessageAppeared: chatState.setMessageAppeared || (() => {}),
          setLoading: chatState.setLoading || (() => {}),
          _processSuggestions: chatState._processSuggestions || (async () => {}),
          scheduleAutoSave: chatState.scheduleAutoSave || (() => {}),
        });
        added = result.added;
        recievedMessage = result.recievedMessage;
      } catch (error) {
        if (error instanceof AgentBusyError) {
          throw error;
        }
        console.error('[PLAN_CONFIRM] Stream parse error:', error);
      }
    }
  }

  scheduler.flush();
  scheduler.cancel();

  const { finalizeAgentStreamTurn } = await import('@/store/chat/chatAgentSessionRestore');
  await finalizeAgentStreamTurn(chatState.chatId);
};
