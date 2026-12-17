/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { contract } from './knownAgents';

// Only the agents whose facts the messages carry have one; any other key is absent, as it is in the real messages.
const FACTS = new Set(['facts.kimi', 'facts.opencode']);
const stableT = Object.assign((key: string) => key, { has: (key: string) => FACTS.has(key) });

const mocks = vi.hoisted(() => ({
  saved: undefined as unknown,
  set: vi.fn(),
  catalog: [] as unknown[],
}));

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));
vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({ get: () => mocks.saved ?? null, ensureKeyLoaded: async () => true, set: mocks.set }),
}));
vi.mock('@/services/external-agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/external-agents')>()),
  getExternalAgentAuthStatus: async () => [],
  getExternalAgentCatalog: async () => mocks.catalog,
  listExternalAgentAccounts: async () => [],
}));
vi.mock('@/lib/api', () => ({ apiRequest: vi.fn() }));
vi.mock('@/lib/deploy-mode', () => ({ isLocalMode: () => false }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('../ExternalAgentAuthControls', () => ({ default: () => null }));

import ExternalAgentsConfig from '../ExternalAgentsConfig';

const storedAgent = (name: string, command: string, type: 'cli' | 'acp') => ({
  name,
  type,
  command,
  args: [],
  enabled: true,
  permissionMode: 'safe',
  authMode: 'subscription',
  maxTurns: 25,
});

const openEditor = async () => {
  render(<ExternalAgentsConfig />);
  await userEvent.click(await screen.findByRole('button', { name: 'edit' }));
};

describe('ExternalAgentsConfig the fact it states about a known agent', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.catalog = [contract('kimi'), contract('claude')];
  });

  it('states what the app does for a known agent beyond its contract, under its command', async () => {
    mocks.saved = { agents: [storedAgent('kimi-code', 'kimi', 'acp')] };

    await openEditor();

    expect(screen.getByText('facts.kimi')).toBeInTheDocument();
  });

  it('states no fact for a known agent that has none', async () => {
    mocks.saved = { agents: [storedAgent('claude-code', 'claude', 'cli')] };

    await openEditor();

    expect(screen.queryByText(/^facts\./)).not.toBeInTheDocument();
  });
});
