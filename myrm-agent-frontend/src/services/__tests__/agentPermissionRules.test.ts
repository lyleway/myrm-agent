import { beforeEach, describe, expect, it, vi } from 'vitest';

import { apiRequest } from '@/lib/api';
import { listPermissionRules, revokeAllPermissionRules, revokePermissionRule } from '@/services/agentPermissionRules';

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest: vi.fn(),
}));

const BASE = '/external-agents/permission-rules';

const body = {
  rules: [
    {
      id: 'r-1',
      agent: 'claude',
      kind: 'execute',
      label: 'make test',
      created_at: 1_700_000_000,
      expires_at: 1_700_028_800,
    },
    {
      id: 'r-2',
      agent: 'codex',
      kind: 'edit',
      label: '/work/api',
      created_at: 1_700_000_100,
      expires_at: 1_700_030_000,
    },
  ],
};

const rules = [
  { id: 'r-1', agent: 'claude', kind: 'execute', label: 'make test', expiresAt: 1_700_028_800_000 },
  { id: 'r-2', agent: 'codex', kind: 'edit', label: '/work/api', expiresAt: 1_700_030_000_000 },
];

/** The request the last call sent: its url and options. */
function sent() {
  const [url, options] = vi.mocked(apiRequest).mock.calls.at(-1) as [string, RequestInit & Record<string, unknown>];
  return { url, options };
}

beforeEach(() => {
  vi.mocked(apiRequest).mockReset();
  vi.mocked(apiRequest).mockResolvedValue(body);
});

describe('the standing rules of a chat', () => {
  it('asks quietly for the chat named and reads each rule with its end in milliseconds', async () => {
    expect(await listPermissionRules('chat-1')).toEqual(rules);

    expect(sent().url).toBe(`${BASE}?chat_id=chat-1`);
    expect(sent().options).toMatchObject({ method: 'GET', silent: true });
  });

  it('answers none for a chat that has none', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ rules: [] });

    expect(await listPermissionRules('chat-1')).toEqual([]);
  });

  it('keeps the chat id apart from the rest of the address', async () => {
    await listPermissionRules('a&b=c d');

    expect(sent().url).toBe(`${BASE}?chat_id=a%26b%3Dc+d`);
  });
});

describe('taking rules back', () => {
  it('takes one back and answers the rules that remain', async () => {
    expect(await revokePermissionRule('chat-1', 'r-1')).toEqual(rules);

    expect(sent().url).toBe(`${BASE}/r-1?chat_id=chat-1`);
    expect(sent().options).toMatchObject({ method: 'DELETE', silent: true });
  });

  it('keeps a rule id from leaving the path it belongs in', async () => {
    await revokePermissionRule('chat-1', '../x/y');

    expect(sent().url).toBe(`${BASE}/..%2Fx%2Fy?chat_id=chat-1`);
  });

  it('takes every rule of the chat back', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ rules: [] });

    expect(await revokeAllPermissionRules('chat-1')).toEqual([]);

    expect(sent().url).toBe(`${BASE}?chat_id=chat-1`);
    expect(sent().options).toMatchObject({ method: 'DELETE', silent: true });
  });

  it('lets a failure reach the screen that asked', async () => {
    vi.mocked(apiRequest).mockRejectedValue(new Error('offline'));

    await expect(revokePermissionRule('chat-1', 'r-1')).rejects.toThrow('offline');
  });
});
