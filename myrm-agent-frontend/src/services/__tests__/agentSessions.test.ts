import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, apiRequest } from '@/lib/api';
import {
  classifySessionError,
  getSessionAgents,
  importAgentSession,
  listAgentSessions,
} from '@/services/agentSessions';
import { SESSION_FAILURES } from '@/services/agentSessionTypes';

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest: vi.fn(),
}));

const refusal = (...details: Array<{ field: string; issue: string }>) => new ApiError('refused', 409, details);

/** The request the last call sent: its url, options and the JSON it carried. */
function sent() {
  const [url, options] = vi.mocked(apiRequest).mock.calls.at(-1) as [string, RequestInit & Record<string, unknown>];
  return { url, options, body: options.body ? JSON.parse(String(options.body)) : undefined };
}

beforeEach(() => {
  vi.mocked(apiRequest).mockReset();
});

describe('classifySessionError', () => {
  it.each(SESSION_FAILURES)('reads %s from the reason the server gave', (reason) => {
    expect(classifySessionError(refusal({ field: 'reason', issue: reason }))).toBe(reason);
  });

  it('reads the reason, not another detail that comes first', () => {
    const error = refusal({ field: 'agent', issue: 'codex' }, { field: 'reason', issue: 'in_use_by_task' });

    expect(classifySessionError(error)).toBe('in_use_by_task');
  });

  it('calls a reason it does not know, and an error that has none, a plain failure', () => {
    expect(classifySessionError(refusal({ field: 'reason', issue: 'a_new_reason' }))).toBe('failed');
    expect(classifySessionError(refusal({ field: 'agent', issue: 'codex' }))).toBe('failed');
    expect(classifySessionError(refusal())).toBe('failed');
  });

  it('does not take a failure that is not an API error for a reason', () => {
    expect(classifySessionError(new Error('unsupported'))).toBe('failed');
    expect(classifySessionError('unsupported')).toBe('failed');
    expect(classifySessionError(undefined)).toBe('failed');
  });
});

describe('which agents have conversations to bring in', () => {
  it('asks quietly and reads each agent in camelCase', async () => {
    vi.mocked(apiRequest).mockResolvedValue({
      available: true,
      reason: null,
      agents: [
        { name: 'claude', backend: 'claude', needs_folder: false },
        { name: 'gemini', backend: 'acp', needs_folder: true },
      ],
    });

    const catalog = await getSessionAgents();

    expect(sent().url).toBe('/external-agents/sessions/agents');
    expect(sent().options).toMatchObject({ method: 'GET', silent: true });
    expect(catalog).toEqual({
      available: true,
      reason: null,
      agents: [
        { name: 'claude', backend: 'claude', needsFolder: false },
        { name: 'gemini', backend: 'acp', needsFolder: true },
      ],
    });
  });

  it('carries the reason a connection may not ask', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ available: false, reason: 'remote', agents: [] });

    expect(await getSessionAgents()).toEqual({ available: false, reason: 'remote', agents: [] });
  });
});

describe('the conversations an agent saved', () => {
  const page = {
    sessions: [
      {
        session_id: 's-1',
        title: 'Fix the build',
        cwd: '/work/api',
        created_at: 1_700_000_000,
        updated_at: 1_700_000_500,
        chat_id: null,
        task_id: null,
      },
      {
        session_id: 's-2',
        title: '',
        cwd: null,
        created_at: null,
        updated_at: null,
        chat_id: 'chat-9',
        task_id: 'task-3',
      },
    ],
    next_cursor: 'page-2',
  };

  it('reads each conversation in camelCase, keeping what the agent did not say as null', async () => {
    vi.mocked(apiRequest).mockResolvedValue(page);

    expect(await listAgentSessions({ agent: 'claude' })).toEqual({
      sessions: [
        {
          sessionId: 's-1',
          title: 'Fix the build',
          cwd: '/work/api',
          createdAt: 1_700_000_000,
          updatedAt: 1_700_000_500,
          chatId: null,
          taskId: null,
        },
        {
          sessionId: 's-2',
          title: '',
          cwd: null,
          createdAt: null,
          updatedAt: null,
          chatId: 'chat-9',
          taskId: 'task-3',
        },
      ],
      nextCursor: 'page-2',
    });
  });

  it('asks about the agent alone when there is no folder and no page before', async () => {
    vi.mocked(apiRequest).mockResolvedValue(page);

    await listAgentSessions({ agent: 'claude' });

    expect(sent().url).toBe('/external-agents/sessions?agent=claude');
    expect(sent().options).toMatchObject({ method: 'GET', silent: true, timeout: 100_000 });
  });

  it('names the folder and the page it continues from, escaped', async () => {
    vi.mocked(apiRequest).mockResolvedValue(page);

    await listAgentSessions({ agent: 'gemini', folder: '/work/my api', cursor: 'a&b=c' });

    expect(sent().url).toBe('/external-agents/sessions?agent=gemini&folder=%2Fwork%2Fmy+api&cursor=a%26b%3Dc');
  });

  it('lets the failure through for the screen to word', async () => {
    const failure = refusal({ field: 'reason', issue: 'folder_required' });
    vi.mocked(apiRequest).mockRejectedValue(failure);

    await expect(listAgentSessions({ agent: 'gemini' })).rejects.toBe(failure);
  });
});

describe('bringing a conversation in', () => {
  it('names the agent and the conversation, and says no folder when there is none', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ chat_id: 'chat-1', created: true, continues: true });

    const imported = await importAgentSession({ agent: 'claude', sessionId: 's-1' });

    expect(sent().url).toBe('/external-agents/sessions/import');
    expect(sent().options).toMatchObject({ method: 'POST', silent: true, timeout: 100_000 });
    expect(sent().body).toEqual({ agent: 'claude', session_id: 's-1', folder: null });
    expect(imported).toEqual({ chatId: 'chat-1', created: true, continues: true });
  });

  it('carries the folder the list was asked about', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ chat_id: 'chat-2', created: false, continues: false });

    const imported = await importAgentSession({ agent: 'gemini', sessionId: 's-2', folder: '/work/api' });

    expect(sent().body).toEqual({ agent: 'gemini', session_id: 's-2', folder: '/work/api' });
    expect(imported).toEqual({ chatId: 'chat-2', created: false, continues: false });
  });

  it('lets the failure through for the screen to word', async () => {
    const failure = refusal({ field: 'reason', issue: 'source_unavailable' });
    vi.mocked(apiRequest).mockRejectedValue(failure);

    await expect(importAgentSession({ agent: 'codex', sessionId: 's-3' })).rejects.toBe(failure);
  });
});
