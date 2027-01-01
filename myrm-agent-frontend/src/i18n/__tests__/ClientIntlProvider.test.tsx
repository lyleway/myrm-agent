import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';

const stableT = (key: string) => key;
const loadDeferredMock = vi.hoisted(() => vi.fn());

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
  IntlProvider: ({ children, messages }: { children: ReactNode; messages: unknown }) => (
    <>
      <output data-testid="provider-messages">{JSON.stringify(messages)}</output>
      {children}
    </>
  ),
}));
vi.mock('@/i18n/client-messages', () => ({
  loadClientDeferredMessages: loadDeferredMock,
}));

import ClientIntlProvider from '@/i18n/ClientIntlProvider';
import { useDeferredLocaleReady } from '@/i18n/deferred-locale-context';
import type { Messages } from '@/i18n/locale-manifest';

function DeferredReadyProbe() {
  const ready = useDeferredLocaleReady();
  return <span data-testid="deferred-ready">{ready ? 'yes' : 'no'}</span>;
}

const shellMessages = {
  chat: { title: 'Chat' },
  settings: {
    defaultModel: { searchModels: 'Search models' },
  },
} as unknown as Messages;

describe('ClientIntlProvider deferred locale', () => {
  beforeEach(() => {
    loadDeferredMock.mockReset();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    sessionStorage.removeItem('e2e_skip_deferred_locale');
  });

  it('sets deferredLocaleReady after the deferred chunks load', async () => {
    loadDeferredMock.mockResolvedValue({ settings: { account: { title: 'Account' } } });

    render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    expect(screen.getByTestId('deferred-ready')).toHaveTextContent('no');
    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(screen.getByTestId('provider-messages')).toHaveTextContent('Account');
  });

  it('asks the loader for the active locale', async () => {
    loadDeferredMock.mockResolvedValue({});

    render(
      <ClientIntlProvider locale="zh" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(loadDeferredMock).toHaveBeenCalledWith('zh');
  });

  it('degrades to shell messages when the deferred chunks fail', async () => {
    loadDeferredMock.mockRejectedValue(new Error('chunk failed'));

    render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(loadDeferredMock).toHaveBeenCalledTimes(1);
  });

  it('skips the deferred load when e2e sessionStorage flag is set', async () => {
    sessionStorage.setItem('e2e_skip_deferred_locale', 'true');

    render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(loadDeferredMock).not.toHaveBeenCalled();
  });

  it('ignores the e2e sessionStorage flag in a production build', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    sessionStorage.setItem('e2e_skip_deferred_locale', 'true');
    loadDeferredMock.mockResolvedValue({});

    render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(loadDeferredMock).toHaveBeenCalledTimes(1);
  });

  it('starts over from the new shell messages when they change', async () => {
    loadDeferredMock.mockResolvedValueOnce({ settings: { account: { title: 'Account' } } });

    const { rerender } = render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(screen.getByTestId('provider-messages')).toHaveTextContent('Account');

    let releaseSecondLoad: () => void = () => undefined;
    loadDeferredMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          releaseSecondLoad = () => resolve({ settings: { account: { title: '账户' } } });
        }),
    );
    rerender(
      <ClientIntlProvider locale="zh" shellMessages={{ chat: { title: '对话' } } as unknown as Messages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    expect(screen.getByTestId('deferred-ready')).toHaveTextContent('no');
    expect(screen.getByTestId('provider-messages')).toHaveTextContent('对话');
    expect(screen.getByTestId('provider-messages')).not.toHaveTextContent('Account');

    releaseSecondLoad();
    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(screen.getByTestId('provider-messages')).toHaveTextContent('账户');
    expect(loadDeferredMock).toHaveBeenCalledTimes(2);
  });

  it('does not load the deferred bundle on chat routes', async () => {
    render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred={false}>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(loadDeferredMock).not.toHaveBeenCalled();
  });

  it('loads deferred messages when navigating from a chat route to a deferred route', async () => {
    loadDeferredMock.mockResolvedValue({ settings: { account: { title: 'Account' } } });

    const { rerender } = render(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred={false}>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );
    expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    expect(loadDeferredMock).not.toHaveBeenCalled();

    rerender(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );
    expect(screen.getByTestId('deferred-ready')).toHaveTextContent('no');
    await waitFor(() => {
      expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    });
    expect(screen.getByTestId('provider-messages')).toHaveTextContent('Account');
    expect(loadDeferredMock).toHaveBeenCalledTimes(1);

    rerender(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred={false}>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );
    expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    expect(screen.getByTestId('provider-messages')).not.toHaveTextContent('Account');

    rerender(
      <ClientIntlProvider locale="en" shellMessages={shellMessages} needsDeferred>
        <DeferredReadyProbe />
      </ClientIntlProvider>,
    );
    expect(screen.getByTestId('deferred-ready')).toHaveTextContent('yes');
    expect(loadDeferredMock).toHaveBeenCalledTimes(1);
  });
});
