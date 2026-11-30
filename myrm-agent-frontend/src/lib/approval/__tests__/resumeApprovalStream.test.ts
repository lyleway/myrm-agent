import { beforeEach, describe, expect, it, vi } from 'vitest';
import { rememberAgentTurnBuild } from '@/store/chat/agentTurnBuild';
import { AgentBusyError, ApprovalAlreadyResolvedError, RiskBlockedError } from '@/store/chat/streamErrors';
import type { AgentConfig, BuiltinToolId } from '@/store/chat/types';
import type { ToolApprovalRequest } from '@/store/chat/types/toolApproval';

const mockCreateAISearchStream = vi.hoisted(() => vi.fn());
const mockHandleMessageStream = vi.hoisted(() => vi.fn());
const mockGetModelSelection = vi.hoisted(() => vi.fn());
const openChat = vi.hoisted(() => ({
  chatId: 'chat-1' as string | undefined,
  agentConfig: null as AgentConfig | null,
  currentBuiltinTools: [] as BuiltinToolId[],
}));

vi.mock('@/lib/migrationChatHandoff', () => ({ peekMigrationBoundProjectId: () => null }));
vi.mock('@/store/chat/kanbanProjectScope', () => ({ resolveKanbanProjectScope: () => null }));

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
}));

vi.mock('@/store/useChatStore', () => ({
  default: {
    getState: () => ({
      actionMode: 'agent',
      chatId: openChat.chatId,
      agentConfig: openChat.agentConfig,
      currentBuiltinTools: openChat.currentBuiltinTools,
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

function sentResumeValue(): unknown {
  const [body] = mockCreateAISearchStream.mock.calls[0] as [{ resume_value: unknown }];
  return body.resume_value;
}

function sentBody(): Record<string, unknown> {
  const [body] = mockCreateAISearchStream.mock.calls[0] as [Record<string, unknown>];
  return body;
}

function sentAgentConfig(): unknown {
  return sentBody().agent_config;
}

/** The request an agent turn of the chat was sent with, and its message-own fields that a resume must not repeat. */
function rememberTurn(chatId: string, extra: Record<string, unknown>): void {
  rememberAgentTurnBuild(
    Object.assign(
      {
        query: 'Remove Beta',
        message_id: 'message-turn',
        chat_id: chatId,
        action_mode: 'agent' as const,
        timezone: 'Asia/Shanghai',
        timestamp: 1,
        quote: { source_message_id: 'message-0', quoted_text: 'earlier' },
      },
      extra,
    ),
  );
}

function buildAgentConfig(overrides: Partial<AgentConfig> = {}): AgentConfig {
  return {
    selectedSkillIds: [],
    selectedMcpNames: [],
    systemPrompt: '',
    useGlobalInstruction: false,
    ...overrides,
  };
}

describe('resumeApprovalStream', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    openChat.chatId = 'chat-1';
    openChat.agentConfig = null;
    openChat.currentBuiltinTools = [];
    mockGetModelSelection.mockReturnValue({ providerId: 'openai', model: 'test-model' });
    mockHandleMessageStream.mockResolvedValue({ added: false, recievedMessage: '' });
  });

  it('repeats the request the interrupted turn was sent with, not the state the open chat holds now', async () => {
    rememberTurn('chat-turn-sent', {
      agent_id: 'builtin-general',
      enable_memory: true,
      security_preset: 'hitl',
      mcp_cfg: [{ name: 'files' }],
      agent_config: { skill_ids: ['skill-1'], enabled_builtin_tools: ['browser'], browser_source: 'connect' },
    });
    openChat.chatId = 'chat-turn-sent';
    openChat.agentConfig = buildAgentConfig({ enabledBuiltinTools: ['web_search'] });
    openChat.currentBuiltinTools = ['web_search'];
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(
      { ...buildRequest(), chatId: 'chat-turn-sent' },
      { decision: 'approve' },
      'resume failed',
    );

    expect(sentBody()).toMatchObject({
      query: '',
      message_id: 'msg-approval-1',
      chat_id: 'chat-turn-sent',
      action_mode: 'agent',
      resume_value: { decision: 'approve' },
      agent_id: 'builtin-general',
      enable_memory: true,
      security_preset: 'hitl',
      mcp_cfg: [{ name: 'files' }],
      agent_config: { skill_ids: ['skill-1'], enabled_builtin_tools: ['browser'], browser_source: 'connect' },
    });
  });

  it('repeats the model the turn ran on, not the one the chat selects now', async () => {
    rememberTurn('chat-turn-model', { model_selection: { providerId: 'anthropic', model: 'turn-model' } });
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(
      { ...buildRequest(), chatId: 'chat-turn-model' },
      { decision: 'approve' },
      'resume failed',
    );

    expect(sentBody().model_selection).toEqual({ providerId: 'anthropic', model: 'turn-model' });
  });

  it('does not repeat what belonged to the interrupted message', async () => {
    rememberTurn('chat-turn-message', { agent_id: 'builtin-general' });
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(
      { ...buildRequest(), chatId: 'chat-turn-message' },
      { decision: 'approve' },
      'resume failed',
    );

    expect(sentBody()).not.toHaveProperty('timestamp');
    expect(sentBody()).not.toHaveProperty('quote');
    expect(sentBody()).toHaveProperty('query', '');
  });

  it('reads the open chat when this tab sent no turn for the chat', async () => {
    openChat.chatId = 'chat-reloaded';
    openChat.currentBuiltinTools = ['browser'];
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(
      { ...buildRequest(), chatId: 'chat-reloaded' },
      { decision: 'approve' },
      'resume failed',
    );

    expect(sentAgentConfig()).toEqual({ skill_ids: [], enabled_builtin_tools: ['browser'], auto_restore_domains: [] });
    expect(sentBody()).not.toHaveProperty('agent_id');
  });

  it('sends no agent config for another chat that this tab sent no turn for', async () => {
    openChat.currentBuiltinTools = ['browser'];
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(
      { ...buildRequest(), chatId: 'chat-elsewhere' },
      { decision: 'approve' },
      'resume failed',
    );

    expect(sentAgentConfig()).toBeUndefined();
  });

  it('sends no agent config outside agent mode, as the first turn does', async () => {
    openChat.chatId = 'chat-fast';
    openChat.currentBuiltinTools = ['browser'];
    mockCreateAISearchStream.mockResolvedValue(emptyStreamResponse());

    const { resumeApprovalStream } = await import('../resumeApprovalStream');
    await resumeApprovalStream(
      { ...buildRequest(), chatId: 'chat-fast', actionMode: 'fast' },
      { decision: 'approve' },
      'resume failed',
    );

    expect(sentAgentConfig()).toBeUndefined();
  });

  it('refuses to resume when neither the turn nor the chat holds a model selection', async () => {
    mockGetModelSelection.mockReturnValue(null);

    const { resumeApprovalStream } = await import('../resumeApprovalStream');

    await expect(resumeApprovalStream(buildRequest(), { decision: 'approve' }, 'resume failed')).rejects.toThrow(
      'Missing model selection for approval resume',
    );
    expect(mockCreateAISearchStream).not.toHaveBeenCalled();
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
