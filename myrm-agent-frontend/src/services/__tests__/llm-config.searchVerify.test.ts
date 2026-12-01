/**
 * A search verification the provider answered by turning the credentials away reaches Settings as the one code it
 * tells apart from every other failure, and the form that asked shows the failure itself, so no toast repeats it.
 *
 * The real `apiRequest` and `validateSearchServiceConfig` run; only the network is stubbed. The server sends the
 * business code as a number, and Settings compares the string `apiRequest` makes of it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { apiRequest } from '@/lib/api';
import { isSearchCredentialsRejected, isSoftSearchServiceValidationFailure } from '@/lib/search/searchVerification';
import { errorManager } from '@/lib/utils/error-handling';

import { validateSearchServiceConfig } from '../llm-config';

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

const REJECTED = 'Search provider rejected the credentials';
const NO_RESULTS = 'Search probe returned no results';

const answer502 = (body: unknown) =>
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () => new Response(JSON.stringify(body), { status: 502, headers: { 'content-type': 'application/json' } }),
    ),
  );

const verify = () => validateSearchServiceConfig({ search_service: 'brave', api_key: 'BSA-placeholder' });

describe('validateSearchServiceConfig against a provider that refuses the key', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    toastMock.error.mockClear();
  });

  it.each([
    ['a raised HTTP error, inside `detail`', { detail: { success: false, code: 52004, message: REJECTED } }],
    ['a handled error, at the top level', { success: false, code: 52004, message: REJECTED }],
  ])('reports the rejection from %s and still lets the configuration be saved', async (_case, body) => {
    answer502(body);

    const result = await verify();

    expect(isSearchCredentialsRejected(result)).toBe(true);
    expect(result).toMatchObject({ success: false, message: REJECTED, retriable: false });
    expect(isSoftSearchServiceValidationFailure(result)).toBe(true);
  });

  it('does not call any other failure a rejected key', async () => {
    answer502({ detail: { success: false, code: 52001, message: NO_RESULTS } });

    const result = await verify();

    expect(isSearchCredentialsRejected(result)).toBe(false);
    expect(result).toMatchObject({ success: false, message: NO_RESULTS, retriable: true });
  });

  it('does not call a request that never got an answer a rejected key', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))),
    );

    const result = await verify();

    expect(result.success).toBe(false);
    expect(isSearchCredentialsRejected(result)).toBe(false);
  });

  describe('the global error toast', () => {
    beforeEach(() => errorManager.clear());

    const settled = async () => {
      await vi.dynamicImportSettled();
      await new Promise((resolve) => setTimeout(resolve, 0));
    };

    it.each([
      ['a key the provider refused', { detail: { success: false, code: 52004, message: REJECTED } }],
      ['a search that found nothing', { detail: { success: false, code: 52001, message: NO_RESULTS } }],
    ])('is not raised for %s: the form that asked shows the failure itself', async (_case, body) => {
      answer502(body);
      // Control: an ordinary request that fails the same way raises it within the time this test waits.
      await apiRequest('/integrations/search/verify', { method: 'POST' }).catch(() => undefined);
      await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));
      toastMock.error.mockClear();
      errorManager.clear();

      await verify();
      await settled();

      expect(toastMock.error).not.toHaveBeenCalled();
    });
  });
});
