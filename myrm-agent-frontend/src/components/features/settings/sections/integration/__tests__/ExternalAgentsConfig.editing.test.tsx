/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { agentRow, knownContracts, newContract, type KnownBackend } from './knownAgents';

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

describe('ExternalAgentsConfig environment variables', () => {
  beforeEach(() => {
    mocks.statuses = [];
    mocks.set.mockClear();
    mocks.toast.error.mockClear();
    mocks.saved = { agents: [agent({ env: { ANTHROPIC_API_KEY: 'sk-old', HTTPS_PROXY: 'http://proxy:8080' } })] };
  });

  it('opens the stored variables for editing, values masked', async () => {
    await openEditor();

    const group = screen.getByRole('group', { name: 'env' });
    expect(
      within(group)
        .getAllByLabelText('keyPlaceholder')
        .map((input) => (input as HTMLInputElement).value),
    ).toEqual(['ANTHROPIC_API_KEY', 'HTTPS_PROXY']);
    for (const value of within(group).getAllByLabelText('valuePlaceholder')) {
      expect(value).toHaveAttribute('type', 'password');
    }
  });

  it('saves a changed value together with the agent', async () => {
    await openEditor();
    const [key] = screen.getAllByLabelText('valuePlaceholder');

    await userEvent.clear(key);
    await userEvent.type(key, 'sk-new');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().env).toEqual({ ANTHROPIC_API_KEY: 'sk-new', HTTPS_PROXY: 'http://proxy:8080' });
  });

  it('stores no environment once every variable is removed', async () => {
    await openEditor();

    for (const remove of screen.getAllByRole('button', { name: 'envRemove' })) {
      await userEvent.click(remove);
    }
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).not.toHaveProperty('env');
  });

  it('saves a variable added to an agent that had none', async () => {
    mocks.saved = { agents: [agent()] };
    await openEditor();

    await userEvent.click(screen.getByRole('button', { name: 'envAdd' }));
    await userEvent.type(screen.getByLabelText('keyPlaceholder'), 'OPENAI_API_KEY');
    await userEvent.type(screen.getByLabelText('valuePlaceholder'), 'sk-1');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().env).toEqual({ OPENAI_API_KEY: 'sk-1' });
  });

  it('leaves out a line that was added and never filled in', async () => {
    mocks.saved = { agents: [agent()] };
    await openEditor();

    await userEvent.click(screen.getByRole('button', { name: 'envAdd' }));
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).not.toHaveProperty('env');
  });

  it('refuses to save a name that cannot be used and says why', async () => {
    mocks.saved = { agents: [agent()] };
    await openEditor();

    await userEvent.click(screen.getByRole('button', { name: 'envAdd' }));
    await userEvent.type(screen.getByLabelText('keyPlaceholder'), '1BAD');
    await userEvent.type(screen.getByLabelText('valuePlaceholder'), 'v');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(mocks.set).not.toHaveBeenCalled();
    expect(mocks.toast.error).toHaveBeenCalledWith('envFixBeforeSave');
    expect(screen.getByText('envNameInvalid')).toBeInTheDocument();
  });

  it('keeps the settings of the agent that the form does not show', async () => {
    mocks.saved = { agents: [agent({ timeout: 900, maxResponseChars: 20000, env: { A: '1' } })] };
    await openEditor();

    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).toMatchObject({ timeout: 900, maxResponseChars: 20000, env: { A: '1' } });
  });

  it('starts a new agent without variables and keeps typed ones when a preset is chosen', async () => {
    mocks.saved = { agents: [] };
    mocks.catalog = knownContracts();
    render(<ExternalAgentsConfig />);
    await userEvent.click(await screen.findByRole('button', { name: 'add' }));
    expect(screen.queryByLabelText('keyPlaceholder')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'envAdd' }));
    await userEvent.type(screen.getByLabelText('keyPlaceholder'), 'HTTPS_PROXY');
    await userEvent.click(await screen.findByRole('button', { name: 'Claude Code' }));

    expect(screen.getByLabelText('keyPlaceholder')).toHaveValue('HTTPS_PROXY');
    expect(screen.getByDisplayValue('claude-code')).toBeInTheDocument();
  });
});

