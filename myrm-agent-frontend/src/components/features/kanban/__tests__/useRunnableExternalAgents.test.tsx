import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import type { ExternalAgentConfig } from '@/services/config/configPolicyValues';
import { getExternalAgentAvailability } from '@/services/kanban';
import { executorChoices, useRunnableExternalAgents } from '../useRunnableExternalAgents';

const stored = vi.hoisted(() => ({ value: undefined as unknown }));

vi.mock('@/hooks/settings/useStoredConfig', () => ({ useStoredConfig: () => stored.value }));
vi.mock('@/services/kanban', () => ({ getExternalAgentAvailability: vi.fn() }));

const availability = vi.mocked(getExternalAgentAvailability);

function agent(name: string, enabled: boolean): ExternalAgentConfig {
  return { name, type: 'acp', command: name, enabled, permissionMode: 'safe' };
}

// A cache of its own per test, so one test's answer is never another's.
function wrapper({ children }: { children: ReactNode }) {
  return <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{children}</SWRConfig>;
}

describe('useRunnableExternalAgents', () => {
  beforeEach(() => {
    availability.mockReset();
    stored.value = { agents: [agent('claude', true), agent('codex', true), agent('gemini', false)] };
  });

  it('offers no agent until the server has answered', () => {
    availability.mockReturnValue(new Promise(() => {}));

    const { result } = renderHook(() => useRunnableExternalAgents(), { wrapper });

    expect(result.current).toEqual({ allowed: false, agents: [] });
  });

  it('offers the agents enabled in Settings, and not the disabled ones, once the server allows it', async () => {
    availability.mockResolvedValue(true);

    const { result } = renderHook(() => useRunnableExternalAgents(), { wrapper });

    await waitFor(() => expect(result.current.allowed).toBe(true));
    expect(result.current.agents).toEqual(['claude', 'codex']);
  });

  it('offers nothing to a connection the server refuses, whatever is stored', async () => {
    availability.mockResolvedValue(false);

    const { result } = renderHook(() => useRunnableExternalAgents(), { wrapper });

    await waitFor(() => expect(availability).toHaveBeenCalled());
    expect(result.current).toEqual({ allowed: false, agents: [] });
  });

  it.each([undefined, null])(
    'offers no agent while nothing is stored (%s), though the connection is allowed',
    async (value) => {
      stored.value = value;
      availability.mockResolvedValue(true);

      const { result } = renderHook(() => useRunnableExternalAgents(), { wrapper });

      await waitFor(() => expect(result.current.allowed).toBe(true));
      expect(result.current.agents).toEqual([]);
    },
  );

  it('asks the server once for every picker on the page', async () => {
    availability.mockResolvedValue(true);

    const { result } = renderHook(() => [useRunnableExternalAgents(), useRunnableExternalAgents()], { wrapper });

    await waitFor(() => expect(result.current[0].allowed).toBe(true));
    expect(result.current[1].allowed).toBe(true);
    expect(availability).toHaveBeenCalledTimes(1);
  });
});

describe('executorChoices', () => {
  it('lists what can be chosen', () => {
    expect(executorChoices(['claude', 'codex'], '')).toEqual(['claude', 'codex']);
    expect(executorChoices(['claude', 'codex'], 'codex')).toEqual(['claude', 'codex']);
  });

  it('keeps an agent that is already chosen listed, first, though it can no longer be chosen', () => {
    expect(executorChoices(['codex'], 'claude')).toEqual(['claude', 'codex']);
    expect(executorChoices([], 'claude')).toEqual(['claude']);
  });

  it('is empty only when there is nothing to choose and nothing chosen', () => {
    expect(executorChoices([], '')).toEqual([]);
  });
});
