/**
 * The passage a user quotes from an earlier message, through the real send pipeline (only the network is replaced):
 * the request carries it as the plain string `quote`, verbatim, and only with the message it was staged for. A
 * message that never reached the agent gives it back to the composer, so sending again carries it.
 *
 * The passages come from the file the server holds its request model to as well
 * (tests/api/agents/general_agent/test_quote_request_contract.py), so a quote shape one side changes alone turns one of
 * the two red.
 */
import contract from '@shared/config/agent_request_quote.json';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchWithTimeout } from '@/lib/api';
import { createAISearchStream, type StreamRequestBody } from '@/services/chat';
import { sendMessage, type ChatActionsMethods, type ChatActionsState } from '@/store/chat/messageRequest';
import { AgentBusyError } from '@/store/chat/streamErrors';
import type { ChatState } from '@/store/chat/types';
import { getInitialDefaultModelConfig } from '@/store/config/providerTypes';
import useProviderStore from '@/store/useProviderStore';
import useQuoteStore from '@/store/useQuoteStore';
import useToolApprovalStore from '@/store/useToolApprovalStore';

vi.mock('@/services/chat', () => ({
  createAISearchStream: vi.fn(),
}));

vi.mock('@/services/i18nToastService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/i18nToastService')>();
  return { ...actual, showI18nToast: vi.fn() };
});

// Spied pass-through: only the re-attach request after a dropped stream is answered by the test.
vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>();
  return { ...actual, fetchWithTimeout: vi.fn(actual.fetchWithTimeout) };
});

// The E2E-only attach probe polls the health endpoint; it has no place in a unit test.
vi.mock('@/store/chat/streamConsumer', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/store/chat/streamConsumer')>();
  return {
    ...actual,
    tryE2eAttachForPendingApproval: vi.fn(async () => ({ attached: false, queueLen: 0, attempt: 0 })),
  };
});

const CHAT_ID = 'chat-quote';
const PASSAGE = contract.passages[0];
const OTHER_PASSAGE = contract.passages[1];

let chat: ChatActionsState;

const actions = (): ChatActionsMethods =>
  ({
    setMessages: vi.fn((updater: (draft: ChatState) => void) => updater(chat as unknown as ChatState)),
    setLoading: vi.fn(),
    setMessageAppeared: vi.fn(),
    setHideAttachList: vi.fn(),
    setHasUsedImagesInCurrentChat: vi.fn(),
    setSelectedModels: vi.fn(),
    setHasUserSelectedModel: vi.fn(),
    clearCurrentSessionMessageId: vi.fn(),
    clearPendingWorkflowTemplate: vi.fn(),
    _processSuggestions: vi.fn(),
    scheduleAutoSave: vi.fn(),
    setInputMessage: vi.fn(),
  }) as unknown as ChatActionsMethods;

let nextMessage = 0;
const send = (input: string, resumeValue?: unknown) => {
  nextMessage += 1;
  return sendMessage(
    input,
    `message-${nextMessage}`,
    { ...chat, loading: false },
    actions(),
    () => `message-${nextMessage}`,
    () => `message-${nextMessage}`,
    resumeValue,
  );
};

/** The request bodies the pipeline sent, in order. */
const sentBodies = () => vi.mocked(createAISearchStream).mock.calls.map(([body]) => body as StreamRequestBody);

/** A reply that delivers a keepalive and then drops: the server has taken the turn and the connection is gone. */
function droppedStream(): Response {
  let delivered = false;
  return new Response(
    new ReadableStream<Uint8Array>({
      pull(controller) {
        if (delivered) {
          controller.error(new TypeError('network error'));
          return;
        }
        delivered = true;
        controller.enqueue(new TextEncoder().encode('event: heartbeat\ndata: null\n\n'));
      },
    }),
    { headers: { 'Content-Type': 'text/event-stream' } },
  );
}

