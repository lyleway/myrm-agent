import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mintVoiceTicket, storeMobilePairToken } from '../mobileRemote';
import { BACKEND, jsonResponse, kit, plainPage, securePage, SESSION } from './mobileRemoteKit';

vi.mock('@/lib/e2ee/sessionManager', async () => (await import('./mobileRemoteKit')).sessionManagerMock());
vi.mock('@/lib/e2ee/sealedFetch', async () => (await import('./mobileRemoteKit')).sealedFetchMock());
vi.mock('@/lib/utils/apiConfig', async () => (await import('./mobileRemoteKit')).apiConfigMock());

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.resetAllMocks();
  sessionStorage.clear();
  window.history.replaceState(null, '', '/mobile');
  plainPage();
  fetchMock.mockResolvedValue(jsonResponse({ data: { ok: true } }));
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('mintVoiceTicket', () => {
  const TICKET_URL = `${BACKEND}/api/v1/remote-access/pairing-token/ws-ticket`;

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('trades the pair token, sealed inside the secure session, for a voice ticket', async () => {
    securePage();
    storeMobilePairToken('pair-1');
    kit.sealedFetch.mockResolvedValue(jsonResponse({ data: { ticket: 'ticket-1' } }));

    await expect(mintVoiceTicket()).resolves.toBe('ticket-1');

    expect(kit.sealedFetch).toHaveBeenCalledWith(
      SESSION,
      TICKET_URL,
      expect.objectContaining({ method: 'POST', credentials: 'include', signal: expect.any(AbortSignal) }),
      { pairToken: 'pair-1' },
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('abandons a trade that stalls, so the microphone is not left waiting on it', async () => {
    securePage();
    storeMobilePairToken('pair-1');
    const budget = new AbortController();
    const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(budget.signal);
    kit.sealedFetch.mockImplementation(
      (_session, _url, init) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(init.signal?.reason));
        }),
    );

    const trade = mintVoiceTicket();
    await vi.waitFor(() => expect(kit.sealedFetch).toHaveBeenCalledTimes(1));
    budget.abort(new DOMException('The operation timed out', 'TimeoutError'));

    await expect(trade).resolves.toBeNull();
    expect(timeout).toHaveBeenCalledWith(8_000);
  });

  it('asks for nothing when the page holds no pair token', async () => {
    securePage();

    await expect(mintVoiceTicket()).resolves.toBeNull();

    expect(kit.sealedFetch).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('is null when the desktop refuses the trade', async () => {
    securePage();
    storeMobilePairToken('pair-1');
    kit.sealedFetch.mockResolvedValue(jsonResponse({ detail: 'Only a control token can open a voice socket' }, 403));

    await expect(mintVoiceTicket()).resolves.toBeNull();
  });

  it('is null when the trade fails on the network', async () => {
    securePage();
    storeMobilePairToken('pair-1');
    kit.sealedFetch.mockRejectedValue(new TypeError('Failed to fetch'));

    await expect(mintVoiceTicket()).resolves.toBeNull();
  });

  it('is null when the answer carries no ticket', async () => {
    securePage();
    storeMobilePairToken('pair-1');

    await expect(mintVoiceTicket()).resolves.toBeNull();
  });

  it('does not send the token in the open from a page without a desktop key', async () => {
    storeMobilePairToken('pair-1');

    await expect(mintVoiceTicket()).resolves.toBeNull();

    expect(JSON.stringify(fetchMock.mock.calls)).not.toContain('pair-1');
  });
});
