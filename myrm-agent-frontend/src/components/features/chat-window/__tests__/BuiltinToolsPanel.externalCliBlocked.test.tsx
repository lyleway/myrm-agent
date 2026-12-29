'use client';

import { act, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { BuiltinToolsPanel } from '../agent-config-panel/BuiltinToolsPanel';

const mocks = vi.hoisted(() => ({
  agents: [] as { enabled: boolean; command: string }[],
  statuses: [] as unknown[],
  /** Whether the manager has read the saved agents yet; `get` answers nothing before that. */
  loaded: true,
  /** What `ensureKeyLoaded` answers; a pending promise models a slow first read. */
  known: undefined as Promise<boolean> | undefined,
}));

vi.mock('@/lib/router-link', () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => <a href={href}>{children}</a>,
}));
vi.mock('@/hooks/billing/useFeatureEntitlements', () => ({
  useFeatureEntitlements: () => ({ canUseCron: true, isLoading: false }),
}));
vi.mock('../agent-config-panel/MediaCredentialInline', () => ({ MediaCredentialInline: () => null }));
vi.mock('../agent-config-panel/CuPermissionInline', () => ({ CuPermissionInline: () => null }));
vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({
    get: () => (mocks.loaded ? { agents: mocks.agents } : null),
    ensureKeyLoaded: () => mocks.known ?? Promise.resolve(true),
  }),
}));
vi.mock('@/services/external-agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/external-agents')>()),
  getExternalAgentAuthStatus: async () => mocks.statuses,
}));
vi.mock('@/lib/deploy-mode', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/deploy-mode')>()),
  isSandbox: () => true,
  isLocalMode: () => false,
}));

const tPanel = (key: string) => key;

const row = (backend: string, availableInDeployment: boolean) => ({
  backend,
  installed: availableInDeployment,
  authenticated: false,
  availableInDeployment,
});

const renderPanel = (onExternalCliBackendReady?: (ready: boolean | null) => void) =>
  render(
    <BuiltinToolsPanel
      localBuiltinTools={['external_cli']}
      onExternalCliBackendReady={onExternalCliBackendReady}
      setLocalBuiltinTools={vi.fn()}
      localAutoRestoreDomains={[]}
      setLocalAutoRestoreDomains={vi.fn()}
      setLocalBrowserSource={vi.fn()}
      setLocalDialogPolicy={vi.fn()}
      setLocalSessionRecording={vi.fn()}
      t={(key: string) => key}
      tAgent={(key: string) => key}
      tPanel={tPanel}
    />,
  );

describe('BuiltinToolsPanel external CLI section in a deployment that does not run every agent', () => {
  beforeEach(() => {
    mocks.statuses = [row('claude', false), row('codex', false), row('gemini', true)];
    mocks.loaded = true;
    mocks.known = undefined;
  });

  it('says the configured agents cannot run here when none of them can', async () => {
    mocks.agents = [{ enabled: true, command: 'claude' }];
    renderPanel();

    expect(await screen.findByText('externalCliBlockedHint')).toBeInTheDocument();
    expect(screen.queryByText('externalCliUnavailableHint')).not.toBeInTheDocument();
  });

  it('does not say it while an agent the deployment runs is configured', async () => {
    mocks.agents = [
      { enabled: true, command: 'claude' },
      { enabled: true, command: 'gemini' },
    ];
    renderPanel();

    // The server's answer arrives after the first render; let it be applied before looking.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(screen.getByText('externalCliSetupHint')).toBeInTheDocument();
    expect(screen.queryByText('externalCliBlockedHint')).not.toBeInTheDocument();
    expect(screen.queryByText('externalCliUnavailableHint')).not.toBeInTheDocument();
  });

  it('claims nothing about the configured agents until they are known', async () => {
    mocks.agents = [{ enabled: true, command: 'gemini' }];
    mocks.loaded = false;
    let known: (value: boolean) => void = () => {};
    mocks.known = new Promise<boolean>((resolve) => (known = resolve));
    const onBackendReady = vi.fn();
    renderPanel(onBackendReady);

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(screen.queryByText('externalCliNoBackendHint')).not.toBeInTheDocument();
    expect(onBackendReady).not.toHaveBeenCalledWith(false);
    expect(onBackendReady).not.toHaveBeenCalledWith(true);

    await act(async () => {
      mocks.loaded = true;
      known(true);
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(onBackendReady).toHaveBeenLastCalledWith(true);
    expect(screen.queryByText('externalCliNoBackendHint')).not.toBeInTheDocument();
  });

  it('claims nothing, and does not look at the deployment, when the saved agents cannot be read', async () => {
    mocks.loaded = false;
    mocks.known = Promise.resolve(false);
    const onBackendReady = vi.fn();
    renderPanel(onBackendReady);

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(screen.queryByText('externalCliNoBackendHint')).not.toBeInTheDocument();
    expect(onBackendReady).not.toHaveBeenCalledWith(false);
    expect(onBackendReady).not.toHaveBeenCalledWith(true);
  });
});