/** The server takes every turn; the re-attach after the dropped connection is refused, which ends the send. */
const takeEveryTurn = () => {
  vi.mocked(createAISearchStream).mockImplementation(async () => droppedStream());
  vi.mocked(fetchWithTimeout).mockImplementation(async () => new Response('denied', { status: 500 }));
};

/** The server refuses every request: the turn never starts. */
const refuseEveryRequest = () =>
  vi.mocked(createAISearchStream).mockImplementation(async () => new Response('refused', { status: 400 }));

/** Runs a send that waits between retries on a fake clock until it settles. */
async function withRetryClock<T>(start: () => Promise<T>): Promise<T> {
  vi.useFakeTimers();
  try {
    const request = start();
    let settled = false;
    void request.then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    for (let step = 0; step < 120 && !settled; step += 1) {
      await vi.advanceTimersByTimeAsync(5_000);
    }
    return await request;
  } finally {
    vi.useRealTimers();
  }
}

describe('the quote of a sent message', () => {
  beforeEach(() => {
    useToolApprovalStore.getState().clearAll();
    useQuoteStore.setState({ quote: null });
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    useProviderStore.setState({
      providers: [
        {
          id: 'minimax',
          name: 'MiniMax',
          isBuiltIn: true,
          isEnabled: true,
          apiKeys: [{ id: 'k1', key: 'sk-test', remark: 'default', isActive: true }],
          apiUrl: 'https://api.example.com/v1',
          enabledModels: ['MiniMax-M2'],
          availableModels: ['MiniMax-M2'],
          routingProfile: 'minimax',
        },
      ],
      defaultModelConfig: {
        ...getInitialDefaultModelConfig(),
        baseModel: {
          ...getInitialDefaultModelConfig().baseModel,
          primary: { providerId: 'minimax', model: 'MiniMax-M2' },
        },
      },
    });
    chat = {
      chatId: CHAT_ID,
      actionMode: 'agent',
      searchDepth: 'normal',
      agentConfig: null,
      abortController: null,
      loading: false,
      loadingOlder: false,
      messages: [],
      files: [],
      mentionReferences: [],
      visionFrames: [],
      hideAttachList: false,
      currentSessionMessageId: null,
      currentBuiltinTools: ['web_search', 'memory'],
      incognitoMode: false,
      clearMentionReferences: vi.fn(),
      removeMentionReferencesByTypes: vi.fn(),
    } as unknown as ChatActionsState;
    vi.mocked(createAISearchStream).mockReset();
    takeEveryTurn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.each(contract.passages)('goes out as a plain string that is the passage itself: %#', async (passage) => {
    useQuoteStore.getState().setQuote(passage);

    await send('what does this mean?');

    expect(sentBodies()).toHaveLength(1);
    expect(sentBodies()[0].quote).toBe(passage);
    expect(useQuoteStore.getState().quote).toBeNull();
  });

  it('is left out of a message that has no passage staged', async () => {
    await send('a question without a quote');

    expect(sentBodies()[0]).not.toHaveProperty('quote');
  });

  it('is not repeated by the message typed after it', async () => {
    useQuoteStore.getState().setQuote(PASSAGE);

    await send('first');
    await send('second');

    expect(sentBodies().map((body) => body.quote)).toEqual([PASSAGE, undefined]);
  });

  it('goes out again with every retry of the message it was staged for', async () => {
    useQuoteStore.getState().setQuote(PASSAGE);
    vi.mocked(createAISearchStream)
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await withRetryClock(() => send('explain it'));

    expect(sentBodies()).toHaveLength(3);
    expect(sentBodies().map((body) => body.quote)).toEqual([PASSAGE, PASSAGE, PASSAGE]);
    expect(useQuoteStore.getState().quote).toBeNull();
  });

  it('stays staged for the next message when the send only answers a card', async () => {
    useQuoteStore.getState().setQuote(PASSAGE);

    await send('', { action: 'approve' });

    expect(sentBodies()[0]).not.toHaveProperty('quote');
    expect(useQuoteStore.getState().quote).toBe(PASSAGE);
  });

  it('stays staged when the send is turned away before any request is made', async () => {
    useQuoteStore.getState().setQuote(PASSAGE);
    chat = { ...chat, chatId: '' } as ChatActionsState;

    await expect(send('no chat to send it to')).resolves.toBe(false);

    expect(createAISearchStream).not.toHaveBeenCalled();
    expect(useQuoteStore.getState().quote).toBe(PASSAGE);
  });

  describe('of a message that never reached the agent', () => {
    it('returns to the composer when the server refuses the message', async () => {
      refuseEveryRequest();
      useQuoteStore.getState().setQuote(PASSAGE);

      await expect(send('refused')).resolves.toBe(false);

      expect(useQuoteStore.getState().quote).toBe(PASSAGE);
    });

    it('returns to the composer when the chat is busy and the message is queued again', async () => {
      vi.mocked(createAISearchStream).mockRejectedValue(new AgentBusyError('busy'));
      useQuoteStore.getState().setQuote(PASSAGE);

      await expect(send('busy')).rejects.toBeInstanceOf(AgentBusyError);

      expect(useQuoteStore.getState().quote).toBe(PASSAGE);
    });

    it('returns to the composer when the network never answers', async () => {
      vi.mocked(createAISearchStream).mockRejectedValue(new TypeError('Failed to fetch'));
      useQuoteStore.getState().setQuote(PASSAGE);

      await withRetryClock(() => send('offline'));

      expect(sentBodies().length).toBeGreaterThan(1);
      expect(sentBodies().every((body) => body.quote === PASSAGE)).toBe(true);
      expect(useQuoteStore.getState().quote).toBe(PASSAGE);
    });

    it('goes out with the message when the user sends it again', async () => {
      refuseEveryRequest();
      useQuoteStore.getState().setQuote(PASSAGE);
      await send('first try');

      takeEveryTurn();
      await send('second try');

      expect(sentBodies().map((body) => body.quote)).toEqual([PASSAGE, PASSAGE]);
      expect(useQuoteStore.getState().quote).toBeNull();
    });

    it('does not replace a passage the user staged while the message was in flight', async () => {
      useQuoteStore.getState().setQuote(PASSAGE);
      vi.mocked(createAISearchStream).mockImplementation(async () => {
        useQuoteStore.getState().setQuote(OTHER_PASSAGE);
        return new Response('refused', { status: 400 });
      });

      await send('refused');

      expect(useQuoteStore.getState().quote).toBe(OTHER_PASSAGE);
    });

    it('does not follow the user into another chat', async () => {
      useQuoteStore.getState().setQuote(PASSAGE);
      vi.mocked(createAISearchStream).mockImplementation(async () => {
        // Opening another chat empties the slot (useChatStore.setChatId).
        useQuoteStore.getState().clearQuote();
        return new Response('refused', { status: 400 });
      });

      await send('refused');

      expect(useQuoteStore.getState().quote).toBeNull();
    });
  });

  describe('of a message the agent took', () => {
    it('stays spent when the user stops the message', async () => {
      vi.mocked(createAISearchStream).mockRejectedValue(Object.assign(new Error('aborted'), { name: 'AbortError' }));
      useQuoteStore.getState().setQuote(PASSAGE);

      await send('stopped');

      expect(useQuoteStore.getState().quote).toBeNull();
    });

    it('stays spent when the stream breaks off and the re-attach is refused', async () => {
      useQuoteStore.getState().setQuote(PASSAGE);

      await expect(send('taken')).resolves.toBe(true);

      expect(fetchWithTimeout).toHaveBeenCalledWith(`/agents/chat/${CHAT_ID}/attach`, expect.anything(), 0);
      expect(useQuoteStore.getState().quote).toBeNull();
    });
  });
});
