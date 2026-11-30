/**
 * The Retry button of a failure toast, as the user meets it: drawn by the app's toast host and clicked.
 *
 * `api.retry.test.ts` calls the retry action a toast registers; the registration and the button that triggers it are
 * separate links, and only a rendered host shows that the button exists, carries its label and re-sends the request
 * that failed even though a silent poll ran in between.
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, getApiUrl, showApiError } from '../api';
import { Toaster } from '@/components/primitives/sonner';
import { errorManager } from '@/lib/utils/error-handling';
import { setGlobalTranslator } from '@/services/i18nToastService';

vi.mock('@/lib/deploy-mode', () => ({
  getApiBaseUrl: () => 'http://127.0.0.1:8080/api/v1',
  getBackendBaseUrl: () => 'http://127.0.0.1:8080',
  shouldRedirectToLoginOnAuthFailure: () => true,
  isLocalMode: vi.fn(() => false),
  resolveE2eApiBase: () => '',
}));

vi.mock('@/lib/backend-health', () => ({
  ensureLocalBackendReady: () => Promise.resolve(true),
  markLocalBackendUnreachable: () => undefined,
}));

vi.mock('@/store/useConfigStore', () => ({
  default: { getState: () => ({ personalSettings: undefined }) },
}));

const RETRY_LABEL = 'Retry';

/** The host as the app mounts it; `theme` is pinned because jsdom has no `matchMedia` for the system theme. */
const renderToastHost = () => render(<Toaster theme="light" position="top-right" expand richColors />);

const respond = (status: number, body: unknown) => () =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('the Retry button on a failure toast', () => {
  let answers: Map<string, Array<() => Response>>;
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async (url) => {
    const answer = answers.get(new URL(url).pathname.replace('/api/v1', ''))?.shift();
    if (!answer) {
      throw new Error(`no answer queued for ${url}`);
    }
    return answer();
  });

  const queue = (path: string, ...next: Array<() => Response>) => answers.set(path, next);

  beforeEach(() => {
    answers = new Map();
    fetchMock.mockClear();
    errorManager.clear();
    setGlobalTranslator(
      Object.assign((key: string) => (key === 'common.retry' ? RETRY_LABEL : key), { has: () => false }),
    );
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    // sonner keeps live toasts in a module singleton and replays them to the next host that mounts, so a toast one
    // test leaves behind would be drawn in the next test.
    toast.dismiss();
    vi.unstubAllGlobals();
  });

  it('re-sends the failed request when clicked, although a silent poll ran after the failure', async () => {
    const order = JSON.stringify({ sku: 'a1' });
    queue('/orders', respond(503, { detail: 'Orders busy' }), respond(200, { ok: true }));
    queue('/poll', respond(200, { ok: true }));
    renderToastHost();

    const failure = apiRequest('/orders', { method: 'POST', body: order }).catch((error: unknown) => error);
    const retry = await screen.findByRole('button', { name: RETRY_LABEL });
    expect(await failure).toBeInstanceOf(ApiError);
    await apiRequest('/poll', { silent: true });

    await userEvent.click(retry);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      getApiUrl('/orders'),
      getApiUrl('/poll'),
      getApiUrl('/orders'),
    ]);
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: 'POST', body: order });
  });

  it('is not drawn for an error that does not know its request', async () => {
    renderToastHost();

    showApiError(new ApiError('Gateway timeout', 40408, [], undefined, 'TIMEOUT_ERROR', 'high', true, 3000));

    expect(await screen.findByText('Gateway timeout')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: RETRY_LABEL })).toBeNull();
  });
});
