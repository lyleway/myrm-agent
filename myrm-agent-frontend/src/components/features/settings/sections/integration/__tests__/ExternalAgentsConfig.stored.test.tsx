/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const stableT = Object.assign((key: string) => key, { has: (key: string) => key.trim().length > 0 });

const mocks = vi.hoisted(() => ({
  stored: null as unknown,
  /** Whether the manager has read the stored agents yet; `get` answers nothing before that. */
  loaded: true,
  /** What `ensureKeyLoaded` answers; a pending promise models a slow first read. */
  known: undefined as Promise<boolean> | undefined,
  set: vi.fn(),
}));

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));
vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({
    get: (key: string) => (key === 'externalAgents' && mocks.loaded ? mocks.stored : null),
    ensureKeyLoaded: (key: string) =>
      key === 'externalAgents' ? (mocks.known ?? Promise.resolve(true)) : Promise.resolve(false),
    set: mocks.set,
  }),
}));
vi.mock('@/services/external-agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/external-agents')>()),
  getExternalAgentAuthStatus: async () => [],
  getExternalAgentCatalog: async () => [],
  listExternalAgentAccounts: async () => [],
}));
vi.mock('@/lib/api', () => ({ apiRequest: vi.fn() }));
vi.mock('@/lib/deploy-mode', () => ({ isLocalMode: () => false }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('../ExternalAgentAuthControls', () => ({ default: () => null }));

import ExternalAgentsConfig from '../ExternalAgentsConfig';

const agent = (name: string) => ({
  name,
  type: 'cli',
  command: `${name}-cli`,
  args: [],
  enabled: true,
  permissionMode: 'safe',
  authMode: 'api_key',
  maxTurns: 25,
});

const addAgent = async (name: string) => {
  await userEvent.click(await screen.findByRole('button', { name: 'add' }));
  await userEvent.type(screen.getByPlaceholderText('namePlaceholder'), name);
  await userEvent.type(screen.getByPlaceholderText('commandPlaceholder'), `${name}-cli`);
  await userEvent.click(screen.getByRole('button', { name: 'save' }));
};

const savedNames = () => {
  expect(mocks.set).toHaveBeenCalledTimes(1);
  const [key, value] = mocks.set.mock.calls[0] as [string, { agents: { name: string }[] }];
  expect(key).toBe('externalAgents');
  return value.agents.map((a) => a.name);
};

describe('ExternalAgentsConfig stored agents', () => {
  beforeEach(() => {
    mocks.stored = { agents: [agent('claude-code'), agent('codex-cli')] };
    mocks.loaded = true;
    mocks.known = undefined;
    mocks.set.mockClear();
  });

  it('lists nothing, and offers no way to add, until the manager has the stored agents', async () => {
    let known: (value: boolean) => void = () => {};
    mocks.known = new Promise<boolean>((resolve) => (known = resolve));
    mocks.loaded = false;
    render(<ExternalAgentsConfig />);

    expect(screen.queryByRole('button', { name: 'add' })).toBeNull();
    expect(screen.queryByText('claude-code')).toBeNull();

    await act(async () => {
      mocks.loaded = true;
      known(true);
    });

    expect(await screen.findByText('claude-code')).toBeInTheDocument();
    expect(screen.getByText('codex-cli')).toBeInTheDocument();
  });

  it('keeps the stored agents when one is added', async () => {
    render(<ExternalAgentsConfig />);

    await addAgent('new-agent');

    expect(savedNames()).toEqual(['claude-code', 'codex-cli', 'new-agent']);
  });

  it('adds to an empty list when nothing is stored', async () => {
    mocks.stored = null;
    render(<ExternalAgentsConfig />);

    await addAgent('first-agent');

    expect(savedNames()).toEqual(['first-agent']);
  });

  it('stays empty, with nothing to save over, when the manager could not read the stored agents', async () => {
    mocks.known = Promise.resolve(false);
    render(<ExternalAgentsConfig />);
    await act(async () => {
      await Promise.resolve();
    });

    expect(screen.queryByRole('button', { name: 'add' })).toBeNull();
    expect(mocks.set).not.toHaveBeenCalled();
  });
});
