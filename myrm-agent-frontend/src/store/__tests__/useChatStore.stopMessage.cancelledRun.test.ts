/** @vitest-environment jsdom */
/**
 * stopMessage must leave the stopped run finished on the page.
 *
 * Real scenario: the user presses Stop while a turn streams. Stop aborts the event stream at once, so the cancel and
 * completion events the server sends afterwards never reach the page. Unless stopMessage writes the cancelled step and
 * status itself, the stopped run shows neither the cancelled step nor the stopped notice until the chat is reloaded.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

import useChatStore from '@/store/useChatStore';
import useWorkspaceStore from '@/store/useWorkspaceStore';
import type { Message } from '@/store/chat/types';

vi.mock('@/services/chat', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/chat')>();
  return {
    ...actual,
    cancelAgentRequest: vi.fn().mockResolvedValue(undefined),
    cancelActiveChatAgent: vi.fn().mockResolvedValue(undefined),
  };
});

vi.mock('@/services/i18nToastService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/i18nToastService')>()),
  showI18nToast: vi.fn(),
}));

function makeAssistant(messageId: string, extra: Partial<Message> = {}): Message {
  return {
    messageId,
    chatId: 'chat-1',
    role: 'assistant',
    content: 'partial answer',
    createdAt: new Date('2026-11-30T00:00:00.000Z'),
    progressSteps: [{ step_key: 'searching' }],
    ...extra,
  };
}

const messageOf = (messageId: string): Message => {
  const found = useChatStore.getState().messages.find((message) => message.messageId === messageId);
  if (!found) {
    throw new Error(`message ${messageId} is not in the store`);
  }
  return found;
};

const stepKeys = (message: Message): string[] => (message.progressSteps ?? []).map((step) => step.step_key);

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState({
    chatId: 'chat-1',
    currentSessionMessageId: 'msg-1',
    messages: [makeAssistant('msg-0', { completionStatus: 'complete' }), makeAssistant('msg-1')],
    loading: true,
    abortController: new AbortController(),
    messageAppeared: false,
    sessionStatuses: {},
  });
  useWorkspaceStore.setState({ panes: [] });
});

describe('stopMessage settles the stopped run', () => {
  it('marks the running turn cancelled on a chat-level stop and leaves earlier turns alone', () => {
    useChatStore.getState().stopMessage();

    expect(messageOf('msg-1')).toMatchObject({ completionStatus: 'cancelled', content: 'partial answer' });
    expect(stepKeys(messageOf('msg-1'))).toEqual(['searching', 'agent_cancelled']);
    expect(messageOf('msg-1').progressSteps?.at(-1)).toMatchObject({
      status: 'cancelled',
      items: [{ text: 'Cancelled' }],
    });
    expect(messageOf('msg-0')).toMatchObject({ completionStatus: 'complete' });
    expect(stepKeys(messageOf('msg-0'))).toEqual(['searching']);
  });

  it('does the same through the pane controller of a chat shown in a pane', () => {
    useWorkspaceStore.setState({ panes: [{ chatId: 'chat-1', id: 'pane-1' } as never] });
    const paneController = new AbortController();
    useWorkspaceStore.getState().setPaneAbortController('pane-1', paneController);
    useWorkspaceStore.getState().setPaneCurrentSessionMessageId('pane-1', 'msg-1');

    useChatStore.getState().stopMessage();

    expect(paneController.signal.aborted).toBe(true);
    expect(messageOf('msg-1').completionStatus).toBe('cancelled');
    expect(stepKeys(messageOf('msg-1'))).toEqual(['searching', 'agent_cancelled']);
  });

  it('keeps the status of a turn that ended before the Stop reached it', () => {
    useChatStore.setState({ messages: [makeAssistant('msg-1', { completionStatus: 'complete' })] });

    useChatStore.getState().stopMessage();

    expect(messageOf('msg-1').completionStatus).toBe('complete');
    expect(stepKeys(messageOf('msg-1'))).toEqual(['searching']);
  });

  it('leaves a turn the server started itself to its own events', () => {
    useChatStore.setState({ abortController: null, currentSessionMessageId: null });
    useChatStore.getState().setSessionStatus('chat-1', 'generating');

    useChatStore.getState().stopMessage();

    expect(messageOf('msg-1').completionStatus).toBeUndefined();
    expect(stepKeys(messageOf('msg-1'))).toEqual(['searching']);
  });
});
