import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { getSessionAgents } from '@/services/agentSessions';
import type { SessionAgent, SessionAgentCatalog } from '@/services/agentSessionTypes';
import { deferred } from '@/test-utils/deferred';

import { useSessionAgents } from '../useSessionAgents';

vi.mock('@/services/agentSessions', () => ({ getSessionAgents: vi.fn() }));

const CLAUDE: SessionAgent = { name: 'claude', backend: 'claude', needsFolder: false };
const GEMINI: SessionAgent = { name: 'gemini', backend: 'acp', needsFolder: true };

beforeEach(() => {
  vi.mocked(getSessionAgents).mockReset();
});

describe('useSessionAgents', () => {
  it('waits for the server before saying which agents there are', async () => {
    const answer = deferred<SessionAgentCatalog>();
    vi.mocked(getSessionAgents).mockReturnValue(answer.promise);

    const { result } = renderHook(() => useSessionAgents());

    expect(result.current).toEqual({ loading: true, agents: [] });

    answer.resolve({ available: true, reason: null, agents: [CLAUDE, GEMINI] });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.agents).toEqual([CLAUDE, GEMINI]);
  });

  it('asks once, however often the dialog draws again', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue({ available: true, reason: null, agents: [CLAUDE] });

    const { result, rerender } = renderHook(() => useSessionAgents());
    await waitFor(() => expect(result.current.loading).toBe(false));
    rerender();
    rerender();

    expect(getSessionAgents).toHaveBeenCalledTimes(1);
  });

  it('offers no agent to a connection that may not read the saved conversations', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue({ available: false, reason: 'remote', agents: [CLAUDE] });

    const { result } = renderHook(() => useSessionAgents());

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.agents).toEqual([]);
  });

  it('offers no agent when the server does not answer', async () => {
    vi.mocked(getSessionAgents).mockRejectedValue(new Error('offline'));

    const { result } = renderHook(() => useSessionAgents());

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.agents).toEqual([]);
  });
});
