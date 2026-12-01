/**
 * The build of an agent turn's request, kept for the resume of the turn: what is kept, and what a resume that goes
 * through the chat stream is sent with once the chat state has moved on.
 */
import { describe, it, expect, vi } from 'vitest';
import { createAISearchStream, type StreamRequestBody } from '@/services/chat';
import { recallAgentTurnBuild } from '@/store/chat/agentTurnBuild';
import { createMessageRequest, type ChatActionsState } from '@/store/chat/messageRequest';
import type { AgentConfig } from '@/store/chat/types';

vi.mock('@/services/chat', () => ({
  createAISearchStream: vi.fn(async () => new Response('', { status: 200 })),
}));

const makeState = (overrides: Record<string, unknown>) =>
  ({
    actionMode: 'agent',
    agentConfig: null,
    abortController: new AbortController(),
    loading: false,
    loadingOlder: false,
    messages: [],
    compactedSummary: null,
    compactedBeforeId: null,
    workspaceDir: null,
    files: [],
    visionFrames: [],
    hideAttachList: false,
    hasUsedImagesInCurrentChat: false,
    mentionReferences: [],
    clearMentionReferences: vi.fn(),
    removeMentionReferencesByTypes: vi.fn(),
    isGoalMode: false,
    currentSessionMessageId: null,
    messageAppeared: false,
    isMessagesLoaded: true,
    hasMoreMessages: false,
    nextCursor: null,
    notFound: false,
    loadError: false,
    newChatCreated: false,
    currentBuiltinTools: [],
    ...overrides,
  }) as unknown as ChatActionsState;

describe('messageRequest - build of a turn kept for its resume', () => {
  it('keeps everything that builds the run of an agent turn, and nothing that belongs to its message', async () => {
    const createAISearchStreamMock = createAISearchStream as ReturnType<typeof vi.fn>;
    createAISearchStreamMock.mockClear();
    createAISearchStreamMock.mockResolvedValueOnce(new Response('', { status: 200 }));

    await createMessageRequest(
      'open the page',
      'msg-agent-turn',
      makeState({
        chatId: 'chat-agent-turn',
        currentBuiltinTools: ['browser'],
        isGoalMode: true,
        goalBudgetTokens: null,
        goalBudgetUsd: null,
        goalMaxTimeSeconds: null,
        goalMaxTurns: null,
        goalProtectedPaths: null,
        goalLoopOnPause: false,
        goalConvergenceWindow: null,
        goalAcceptanceCriteria: null,
        goalConstraints: null,
      }),
      null,
      undefined,
      [{ type: 'archive_restore', restoreArg: '.context/chat-agent-turn/compacted/result.txt:1-5' }],
    );

    const [requestBody] = createAISearchStreamMock.mock.calls[0] ?? [];
    const kept = recallAgentTurnBuild('chat-agent-turn');
    expect(kept).toMatchObject({
      chat_id: 'chat-agent-turn',
      action_mode: 'agent',
      agent_id: requestBody.agent_id,
      agent_config: requestBody.agent_config,
    });
    expect(kept?.agent_config?.enabled_builtin_tools).toEqual(['browser']);
    const dropped = Object.keys(requestBody).filter((field) => !(field in (kept ?? {})));
    expect(dropped.sort()).toEqual(['archive_restore_actions', 'goal', 'message_id', 'query', 'timestamp']);
  });

  it('keeps no build for a turn outside agent mode', async () => {
    const createAISearchStreamMock = createAISearchStream as ReturnType<typeof vi.fn>;
    createAISearchStreamMock.mockClear();
    createAISearchStreamMock.mockResolvedValueOnce(new Response('', { status: 200 }));

    await createMessageRequest(
      'quick answer',
      'msg-fast-turn',
      makeState({ chatId: 'chat-fast-turn', actionMode: 'fast', currentBuiltinTools: ['browser'] }),
      null,
    );

    expect(recallAgentTurnBuild('chat-fast-turn')).toBeUndefined();
  });
});

describe('messageRequest - a resume that goes through the chat stream', () => {
  const agentBoundAfterTheTurn: AgentConfig = {
    selectedSkillIds: ['skill-of-the-bound-agent'],
    selectedMcpNames: [],
    systemPrompt: '',
    useGlobalInstruction: true,
    agentId: 'builtin-general',
  };
  const takeoverAnswer = { action: 'completed', message: '' };

  const sendRequest = async (
    state: ChatActionsState,
    messageId: string,
    resumeValue?: unknown,
  ): Promise<StreamRequestBody> => {
    const createAISearchStreamMock = createAISearchStream as ReturnType<typeof vi.fn>;
    createAISearchStreamMock.mockClear();
    createAISearchStreamMock.mockResolvedValueOnce(new Response('', { status: 200 }));

    await createMessageRequest(resumeValue === undefined ? 'open the page' : '', messageId, state, null, resumeValue);

    return createAISearchStreamMock.mock.calls[0]?.[0] as StreamRequestBody;
  };

  it('is sent with the build of the interrupted turn, not with the chat as it was bound after the turn', async () => {
    const chatId = 'chat-takeover-resume';
    const turn = await sendRequest(makeState({ chatId, currentBuiltinTools: ['browser'] }), 'msg-takeover');
    const afterTheTurn = { chatId, currentBuiltinTools: ['web_search'], agentConfig: agentBoundAfterTheTurn };

    const resume = await sendRequest(makeState(afterTheTurn), 'msg-takeover', takeoverAnswer);
    const nextResume = await sendRequest(makeState(afterTheTurn), 'msg-takeover', takeoverAnswer);

    expect(turn.agent_config?.enabled_builtin_tools).toEqual(['browser']);
    for (const resumed of [resume, nextResume]) {
      expect(resumed.agent_config).toEqual(turn.agent_config);
      expect(resumed).toMatchObject({ query: '', message_id: 'msg-takeover', resume_value: takeoverAnswer });
    }
  });

  it('leaves a message that resumes nothing to the chat state of now', async () => {
    const chatId = 'chat-next-message';
    await sendRequest(makeState({ chatId, currentBuiltinTools: ['browser'] }), 'msg-first');

    const next = await sendRequest(makeState({ chatId, currentBuiltinTools: ['web_search'] }), 'msg-next');

    expect(next.agent_config?.enabled_builtin_tools).toEqual(['web_search']);
    expect(recallAgentTurnBuild(chatId)?.agent_config?.enabled_builtin_tools).toEqual(['web_search']);
  });

  it('is sent with the chat state of now for a turn this tab never sent', async () => {
    const chatId = 'chat-turn-of-another-tab';

    const resume = await sendRequest(
      makeState({ chatId, currentBuiltinTools: ['web_search'] }),
      'msg-other',
      takeoverAnswer,
    );

    expect(resume.agent_config?.enabled_builtin_tools).toEqual(['web_search']);
  });
});
