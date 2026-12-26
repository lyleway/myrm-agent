import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import type { ExternalAgentConfig } from '@/services/config/configPolicyValues';
import type { ExternalAgentContract } from '@/services/external-agents';
import { useExternalAgentAskProof, useExternalAgentAutonomy } from '../useExternalAgentAutonomy';

const given = vi.hoisted(() => ({
  stored: undefined as unknown,
  catalog: [] as ExternalAgentContract[],
}));

vi.mock('@/hooks/settings/useStoredConfig', () => ({ useStoredConfig: () => given.stored }));
vi.mock('@/components/features/settings/sections/integration/useExternalAgentCatalog', () => ({
  useExternalAgentCatalog: () => given.catalog,
}));

function contract(
  backend: string,
  transport: ExternalAgentContract['transport'],
  asksBeforeActing = true,
): ExternalAgentContract {
  return {
    backend,
    title: backend,
    defaultName: backend,
    description: '',
    transport,
    mcpNeedsTrustedFolder: false,
    asksBeforeActing,
    availableInDeployment: true,
  };
}

function agent(name: string, type: ExternalAgentConfig['type'], command: string): ExternalAgentConfig {
  return { name, type, command, enabled: true, permissionMode: 'safe' };
}

describe('useExternalAgentAutonomy', () => {
  beforeEach(() => {
    given.catalog = [contract('claude', 'cli'), contract('codex', 'app_server'), contract('gemini', 'acp')];
    given.stored = {
      agents: [
        agent('my-claude', 'cli', 'claude'),
        agent('my-codex', 'app_server', 'codex'),
        agent('my-gemini', 'acp', 'gemini'),
        agent('my-acp', 'acp', 'some-acp-agent'),
        agent('my-aider', 'cli', 'aider'),
      ],
    };
  });

  it.each([
    ['my-claude', 'none'],
    ['my-codex', 'sandbox'],
    ['my-gemini', 'host'],
    ['my-acp', 'host'],
    ['my-aider', null],
  ] as const)('what Full Autonomy leaves standing for %s: %s', (name, limit) => {
    const { result } = renderHook(() => useExternalAgentAutonomy(name));

    expect(result.current).toBe(limit);
  });

  it('knows nothing of an agent the user never stored, or while the stored agents are still being read', () => {
    expect(renderHook(() => useExternalAgentAutonomy('not-stored')).result.current).toBeNull();

    given.stored = undefined;
    expect(renderHook(() => useExternalAgentAutonomy('my-gemini')).result.current).toBeNull();
  });

  it('offers no choice for a command-line agent before the server has said which ones it knows', () => {
    given.catalog = [];

    expect(renderHook(() => useExternalAgentAutonomy('my-claude')).result.current).toBeNull();
  });

  it('tells whether the named agent asks before it acts, and nothing for an unknown agent', () => {
    given.catalog = [contract('claude', 'cli'), contract('gemini', 'acp', false)];
    given.stored = { agents: [agent('my-claude', 'cli', 'claude'), agent('my-pi', 'acp', 'gemini')] };

    expect(renderHook(() => useExternalAgentAskProof('my-claude')).result.current).toBe(true);
    expect(renderHook(() => useExternalAgentAskProof('my-pi')).result.current).toBe(false);
    expect(renderHook(() => useExternalAgentAskProof('not-stored')).result.current).toBeNull();
  });
});
