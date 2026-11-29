import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentBusyError, ApprovalAlreadyResolvedError, RiskBlockedError } from '@/store/chat/streamErrors';
import type { AgentConfig } from '@/store/chat/types';
import type { ToolApprovalRequest } from '@/store/chat/types/toolApproval';

const mockCreateAISearchStream = vi.hoisted(() => vi.fn());
const mockHandleMessageStream = vi.hoisted(() => vi.fn());
const mockGetModelSelection = vi.hoisted(() => vi.fn());
const mockResolveEffectiveAgentId = vi.hoisted(() => vi.fn());
const chatSession = vi.hoisted(() => ({ agentConfig: null as AgentConfig | null }));

vi.mock('@/services/chat', () => ({
  createAISearchStream: (...args: unknown[]) => mockCreateAISearchStream(...args),
}));

vi.mock('@/store/chat/messageStreamHandler', () => ({
  handleMessageStream: (...args: unknown[]) => mockHandleMessageStream(...args),
}));

vi.mock('@/store/chat/messageRequest', () => ({
  getModelSelection: (...args: unknown[]) => mockGetModelSelection(...args),
  getLiteModelSelection: () => null,
  getFallbackModelSelection: () => null,
  getFallbackLiteModelSelection: () => null,
  resolveEffectiveAgentId: (...args: unknown[]) => mockResolveEffectiveAgentId(...args),
}));

vi.mock('@/store/useChatStore', () => ({
  default: {
    getState: () => ({
      chatId: 'chat-1',
      actionMode: 'agent',
      agentConfig: chatSession.agentConfig,
      abortController: null,
      messages: [],
      messageAppeared: false,
      loading: false,
      setMessageAppeared: vi.fn(),
      setLoading: vi.fn(),
      _processSuggestions: vi.fn(),
      scheduleAutoSave: vi.fn(),
    }),
    setState: vi.fn(),
  },
}));

function buildRequest(): ToolApprovalRequest {
  return {
    requestId: 'req-1',
    toolName: 'bash',
    toolInput: {},
    reason: 'test',
    timeoutSeconds: 300,
    expiresAt: Math.floor(Date.now() / 1000) + 300,
    timeoutBehavior: 'deny',
    messageId: 'msg-approval-1',
    displayMode: 'approval',
    chatId: 'chat-1',
    actionMode: 'agent',
  };
}

function conflictResponse(): Response {
  return new Response(JSON.stringify({ detail: 'This approval has already been resolved.' }), {
    status: 409,
    headers: { 'Content-Type': 'application/json' },
  });
}

function sseBusyResponse(): Response {
  const body = 'data: {"type":"error","error_type":"AgentBusyError","status_code":409}\n\n';
  return new Response(body, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

function sseRiskBlockedResponse(): Response {
  const body =
    'data: {"type":"risk_blocked","data":{"rules":[{"rule_id":"api_key_like","display_name":"API key"}]}}\n\n';
  return new Response(body, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

function emptyStreamResponse(): Response {
  return new Response('', { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

function sentBody(): Record<string, unknown> {
  const [body] = mockCreateAISearchStream.mock.calls[0] as [Record<string, unknown>];
  return body;
}

function sentResumeValue(): unknown {
  return sentBody().resume_value;
}

describe('resumeApprovalStream', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chatSession.agentConfig = null;
    mockGetModelSelection.mockReturnValue({ providerId: 'openai', model: 'test-model' });
    mockResolveEffectiveAgentId.mockReturnValue(undefined);
    mockHandleMessageStream.mockResolvedValue({ added: false, recievedMessage: '' });
  });

  it('resumes as the agent the turn started under, so the resumed turn keeps the wiki and memory of that agent', async () => {
    const agentConfig: AgentConfig = {
      selectedSkillIds: [],
      selectedMcpNames: [],
      systemPrompt: '',
      useGlobalInstruction: true,
      agentId: 'agent-7',
    };
    chatSession.agentConfig = agentConfig;
    mockResolveEffectiveAgentId.mockReturnValue('agent-7');
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed');

    expect(mockResolveEffectiveAgentId).toHaveBeenCalledWith('agent', agentConfig);
    expect(sentBody().agent_id).toBe('agent-7');
  });

  it('names no agent when the turn ran under none', async () => {
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed');

    expect(sentBody()).not.toHaveProperty('agent_id');
  });

  it('names no agent for a card of another chat, whose agent the open chat cannot tell', async () => {
    mockResolveEffectiveAgentId.mockReturnValue('agent-of-the-open-chat');
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream({ ...buildRequest(), chatId: 'chat-2' }, { decision: 'approve' }, 'resume failed');

    expect(sentBody()).not.toHaveProperty('agent_id');
  });

  it('echoes the interrupt the card was announced for, so the answer settles that interrupt only', async () => {
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream({ ...buildRequest(), interruptId: 'int-1' }, { decision: 'approve' }, 'resume failed');

    expect(sentResumeValue()).toEqual({ decision: 'approve', interruptId: 'int-1' });
  });

  it('sends the answer untouched when the card carries no interrupt id', async () => {
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed');

    expect(sentResumeValue()).toEqual({ decision: 'approve' });
  });

  it('throws AgentBusyError on HTTP 200 SSE AgentBusyError envelope', async () => {
    mockCreateAISearchStream.mockResolvedValue(sseBusyResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');

    await expect(resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed')).rejects.toBeInstanceOf(
      AgentBusyError,
    );

    expect(mockHandleMessageStream).not.toHaveBeenCalled();
  });

  it('throws the refusal, so the approval stays pending, when a risk rule holds the typed reason', async () => {
    mockCreateAISearchStream.mockResolvedValue(sseRiskBlockedResponse());
    mockHandleMessageStream.mockRejectedValue(new RiskBlockedError());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');

    await expect(
      resumeApprovalStream(buildRequest(), { decision: 'reject', feedback: 'use the key' }, 'resume failed'),
    ).rejects.toBeInstanceOf(RiskBlockedError);
  });

  it('throws ApprovalAlreadyResolvedError when the timeout or another client already resolved the approval (HTTP 409)', async () => {
    mockCreateAISearchStream.mockResolvedValue(conflictResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');

    await expect(resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed')).rejects.toBeInstanceOf(
      ApprovalAlreadyResolvedError,
    );

    expect(mockHandleMessageStream).not.toHaveBeenCalled();
  });

  it('keeps other HTTP failures as plain errors', async () => {
    mockCreateAISearchStream.mockResolvedValue(new Response('boom', { status: 500 }));

    const { resumeApprovalStream } = await import('../resumeApprovalStream');

    const failure = resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed');
    await expect(failure).rejects.toThrow('Approval resume failed: HTTP 500');
    await expect(failure).rejects.not.toBeInstanceOf(ApprovalAlreadyResolvedError);
  });
});