describe('ExternalAgentsConfig auth mode', () => {
  const status = (backend: KnownBackend, subscriptionLoginAllowed: boolean) =>
    agentRow(backend, { subscriptionLoginAllowed });

  beforeEach(() => {
    mocks.set.mockClear();
    mocks.saved = { agents: [agent({ authMode: 'subscription' })] };
  });

  const openAuthModeSelect = async () => {
    await openEditor();
    // The server's answer arrives after the first render.
    await vi.waitFor(() => expect(screen.getByText('authModeHostedHint', { exact: false })).toBeTruthy());
  };

  const authModeOptions = async () => {
    const trigger = screen.getAllByRole('combobox').find((select) => /^authMode/.test(select.textContent ?? ''));
    await userEvent.click(trigger as HTMLElement);
    return screen.getAllByRole('option').map((option) => option.textContent);
  };

  it('offers subscription and API key where login is allowed', async () => {
    mocks.statuses = [status('claude', true), status('codex', true)];
    await openEditor();

    expect(await screen.findByText('authModeHint')).toBeInTheDocument();
    expect(screen.queryByText('authModeHostedHint')).not.toBeInTheDocument();
    expect(await authModeOptions()).toEqual(['authModeSubscription', 'authModeApiKey']);
  });

  it('offers only the API key where the deployment keeps no subscription login, and stores it', async () => {
    mocks.statuses = [status('claude', false), status('codex', false)];
    await openAuthModeSelect();

    expect(screen.queryByText('authModeHint')).not.toBeInTheDocument();
    expect(await authModeOptions()).toEqual(['authModeApiKey']);
    await userEvent.keyboard('{Escape}');

    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent().authMode).toBe('api_key');
  });
});
describe('ExternalAgentsConfig an engine that does not ask before it acts', () => {
  const piAgent = agent({ name: 'pi', command: 'pi', type: 'acp', args: [] });

  beforeEach(() => {
    mocks.set.mockClear();
    mocks.toast.error.mockClear();
    mocks.saved = { agents: [piAgent] };
    mocks.catalog = knownContracts();
  });

  it('shows the no-ask hint and refuses to save while it is still on Ask first', async () => {
    mocks.catalog = [...knownContracts(), newContract('pi', 'acp', { asksBeforeActing: false })];
    await openEditor();

    expect(await screen.findByText('permissionHintNoAsk')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(mocks.set).not.toHaveBeenCalled();
    expect(mocks.toast.error).toHaveBeenCalledWith('permissionNoAskNeedsFullAutonomy');
  });

  it('disables Ask first and lets Full Autonomy save', async () => {
    mocks.catalog = [...knownContracts(), newContract('pi', 'acp', { asksBeforeActing: false })];
    await openEditor();
    expect(await screen.findByText('permissionHintNoAsk')).toBeInTheDocument();

    const trigger = within(screen.getByTestId('external-agent-permission-mode')).getByRole('combobox');
    await userEvent.click(trigger);
    expect(screen.getByRole('option', { name: 'permissionSafe' })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByRole('option', { name: 'permissionAllowAll' })).not.toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(screen.getByRole('option', { name: 'permissionAllowAll' }));
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).toMatchObject({ command: 'pi', permissionMode: 'allow_all' });
  });

  it('leaves an engine that asks on the existing hint and allows saving Ask first', async () => {
    mocks.saved = { agents: [agent()] };
    await openEditor();

    expect(await screen.findByText('permissionHintAsk')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(savedAgent()).toMatchObject({ permissionMode: 'safe' });
    expect(mocks.toast.error).not.toHaveBeenCalled();
  });
});
