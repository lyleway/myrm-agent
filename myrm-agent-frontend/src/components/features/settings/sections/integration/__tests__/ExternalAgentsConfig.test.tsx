/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { agentRow, contract, knownContracts, type KnownBackend } from './knownAgents';

const stableT = Object.assign((key: string) => key, { has: (key: string) => key.trim().length > 0 });

const mocks = vi.hoisted(() => ({
  saved: undefined as unknown,
  set: vi.fn(),
  statuses: [] as unknown[],
  catalog: [] as unknown[],
  catalogFails: false,
  toast: { success: vi.fn(), error: vi.fn() },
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
  getExternalAgentAuthStatus: async () => mocks.statuses,
  getExternalAgentCatalog: async () => {
    if (mocks.catalogFails) {
      throw new Error('offline');
    }
    return mocks.catalog;
  },
  listExternalAgentAccounts: async () => [],
}));
vi.mock('@/lib/api', () => ({ apiRequest: vi.fn() }));
vi.mock('@/lib/deploy-mode', () => ({ isLocalMode: () => false }));
vi.mock('sonner', () => ({ toast: mocks.toast }));
// What the row hands the controls is what is under test, not the controls themselves.
vi.mock('../ExternalAgentAuthControls', () => ({
  default: ({ status }: { status: { backend: string } | null }) => (
    <div data-testid="auth-controls">{status?.backend ?? 'none'}</div>
  ),
}));
// Each transport's icon names its transport, so a row can be asked which one it shows.
vi.mock('@/components/features/icons/PremiumIcons', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/features/icons/PremiumIcons')>()),
  IconTerminal: () => <svg data-testid="icon-cli" />,
  IconPlug: () => <svg data-testid="icon-acp" />,
  IconServer: () => <svg data-testid="icon-app_server" />,
}));

import ExternalAgentsConfig from '../ExternalAgentsConfig';

beforeEach(() => {
  mocks.catalog = [];
  mocks.catalogFails = false;
});

