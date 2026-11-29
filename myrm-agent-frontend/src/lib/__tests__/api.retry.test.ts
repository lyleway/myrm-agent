/**
 * The Retry button on a failure toast replays the request that failed, whatever ran after it.
 *
 * Every request, including a silent background poll, can run between the failure and the click, so a retry that
 * reads "the last request" re-sends the poll and the failed operation is never redone.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest, getApiUrl, showApiError } from '../api';
import { errorManager } from '@/lib/utils/error-handling';
import { setGlobalTranslator } from '@/services/i18nToastService';

const toastMock = vi.hoisted(() =>
  Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() }),
);

vi.mock('@/lib/utils/toast', () => ({ toast: toastMock }));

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

type Answer = () => Response;
type RetryAction = { label: string; onClick: () => void };

const respond =
  (status: number, body: unknown): Answer =>
  () =>
    new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const busy = (detail: string): Answer => respond(503, { detail });
const fine = respond(200, { ok: true });

describe('the Retry action of a failed request', () => {
  let answers: Map<string, Answer[]>;
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async (url) => {
    const answer = answers.get(new URL(url).pathname.replace('/api/v1', ''))?.shift();
    if (!answer) {
      throw new Error(`no answer queued for ${url}`);
    }
    return answer();
  });

  const queue = (path: string, ...next: Answer[]) => answers.set(path, [...(answers.get(path) ?? []), ...next]);
  const requestedUrls = () => fetchMock.mock.calls.map(([url]) => url);
  const toastedRetryAction = (toastIndex: number): RetryAction => {
    const action = toastMock.error.mock.calls[toastIndex]?.[1]?.action as RetryAction | undefined;
    expect(action, `toast ${toastIndex} offers a retry`).toBeDefined();
    return action as RetryAction;
  };

  beforeEach(() => {
    answers = new Map();
    fetchMock.mockClear();
    toastMock.error.mockClear();
    toastMock.warning.mockClear();
    errorManager.clear();
    setGlobalTranslator(Object.assign((key: string) => key, { has: () => false }));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('replays the failed request even after a silent poll has run since', async () => {
    const order = JSON.stringify({ sku: 'a1' });
    queue('/orders', busy('Orders busy'), fine);
    queue('/poll', fine);

    await expect(apiRequest('/orders', { method: 'POST', body: order })).rejects.toBeInstanceOf(ApiError);
    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));
    await apiRequest('/poll', { silent: true });

    toastedRetryAction(0).onClick();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));

    expect(requestedUrls()).toEqual([getApiUrl('/orders'), getApiUrl('/poll'), getApiUrl('/orders')]);
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: 'POST', body: order });
  });

  it('replays the failed request when nothing ran in between', async () => {
    queue('/orders', busy('Orders busy'), fine);

    await expect(apiRequest('/orders', { method: 'POST', body: '{}' })).rejects.toBeInstanceOf(ApiError);
    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));
    toastedRetryAction(0).onClick();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));

    expect(requestedUrls()).toEqual([getApiUrl('/orders'), getApiUrl('/orders')]);
  });

  it('keeps each failure bound to its own request when several fail before any click', async () => {
    queue('/orders', busy('Orders busy'), fine);
    queue('/invoices', busy('Invoices busy'), fine);

    await expect(apiRequest('/orders', { method: 'POST' })).rejects.toBeInstanceOf(ApiError);
    await expect(apiRequest('/invoices', { method: 'POST' })).rejects.toBeInstanceOf(ApiError);
    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(2));

    toastedRetryAction(0).onClick();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    toastedRetryAction(1).onClick();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));

    expect(requestedUrls().slice(2)).toEqual([getApiUrl('/orders'), getApiUrl('/invoices')]);
  });

  it('replays with the same timeout and the same form body', async () => {
    const timeoutSpy = vi.spyOn(AbortSignal, 'timeout');
    const upload = new FormData();
    upload.append('note', 'hello');
    queue('/uploads', busy('Uploads busy'), fine);

    await expect(apiRequest('/uploads', { method: 'POST', body: upload, timeout: 12_345 })).rejects.toBeInstanceOf(
      ApiError,
    );
    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));
    toastedRetryAction(0).onClick();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));

    expect(timeoutSpy.mock.calls.map(([ms]) => ms)).toEqual([12_345, 12_345]);
    expect(fetchMock.mock.calls[1][1]?.body).toBe(upload);
    expect(upload.get('note')).toBe('hello');
  });

  it('lets a replay report its own failure, even when the original call was silent', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    queue('/orders', busy('Orders busy'), busy('Orders still busy'));

    const failure = await apiRequest('/orders', { method: 'POST', silent: true }).catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(ApiError);
    expect(toastMock.error).not.toHaveBeenCalled();

    showApiError(failure);
    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));
    toastedRetryAction(0).onClick();

    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(2));
    expect(toastMock.error.mock.calls[1][0]).toBe('Orders still busy');
  });

  it('offers no retry for an error that does not know its request', async () => {
    const timeout = new ApiError('Gateway timeout', 40408, [], undefined, 'TIMEOUT_ERROR', 'high', true, 3000);

    showApiError(timeout);
    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));

    expect(toastMock.error.mock.calls[0][1].action).toBeUndefined();
  });

  it('offers no retry for a failure that retrying cannot fix, although the request is known', async () => {
    queue('/orders', respond(409, { detail: 'Order already exists' }));

    const failure = await apiRequest('/orders', { method: 'POST', silent: true }).catch((error: unknown) => error);
    expect((failure as ApiError).retriable).toBe(false);
    expect((failure as ApiError).replayRequest).toBeTypeOf('function');

    showApiError(failure);
    await vi.waitFor(() => expect(toastMock.warning).toHaveBeenCalledTimes(1));

    expect(toastMock.warning.mock.calls[0][1].action).toBeUndefined();
  });
});
