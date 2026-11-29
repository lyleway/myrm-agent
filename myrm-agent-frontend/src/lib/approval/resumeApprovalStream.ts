import { toast } from 'sonner';

import type { ToolApprovalRequest } from '@/store/chat/types';
import type { DrawerResumeValue } from '@/lib/approval/approvalDecision';
import { AdaptiveScheduler } from '@/store/chat/adaptiveScheduler';
import type { StreamHandlerState, StreamMutableState } from '@/store/chat/messageStreamHandler';
import {
  getModelSelection,
  getLiteModelSelection,
  getFallbackModelSelection,
  getFallbackLiteModelSelection,
  resolveEffectiveAgentId,
} from '@/store/chat/messageRequest';
import { getBrowserTimezone } from '@/lib/utils/messageUtils';
import {
  AgentBusyError,
  ApprovalAlreadyResolvedError,
  RiskBlockedError,
  isAgentBusySseEvent,
} from '@/store/chat/streamErrors';

/**
 * [INPUT] ToolApprovalRequest anchor + resume decisions payload
 * [OUTPUT] SSE stream resume via createAISearchStream
 * [POS] Single source for approval resume used by hook bulk/single paths
 */

export type {
  ApprovalDecision,
  ResumeDecisionsPayload,
  ToolApprovalResolveExtra,
} from '@/lib/approval/approvalDecision';
export { buildApprovalDecision } from '@/lib/approval/approvalDecision';

export async function resumeApprovalStream(
  request: ToolApprovalRequest,
  resumeValue: DrawerResumeValue,
  resumeErrorMessage: string,
): Promise<void> {
  const { default: useChatStore } = await import('@/store/useChatStore');
  const chatState = useChatStore.getState();

  const modelSelection = getModelSelection(request.actionMode, chatState.agentConfig);
  const liteModelSelection = getLiteModelSelection();
  const fallbackModelSelection = getFallbackModelSelection(request.actionMode, chatState.agentConfig);
  const fallbackLiteModelSelection = getFallbackLiteModelSelection();
  // Only the open chat's agent is known here: a card answered for another chat resumes without naming one, rather
  // than running that chat's turn as the agent of the chat on screen.
  const agentId =
    request.chatId === chatState.chatId
      ? resolveEffectiveAgentId(request.actionMode, chatState.agentConfig)
      : undefined;

  if (!modelSelection) {
    toast.error(resumeErrorMessage);
    throw new Error('Missing model selection for approval resume');
  }

  const { createAISearchStream } = await import('@/services/chat');
  const requestBody = {
    query: '',
    message_id: request.messageId,
    chat_id: request.chatId,
    action_mode: request.actionMode,
    // The interrupt the card was announced for: the answer settles that interrupt only, never a later one.
    resume_value: request.interruptId ? { ...resumeValue, interruptId: request.interruptId } : resumeValue,
    model_selection: modelSelection,
    timezone: getBrowserTimezone(),
    // The resumed turn runs as the agent that asked: its wiki, memory and security profile follow the agent id.
    ...(agentId && { agent_id: agentId }),
    ...(liteModelSelection && { lite_model_selection: liteModelSelection }),
    ...(fallbackModelSelection && { fallback_model_selection: fallbackModelSelection }),
    ...(fallbackLiteModelSelection && {
      fallback_lite_model_selection: fallbackLiteModelSelection,
    }),
    ...(chatState.agentConfig && {
      agent_config: {
        skill_ids: chatState.agentConfig.selectedSkillIds,
        enabled_builtin_tools: chatState.agentConfig.enabledBuiltinTools ?? [],
      },
    }),
  };

  const response = await createAISearchStream(requestBody, chatState.abortController || undefined);

  if (!response.ok) {
    if (response.status === 409) {
      throw new ApprovalAlreadyResolvedError();
    }
    throw new Error(`Approval resume failed: HTTP ${response.status}`);
  }

  const { handleMessageStream } = await import('@/store/chat/messageStreamHandler');
  const reader = response.body?.getReader();
  const decoder = new TextDecoder();

  if (!reader) {
    console.error('[APPROVAL] No response body');
    throw new Error('Approval resume stream has no body');
  }

  let added = false;
  let recievedMessage = '';
  const sources: import('@/store/chat/types').Source[] = [];
  const scheduler = new AdaptiveScheduler();
  const streamState: StreamHandlerState = {
    chatId: chatState.chatId,
    actionMode: request.actionMode,
    messages: chatState.messages,
    messageAppeared: chatState.messageAppeared,
    loading: chatState.loading,
    scheduler,
  };

  const setMessagesAdapter = (updater: (state: StreamMutableState) => void) => {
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
        // A held reason leaves the approval pending: the risk event has shown its notice and the card keeps its text.
        if (error instanceof AgentBusyError || error instanceof RiskBlockedError) {
          throw error;
        }
        console.error('[APPROVAL] Stream parse error:', error);
      }
    }
  }

  scheduler.flush();
  scheduler.cancel();

  const { finalizeAgentStreamTurn } = await import('@/store/chat/chatAgentSessionRestore');
  await finalizeAgentStreamTurn(request.chatId);
}
