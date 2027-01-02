import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { E2EEHandshakeError } from '@/lib/e2ee/errors';
import { E2EESession } from '@/lib/e2ee/session';

import { MobileWriteNotReplayedError, remoteFetch, storeMobilePairToken } from '../mobileRemote';
import { BACKEND, jsonResponse, kit, securePage, SESSION } from './mobileRemoteKit';

vi.mock('@/lib/e2ee/sessionManager', async () => (await import('./mobileRemoteKit')).sessionManagerMock());
vi.mock('@/lib/e2ee/sealedFetch', async () => (await import('./mobileRemoteKit')).sealedFetchMock());
vi.mock('@/lib/utils/apiConfig', async () => (await import('./mobileRemoteKit')).apiConfigMock());

const CHATS_URL = `${BACKEND}/api/v1/chats`;
const RENEWED = new E2EESession('session-2', new Uint8Array(32), {
  initiatorToResponder: new Uint8Array(32),
  responderToInitiator: new Uint8Array(32),
});
const fetchMock = vi.fn<typeof fetch>();

const sessionUnknown = () =>
  new Response(JSON.stringify({ detail: 'E2EE session expired', code: 'e2ee_session_unknown' }), {
    status: 409,
    headers: { 'content-type': 'application/json' },
  });

beforeEach(() => {
  vi.resetAllMocks();
  sessionStorage.clear();
  window.history.replaceState(null, '', '/mobile');
  securePage();
  storeMobilePairToken('pair-1');
  fetchMock.mockResolvedValue(jsonResponse({ data: { ok: true } }));
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('exact 409 e2ee_session_unknown', () => {
  it.each(['GET', 'HEAD', 'OPTIONS', 'get'])('renews and replays a safe read once for %s', async (method) => {
    kit.sealedFetch
      .mockResolvedValueOnce(sessionUnknown())
      .mockResolvedValueOnce(jsonResponse({ data: { readAgain: true } }));
    kit.renewE2EESession.mockResolvedValue(RENEWED);

    const answer = await remoteFetch(CHATS_URL, { method });

    expect(kit.renewE2EESession).toHaveBeenCalledWith(SESSION, BACKEND);
    expect(kit.sealedFetch).toHaveBeenCalledTimes(2);
    expect(kit.sealedFetch).toHaveBeenNthCalledWith(1, SESSION, CHATS_URL, { method }, { pairToken: 'pair-1' });
    expect(kit.sealedFetch).toHaveBeenNthCalledWith(2, RENEWED, CHATS_URL, { method }, { pairToken: 'pair-1' });
    expect(answer.status).toBe(200);
  });

  it('treats a request without a method as the safe GET it is', async () => {
    kit.sealedFetch.mockResolvedValueOnce(sessionUnknown()).mockResolvedValueOnce(jsonResponse({ data: { ok: true } }));
    kit.renewE2EESession.mockResolvedValue(RENEWED);

    await remoteFetch(CHATS_URL);

    expect(kit.sealedFetch).toHaveBeenCalledTimes(2);
  });

  it.each(['POST', 'PUT', 'PATCH', 'DELETE'])(
    'renews the session then throws MobileWriteNotReplayedError for %s without replaying',
    async (method) => {
      kit.sealedFetch.mockResolvedValueOnce(sessionUnknown());
      kit.renewE2EESession.mockResolvedValue(RENEWED);
      const init = { method, body: '{"a":1}' };

      const failure = await remoteFetch(CHATS_URL, init).catch((error: unknown) => error);

      expect(failure).toBeInstanceOf(MobileWriteNotReplayedError);
      expect(failure).toMatchObject({ code: 'e2ee_session_unknown', status: 409 });
      expect((failure as Error).message).toContain('not replayed');
      expect(kit.renewE2EESession).toHaveBeenCalledWith(SESSION, BACKEND);
      expect(kit.sealedFetch).toHaveBeenCalledTimes(1);
      expect(kit.sealedFetch).toHaveBeenCalledWith(SESSION, CHATS_URL, init, { pairToken: 'pair-1' });
    },
  );

  it('still never replays a write when the renewal itself fails', async () => {
    kit.sealedFetch.mockResolvedValueOnce(sessionUnknown());
    kit.renewE2EESession.mockRejectedValue(new E2EEHandshakeError('failed', 'unreachable'));

    await expect(remoteFetch(CHATS_URL, { method: 'POST', body: '{}' })).rejects.toBeInstanceOf(E2EEHandshakeError);

    expect(kit.sealedFetch).toHaveBeenCalledTimes(1);
  });

  it('does not renew a session for an ordinary 409 or a lookalike code', async () => {
    kit.sealedFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'busy', code: 'agent_busy' }), { status: 409 }),
    );

    const answer = await remoteFetch(CHATS_URL, { method: 'POST', body: '{}' });

    expect(answer.status).toBe(409);
    expect(kit.renewE2EESession).not.toHaveBeenCalled();
    expect(kit.sealedFetch).toHaveBeenCalledTimes(1);
  });

  it('returns a second session refusal on a safe read without renewing a third time', async () => {
    kit.sealedFetch.mockResolvedValue(sessionUnknown());
    kit.renewE2EESession.mockResolvedValue(RENEWED);

    const answer = await remoteFetch(CHATS_URL);

    expect(answer.status).toBe(409);
    expect(kit.renewE2EESession).toHaveBeenCalledTimes(1);
    expect(kit.sealedFetch).toHaveBeenCalledTimes(2);
  });

  it('keeps the pair token inside the seal for both the read and its replay', async () => {
    kit.sealedFetch.mockResolvedValueOnce(sessionUnknown()).mockResolvedValueOnce(jsonResponse({ data: { ok: true } }));
    kit.renewE2EESession.mockResolvedValue(RENEWED);

    await remoteFetch(CHATS_URL);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(kit.ensureE2EESession).toHaveBeenCalledWith(BACKEND);
    for (const call of kit.sealedFetch.mock.calls) {
      expect(call[3]).toEqual({ pairToken: 'pair-1' });
    }
  });
});
