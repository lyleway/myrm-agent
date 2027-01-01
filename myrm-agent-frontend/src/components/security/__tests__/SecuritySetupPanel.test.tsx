import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SecuritySetupHints } from '../types';

type SavedSettings = { monitoredGithubRepos?: string[] } | null;

const manager = vi.hoisted(() => ({
  ensureKeyLoaded: vi.fn<(key: string) => Promise<boolean>>(),
  get: vi.fn<(key: string) => SavedSettings>(),
  set: vi.fn(),
  forceSync: vi.fn<() => Promise<{ success: boolean }>>(),
  subscribe: vi.fn<(key: string, listener: () => void) => () => void>(),
}));

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/lib/router-link', () => ({
  default: ({ children, href }: { children: ReactNode; href: string }) => <a href={href}>{children}</a>,
}));

vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => manager,
}));

import { SecuritySetupPanel } from '../SecuritySetupPanel';

const hints: SecuritySetupHints = {
  deployMode: 'local',
  isSandbox: false,
  cpIngressConfigured: false,
  githubTokenConfigured: true,
  webhookTenantId: null,
  webhookUrl: null,
  cpWebhookSecretEnv: '',
};

function renderPanel() {
  return render(<SecuritySetupPanel setupHints={hints} urlCopied={false} onCopyWebhookUrl={vi.fn()} />);
}

function repoInputValues(): string[] {
  return screen.queryAllByRole('textbox').map((input) => (input as HTMLInputElement).value);
}

describe('SecuritySetupPanel monitored repositories', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    manager.get.mockReturnValue({ monitoredGithubRepos: ['acme/app'] });
    manager.ensureKeyLoaded.mockResolvedValue(true);
    manager.forceSync.mockResolvedValue({ success: true });
    manager.subscribe.mockReturnValue(() => undefined);
  });

  it('opens the editor on the saved repositories, not on an empty list, once the sync delivered them', async () => {
    let deliver: (known: boolean) => void = () => undefined;
    manager.ensureKeyLoaded.mockReturnValue(new Promise<boolean>((resolve) => (deliver = resolve)));

    renderPanel();
    expect(screen.queryAllByRole('textbox')).toHaveLength(0);

    await act(async () => deliver(true));

    expect(repoInputValues()).toEqual(['acme/app']);
  });

  it('stays closed while the saved repositories cannot be read, so nothing can be saved over them', async () => {
    manager.ensureKeyLoaded.mockResolvedValue(false);

    renderPanel();
    await act(async () => undefined);

    expect(screen.queryAllByRole('textbox')).toHaveLength(0);
    expect(manager.set).not.toHaveBeenCalled();
  });

  it('opens an empty row when the server confirmed that nothing is saved', async () => {
    manager.get.mockReturnValue(null);

    renderPanel();

    await waitFor(() => expect(repoInputValues()).toEqual(['']));
  });

  it('saves the cleaned list and pushes it to the server', async () => {
    renderPanel();
    await waitFor(() => expect(repoInputValues()).toEqual(['acme/app']));

    fireEvent.click(screen.getByRole('button', { name: 'monitoredReposAdd' }));
    fireEvent.change(screen.getAllByRole('textbox')[1], { target: { value: ' acme / tools ' } });
    fireEvent.click(screen.getByRole('button', { name: 'monitoredReposSave' }));

    await waitFor(() => expect(screen.getByText('monitoredReposSaved')).toBeInTheDocument());
    expect(manager.set).toHaveBeenCalledWith('securityDashboardSettings', {
      monitoredGithubRepos: ['acme/app', 'acme/tools'],
    });
    expect(manager.forceSync).toHaveBeenCalledTimes(1);
  });

  it('refuses an entry that is not owner/name and saves nothing', async () => {
    renderPanel();
    await waitFor(() => expect(repoInputValues()).toEqual(['acme/app']));

    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'not-a-repo' } });
    fireEvent.click(screen.getByRole('button', { name: 'monitoredReposSave' }));

    expect(await screen.findByText('monitoredReposInvalid')).toBeInTheDocument();
    expect(manager.set).not.toHaveBeenCalled();
  });

  it('follows a later change of the saved repositories', async () => {
    renderPanel();
    await waitFor(() => expect(repoInputValues()).toEqual(['acme/app']));
    const listener = manager.subscribe.mock.calls[0][1];

    manager.get.mockReturnValue({ monitoredGithubRepos: ['acme/other'] });
    act(() => listener());

    expect(repoInputValues()).toEqual(['acme/other']);
  });

  it('stops listening when it is removed', () => {
    const unsubscribe = vi.fn();
    manager.subscribe.mockReturnValue(unsubscribe);

    renderPanel().unmount();

    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });
});
