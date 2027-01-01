import { act, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ExternalCliConfigSection } from '../ExternalCliConfigSection';

const mocks = vi.hoisted(() => ({
  agents: [] as { enabled: boolean; command: string }[],
  /** What the deployment answers; a rejection models detection being unavailable. */
  detect: (async () => []) as () => Promise<unknown[]>,
}));

vi.mock('@/lib/router-link', () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => <a href={href}>{children}</a>,
}));
vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({
    get: () => ({ agents: mocks.agents }),
    ensureKeyLoaded: async () => true,
  }),
}));
vi.mock('@/services/external-agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/external-agents')>()),
  getExternalAgentAuthStatus: () => mocks.detect(),
}));
vi.mock('@/lib/deploy-mode', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/deploy-mode')>()),
  isLocalMode: () => true,
}));

const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

const tPanel = (key: string) => key;

describe('ExternalCliConfigSection', () => {
  beforeEach(() => {
    mocks.agents = [];
    mocks.detect = async () => [];
  });

  it('tells the parent it does not know yet, then whether a backend can run here', async () => {
    mocks.agents = [{ enabled: true, command: 'gemini' }];
    mocks.detect = async () => [
      { backend: 'gemini', installed: true, authenticated: true, availableInDeployment: true },
    ];
    const onBackendReady = vi.fn();
    render(<ExternalCliConfigSection tPanel={tPanel} onBackendReady={onBackendReady} />);
    await settle();

    expect(onBackendReady.mock.calls[0]).toEqual([null]);
    expect(onBackendReady).toHaveBeenLastCalledWith(true);
    expect(screen.getByText('externalCliPermissionHint')).toBeInTheDocument();
  });

  it('says no backend is configured, and tells the parent so, when no agent is saved', async () => {
    const onBackendReady = vi.fn();
    render(<ExternalCliConfigSection tPanel={tPanel} onBackendReady={onBackendReady} />);
    await settle();

    expect(onBackendReady).toHaveBeenLastCalledWith(false);
    expect(screen.getByText('externalCliNoBackendHint')).toBeInTheDocument();
  });

  it('claims neither state when the deployment cannot be asked', async () => {
    mocks.detect = async () => {
      throw new Error('detection unavailable');
    };
    const onBackendReady = vi.fn();
    render(<ExternalCliConfigSection tPanel={tPanel} onBackendReady={onBackendReady} />);
    await settle();

    expect(onBackendReady).toHaveBeenLastCalledWith(null);
    expect(screen.queryByText('externalCliNoBackendHint')).not.toBeInTheDocument();
    expect(screen.queryByText('externalCliUnavailableHint')).not.toBeInTheDocument();
  });

  it('does not report an answer that arrives after it has been closed', async () => {
    let answer: (rows: unknown[]) => void = () => {};
    mocks.detect = () => new Promise<unknown[]>((resolve) => (answer = resolve));
    const onBackendReady = vi.fn();
    const { unmount } = render(<ExternalCliConfigSection tPanel={tPanel} onBackendReady={onBackendReady} />);
    await settle();

    unmount();
    await act(async () => {
      answer([]);
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(onBackendReady).not.toHaveBeenCalledWith(false);
    expect(onBackendReady).not.toHaveBeenCalledWith(true);
  });
});
