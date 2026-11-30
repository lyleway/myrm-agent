import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { wikiService } from '../service';

const toastMock = vi.hoisted(() =>
  Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() }),
);

vi.mock('@/lib/utils/toast', () => ({ toast: toastMock }));

vi.mock('@/lib/deploy-mode', () => ({
  getApiBaseUrl: () => 'http://127.0.0.1:8080/api/v1',
  getBackendBaseUrl: () => 'http://127.0.0.1:8080',
  shouldRedirectToLoginOnAuthFailure: () => true,
  isLocalMode: vi.fn(() => true),
  resolveE2eApiBase: () => '',
}));

vi.mock('@/lib/backend-health', () => ({
  ensureLocalBackendReady: () => Promise.resolve(true),
  markLocalBackendUnreachable: () => undefined,
}));

vi.mock('@/lib/local-backend-dev', () => ({
  BACKEND_UNREACHABLE_CODE: 'BACKEND_UNREACHABLE',
  resolveBackendUnreachableMessage: () => Promise.resolve('Backend not reachable. Run: myrm start.'),
}));

vi.mock('@/store/useConfigStore', () => ({
  default: { getState: () => ({ personalSettings: undefined }) },
}));

describe('wikiService.approveEdit when the page changed after its draft was written', () => {
  const originalFetch = globalThis.fetch;
  const refusal = {
    detail: {
      code: 'stale_base',
      message: "'Topic' changed after this draft was written. Regenerate the draft before approving.",
    },
  };

  const answerWith = (status: number, body: unknown) => {
    const text = () => Promise.resolve(JSON.stringify(body));
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status,
      text,
      clone: () => ({ text }),
      headers: new Headers(),
    });
    Object.defineProperty(globalThis, 'fetch', { configurable: true, value: fetchMock });
    return fetchMock;
  };

  beforeEach(() => {
    toastMock.error.mockClear();
    toastMock.warning.mockClear();
  });

  afterEach(() => {
    Object.defineProperty(globalThis, 'fetch', { configurable: true, value: originalFetch });
  });

  it('hands the caller the 409 with its business code, so the panel can word the refusal itself', async () => {
    const fetchMock = answerWith(409, refusal);

    await expect(wikiService.approveEdit(7, undefined, 'agent_dev')).rejects.toMatchObject({
      code: 409,
      businessCode: 'stale_base',
      message: refusal.detail.message,
    });

    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8080/api/v1/wiki/pending/7/approve?agent_id=agent_dev',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('raises no generic toast of its own: the panel shows the one localized notice', async () => {
    answerWith(409, refusal);

    await expect(wikiService.approveEdit(7)).rejects.toBeDefined();
    // The generic toast is raised after a lazy import, so give it the time it would need to appear.
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(toastMock.error).not.toHaveBeenCalled();
    expect(toastMock.warning).not.toHaveBeenCalled();
  });

  it('does raise the generic toast for an ordinary server failure, so the silence above is no broken probe', async () => {
    answerWith(500, { detail: 'Scheduler unavailable' });

    await expect(wikiService.approveEdit(7)).rejects.toBeDefined();

    await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalledTimes(1));
  });
});
