import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfig } from '@/store/chat/types';

const mockFetchWithTimeout = vi.hoisted(() => vi.fn());
const session = vi.hoisted(() => ({
  chatId: 'chat-1' as string | null,
  modelSelection: { providerId: 'openai', model: 'test-model' } as { providerId: string; model: string } | null,
  agentConfig: null as AgentConfig | null,
}));
const mockResolveEffectiveAgentId = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api', () => ({
  API_BASE_URL: '',
  apiRequest: vi.fn(),
  fetchWithTimeout: (...args: unknown[]) => mockFetchWithTimeout(...args),
}));

vi.mock('@/store/useChatStore', () => ({
  default: {
    getState: () => ({
      chatId: session.chatId,
      actionMode: 'agent',
      agentConfig: session.agentConfig,
      messages: [],
      messageAppeared: false,
      loading: false,
    }),
    setState: vi.fn(),
  },
}));

vi.mock('@/store/chat/messageRequest', () => ({
  getModelSelection: () => session.modelSelection,
  getLiteModelSelection: () => null,
  resolveEffectiveAgentId: (...args: unknown[]) => mockResolveEffectiveAgentId(...args),
}));

function sentBody(): Record<string, unknown> {
  const [, options] = mockFetchWithTimeout.mock.calls[0] as [string, { body: string }];
  return JSON.parse(options.body) as Record<string, unknown>;
}

describe('resumePlanConfirmStream', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    session.chatId = 'chat-1';
    session.modelSelection = { providerId: 'openai', model: 'test-model' };
    session.agentConfig = null;
    mockResolveEffectiveAgentId.mockReturnValue(undefined);
  });

  it('resumes as the agent the turn started under, so the resumed turn keeps the wiki and memory of that agent', async () => {
    const agentConfig: AgentConfig = {
      selectedSkillIds: [],
      selectedMcpNames: [],
      systemPrompt: '',
      useGlobalInstruction: true,
      agentId: 'agent-7',
    };
    session.agentConfig = agentConfig;
    mockResolveEffectiveAgentId.mockReturnValue('agent-7');
    mockFetchWithTimeout.mockResolvedValue(new Response('{}', { status: 409 }));

    const { resumePlanConfirmStream } = await import('../chat');
    await expect(resumePlanConfirmStream('msg-plan-1', { action: 'confirm' })).rejects.toThrow();

    expect(mockResolveEffectiveAgentId).toHaveBeenCalledWith('agent', agentConfig);
    expect(sentBody().agent_id).toBe('agent-7');
  });

  it('names no agent when the turn ran under none', async () => {
    mockFetchWithTimeout.mockResolvedValue(new Response('{}', { status: 409 }));

    const { resumePlanConfirmStream } = await import('../chat');
    await expect(resumePlanConfirmStream('msg-plan-1', { action: 'confirm' })).rejects.toThrow();

    expect(sentBody()).not.toHaveProperty('agent_id');
  });

  it('rejects with ApprovalAlreadyResolvedError when the plan was already answered (HTTP 409)', async () => {
    mockFetchWithTimeout.mockResolvedValue(new Response('{}', { status: 409 }));

    const { resumePlanConfirmStream } = await import('../chat');
    const { ApprovalAlreadyResolvedError } = await import('@/store/chat/streamErrors');

    await expect(resumePlanConfirmStream('msg-plan-1', { action: 'confirm' })).rejects.toBeInstanceOf(
      ApprovalAlreadyResolvedError,
    );
  });

  it('rejects with the HTTP status for other failures', async () => {
    mockFetchWithTimeout.mockResolvedValue(new Response('boom', { status: 500 }));

    const { resumePlanConfirmStream } = await import('../chat');

    await expect(resumePlanConfirmStream('msg-plan-1', { action: 'confirm' })).rejects.toThrow(
      'Plan confirm resume failed: HTTP 500',
    );
  });

  it('rejects instead of reporting success when no chat is open', async () => {
    session.chatId = null;

    const { resumePlanConfirmStream } = await import('../chat');

    await expect(resumePlanConfirmStream('msg-plan-1', { action: 'confirm' })).rejects.toThrow(
      'Plan confirm resume needs an open chat',
    );
    expect(mockFetchWithTimeout).not.toHaveBeenCalled();
  });

  it('rejects instead of reporting success when no model is selected', async () => {
    session.modelSelection = null;

    const { resumePlanConfirmStream } = await import('../chat');

    await expect(resumePlanConfirmStream('msg-plan-1', { action: 'confirm' })).rejects.toThrow(
      'Plan confirm resume needs a selected model',
    );
    expect(mockFetchWithTimeout).not.toHaveBeenCalled();
  });
});
