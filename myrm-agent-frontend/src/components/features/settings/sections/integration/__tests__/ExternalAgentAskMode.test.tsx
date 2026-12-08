/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { knownContracts } from './knownAgents';

const stableT = Object.assign((key: string) => key, { has: (key: string) => key.trim().length > 0 });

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

const agent = (overrides: Record<string, unknown> = {}) => ({
  name: 'my-agent',
  type: 'acp',
  command: 'my-acp-agent',
  args: [],
  enabled: true,
  permissionMode: 'safe',
  authMode: 'api_key',
  maxTurns: 25,
  ...overrides,
});

const openEditor = async () => {
  render(<ExternalAgentsConfig />);
  await userEvent.click(await screen.findByRole('button', { name: 'edit' }));
};

const savedAgent = () => {
  expect(mocks.set).toHaveBeenCalledTimes(1);
  const [key, value] = mocks.set.mock.calls[0] as [string, { agents: Record<string, unknown>[] }];
  expect(key).toBe('externalAgents');
  return value.agents[0];
};

describe('ExternalAgentsConfig the mode a custom ACP command asks in', () => {
  beforeEach(() => {
    mocks.set.mockClear();
    mocks.saved = { agents: [agent()] };
    mocks.catalog = knownContracts();
  });

  it('asks for it and says that Ask first cannot run the command without one', async () => {
    await openEditor();

    expect(screen.getByTestId('external-agent-ask-mode')).toBeInTheDocument();
    expect(screen.getByText('askModeHint')).toBeInTheDocument();
    expect(screen.getByText('permissionHintAskNeedsMode')).toBeInTheDocument();
  });

  it('stores the mode that was typed, trimmed, and says the agent is held to it', async () => {
    await openEditor();

    await userEvent.type(within(screen.getByTestId('external-agent-ask-mode')).getByRole('textbox'), ' ask ');
    expect(screen.getByText('permissionHintAskDeclared')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().askMode).toBe('ask');
  });

  it('shows a stored mode and stores nothing once it is cleared', async () => {
    mocks.saved = { agents: [agent({ askMode: 'ask' })] };
    await openEditor();
    const field = within(screen.getByTestId('external-agent-ask-mode')).getByRole('textbox');
    expect(field).toHaveValue('ask');

    await userEvent.clear(field);
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).not.toHaveProperty('askMode');
  });

  it('offers none for a known ACP agent, whose contract names the mode, and keeps no stale one', async () => {
    mocks.saved = { agents: [agent({ name: 'gemini-cli', command: 'gemini', askMode: 'ask' })] };
    await openEditor();

    // The catalog has been read once it fixes the transport of the agent.
    expect(await screen.findByText('typeFixedHint')).toBeInTheDocument();
    expect(screen.queryByTestId('external-agent-ask-mode')).not.toBeInTheDocument();
    expect(screen.getByText('permissionHintAsk')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).not.toHaveProperty('askMode');
  });

  it('offers none for a command-line agent', async () => {
    mocks.saved = { agents: [agent({ type: 'cli', command: 'aider' })] };
    await openEditor();

    expect(screen.queryByTestId('external-agent-ask-mode')).not.toBeInTheDocument();
  });
});