const agent = (overrides: Record<string, unknown> = {}) => ({
  name: 'claude-code',
  type: 'cli',
  command: 'claude',
  args: ['-p'],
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

describe('ExternalAgentsConfig transport', () => {
  const typeSelect = () => within(screen.getByTestId('external-agent-type')).getByRole('combobox');

  beforeEach(() => {
    mocks.set.mockClear();
    mocks.statuses = [agentRow('claude'), agentRow('gemini'), agentRow('codex')];
    mocks.catalog = knownContracts();
  });

  it('shows a known agent under the transport the app fixes for it and stores that one', async () => {
    mocks.saved = { agents: [agent({ name: 'gemini-cli', command: 'gemini', type: 'cli', args: [] })] };
    await openEditor();

    await vi.waitFor(() => expect(typeSelect()).toBeDisabled());
    expect(typeSelect()).toHaveTextContent('typeAcp');
    expect(screen.getByText('typeFixedHint')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().type).toBe('acp');
  });

  it('adds Gemini from its preset as the agent it is, with no arguments of ours', async () => {
    mocks.saved = { agents: [] };
    render(<ExternalAgentsConfig />);
    await userEvent.click(await screen.findByRole('button', { name: 'add' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Gemini CLI' }));

    await vi.waitFor(() => expect(typeSelect()).toBeDisabled());
    expect(typeSelect()).toHaveTextContent('typeAcp');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).toMatchObject({ name: 'gemini-cli', command: 'gemini', type: 'acp', args: [] });
  });

  it('adds Codex from its preset as the agent it is, with no arguments of ours', async () => {
    mocks.saved = { agents: [] };
    render(<ExternalAgentsConfig />);
    await userEvent.click(await screen.findByRole('button', { name: 'add' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Codex CLI' }));

    await vi.waitFor(() => expect(typeSelect()).toBeDisabled());
    expect(typeSelect()).toHaveTextContent('typeAppServer');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).toMatchObject({ name: 'codex-cli', command: 'codex', type: 'app_server', args: [] });
  });

  it('shows a Codex agent stored as a command-line agent under its app server and stores that one', async () => {
    mocks.saved = { agents: [agent({ name: 'codex-cli', command: 'codex', type: 'cli', args: ['exec', '--json'] })] };
    await openEditor();

    await vi.waitFor(() => expect(typeSelect()).toBeDisabled());
    expect(typeSelect()).toHaveTextContent('typeAppServer');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().type).toBe('app_server');
  });

  it('leaves the type to the user while the catalog cannot be read, and still saves', async () => {
    mocks.catalogFails = true;
    mocks.saved = { agents: [agent({ name: 'gemini-cli', command: 'gemini', type: 'cli', args: [] })] };
    await openEditor();

    await vi.waitFor(() => expect(screen.getByText('authModeHint', { exact: false })).toBeTruthy());
    expect(typeSelect()).toBeEnabled();
    expect(screen.queryByText('typeFixedHint')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().type).toBe('cli');
  });

  it('leaves the type to the user for a command that only carries the name of a known agent', async () => {
    mocks.saved = { agents: [agent({ name: 'wrapped', command: 'gemini-wrapper', type: 'cli', args: [] })] };
    await openEditor();

    await vi.waitFor(() => expect(screen.getByText('authModeHint', { exact: false })).toBeTruthy());
    expect(typeSelect()).toBeEnabled();
    expect(screen.queryByText('typeFixedHint')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().type).toBe('cli');
  });
});

describe('ExternalAgentsConfig rows', () => {
  const textOf = (testId: string | RegExp) => screen.getAllByTestId(testId).map((element) => element.textContent);
  const iconsOfRows = () => screen.getAllByTestId(/^icon-/).map((icon) => icon.getAttribute('data-testid'));

  beforeEach(() => {
    mocks.statuses = [agentRow('claude'), agentRow('gemini'), agentRow('codex')];
    mocks.catalog = knownContracts();
  });

  it('shows each row with the icon of the transport its contract fixes, and of the stored type for any other command', async () => {
    mocks.saved = {
      agents: [
        agent({ name: 'g', command: 'gemini', type: 'cli', args: [] }),
        agent({ name: 'x', command: 'codex', type: 'cli', args: [] }),
        agent({ name: 'c', command: 'claude', type: 'acp', args: [] }),
        agent({ name: 'mine', command: 'aider', type: 'app_server', args: [] }),
      ],
    };
    render(<ExternalAgentsConfig />);

    await vi.waitFor(() =>
      expect(iconsOfRows()).toEqual(['icon-acp', 'icon-app_server', 'icon-cli', 'icon-app_server']),
    );
  });

  it('hands each row the login state of the agent its command is, with or without the catalog', async () => {
    mocks.catalogFails = true;
    mocks.saved = {
      agents: [
        agent({ name: 'a', command: '/usr/local/bin/gemini', args: [] }),
        agent({ name: 'b', command: 'claude-code', args: [] }),
        agent({ name: 'c', command: 'aider', args: [] }),
      ],
    };
    render(<ExternalAgentsConfig />);

    await vi.waitFor(() => expect(textOf('auth-controls')).toEqual(['gemini', 'claude', 'none']));
  });
});

describe('ExternalAgentsConfig in a deployment that does not run every agent', () => {
  const row = (backend: KnownBackend, availableInDeployment: boolean) =>
    agentRow(backend, {
      installed: availableInDeployment,
      path: availableInDeployment ? `/usr/bin/${backend}` : null,
      version: availableInDeployment ? '1.0.0' : null,
      subscriptionLoginAllowed: false,
      availableInDeployment,
    });
  const hosted = [row('claude', false), row('codex', false), row('gemini', true), row('qwen', true)];

  beforeEach(() => {
    mocks.set.mockClear();
    mocks.toast.error.mockClear();
    mocks.statuses = hosted;
    mocks.catalog = hosted.map((status) =>
      contract(status.backend as KnownBackend, { availableInDeployment: status.availableInDeployment }),
    );
  });

  it('says that some agents are unavailable', async () => {
    mocks.saved = { agents: [] };
    render(<ExternalAgentsConfig />);

    expect(await screen.findByText('blockedInDeploymentHint')).toBeInTheDocument();
  });

  it('says nothing about it where every agent is available', async () => {
    mocks.statuses = hosted.map((status) => ({ ...status, availableInDeployment: true }));
    mocks.saved = { agents: [agent({ name: 'gemini-cli', command: 'gemini' })] };
    render(<ExternalAgentsConfig />);
    await screen.findByText('gemini-cli');

    await vi.waitFor(() => expect(screen.getByRole('switch')).toBeEnabled());
    expect(screen.queryByText('blockedInDeploymentHint')).not.toBeInTheDocument();
  });

  it('does not let an agent the deployment does not run be switched on', async () => {
    mocks.saved = {
      agents: [
        agent({ name: 'claude-code', command: 'claude', enabled: false }),
        agent({ name: 'gem', command: 'gemini', enabled: false }),
      ],
    };
    render(<ExternalAgentsConfig />);
    await screen.findByText('gem');

    await vi.waitFor(() => expect(screen.getAllByRole('switch')[0]).toBeDisabled());
    const [blocked, allowed] = screen.getAllByRole('switch');
    await userEvent.click(blocked);
    expect(mocks.set).not.toHaveBeenCalled();

    expect(allowed).toBeEnabled();
    await userEvent.click(allowed);
    expect(mocks.set).toHaveBeenCalledTimes(1);
  });

  it('offers only the presets of the agents it runs', async () => {
    mocks.saved = { agents: [] };
    render(<ExternalAgentsConfig />);
    await userEvent.click(await screen.findByRole('button', { name: 'add' }));

    expect(await screen.findByRole('button', { name: 'Gemini CLI' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Qwen Code' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Claude Code' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Codex CLI' })).not.toBeInTheDocument();
  });

  it.each(['claude', '/usr/local/bin/codex', 'claude-code'])(
    'refuses to save an agent whose command is %s',
    async (command) => {
      mocks.saved = { agents: [agent({ name: 'mine', command })] };
      await openEditor();
      await vi.waitFor(() => expect(screen.getByText('blockedInDeploymentHint')).toBeTruthy());

      await userEvent.click(screen.getByRole('button', { name: 'save' }));

      expect(mocks.set).not.toHaveBeenCalled();
      expect(mocks.toast.error).toHaveBeenCalledWith('blockedInDeploymentSave');
    },
  );

  it('saves an agent it runs', async () => {
    mocks.saved = { agents: [agent({ name: 'gemini-cli', command: 'gemini', args: [] })] };
    await openEditor();
    await vi.waitFor(() => expect(screen.getByText('blockedInDeploymentHint')).toBeTruthy());

    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).toMatchObject({ name: 'gemini-cli', command: 'gemini' });
    expect(mocks.toast.error).not.toHaveBeenCalled();
  });
});
