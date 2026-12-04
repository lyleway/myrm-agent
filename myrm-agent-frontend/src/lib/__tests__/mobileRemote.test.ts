import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { E2EEHandshakeError } from '@/lib/e2ee/errors';
import { E2EESession } from '@/lib/e2ee/session';

import {
  buildMobileHubUrl,
  ensureMobileE2EE,
  isMobileRemotePath,
  mintVoiceTicket,
  mobileApiRequest,
  mobileRemotePost,
  remoteFetch,
  remoteFetchNow,
  storeMobilePairToken,
} from '../mobileRemote';
import { BACKEND, jsonResponse, kit, plainPage, SESSION } from './mobileRemoteKit';

vi.mock('@/lib/e2ee/sessionManager', async () => (await import('./mobileRemoteKit')).sessionManagerMock());
vi.mock('@/lib/e2ee/sealedFetch', async () => (await import('./mobileRemoteKit')).sealedFetchMock());
vi.mock('@/lib/utils/apiConfig', async () => (await import('./mobileRemoteKit')).apiConfigMock());

const SERVER_KEY = 'c2VydmVyLWtleQ';
const CHATS_URL = `${BACKEND}/api/v1/chats`;
const RENEWED = new E2EESession('session-2', new Uint8Array(32), {
  initiatorToResponder: new Uint8Array(32),
  responderToInitiator: new Uint8Array(32),
});
const fetchMock = vi.fn<typeof fetch>();

/** The plain 409 a desktop gives to a session it no longer knows. */
const sessionUnknown = () =>
  new Response(JSON.stringify({ detail: 'E2EE session expired', code: 'e2ee_session_unknown' }), {
    status: 409,
    headers: { 'content-type': 'application/json' },
  });

/** A page opened from a link that carries the desktop key, with a session open. */
function securePage(): void {
  kit.ensureE2EESession.mockResolvedValue(SESSION);
  kit.getE2EESession.mockReturnValue(SESSION);
  kit.readServerPublicKey.mockReturnValue(SERVER_KEY);
  kit.sealedFetch.mockResolvedValue(jsonResponse({ data: { ok: true } }));
}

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

describe('isMobileRemotePath', () => {
  it('matches the hub and every page below it', () => {
    expect(isMobileRemotePath('/mobile')).toBe(true);
    expect(isMobileRemotePath('/mobile/status/c-1')).toBe(true);
    expect(isMobileRemotePath('/mobile/takeover/c-1')).toBe(true);
  });

  it('leaves lookalike and unrelated routes inside the desktop shell', () => {
    expect(isMobileRemotePath('/mobile-app')).toBe(false);
    expect(isMobileRemotePath('/settings/mobile')).toBe(false);
    expect(isMobileRemotePath('/')).toBe(false);
  });
});

describe('ensureMobileE2EE', () => {
  it('asks the session manager for the session of this backend', async () => {
    securePage();

    await expect(ensureMobileE2EE()).resolves.toBe(SESSION);

    expect(kit.ensureE2EESession).toHaveBeenCalledWith(BACKEND);
  });

  it('stays unencrypted when the page has no desktop key', async () => {
    await expect(ensureMobileE2EE()).resolves.toBeNull();
  });

  it('lets a failed handshake through, so nothing is sent unprotected', async () => {
    const failure = new E2EEHandshakeError('failed', 'unreachable');
    kit.ensureE2EESession.mockRejectedValue(failure);

    await expect(ensureMobileE2EE()).rejects.toBe(failure);
  });
});

describe('remoteFetch on a page without a desktop key', () => {
  it('sends the request as it is when nothing is paired', async () => {
    const init = { method: 'GET', headers: { Accept: 'application/json' } };

    await remoteFetch(CHATS_URL, init);

    expect(fetchMock).toHaveBeenCalledWith(CHATS_URL, init);
    expect(fetchMock.mock.calls[0]?.[1]).toBe(init);
    expect(kit.sealedFetch).not.toHaveBeenCalled();
  });

  it('never puts the pair token in the open: the request goes out exactly as given', async () => {
    storeMobilePairToken('pair-1');
    const init = { headers: { Accept: 'application/json' } };

    await remoteFetch(CHATS_URL, init);

    expect(fetchMock.mock.calls[0]?.[1]).toBe(init);
    expect(init).toEqual({ headers: { Accept: 'application/json' } });
    expect(JSON.stringify(fetchMock.mock.calls)).not.toContain('pair-1');
  });
});

describe('remoteFetch on a page with a desktop key', () => {
  it('hands the request, the session and the pair token to the secure transport, and nothing goes out plain', async () => {
    securePage();
    storeMobilePairToken('pair-1');
    const init = { method: 'POST', body: '{"a":1}' };

    const answer = await remoteFetch(CHATS_URL, init);

    expect(kit.sealedFetch).toHaveBeenCalledWith(SESSION, CHATS_URL, init, { pairToken: 'pair-1' });
    expect(await answer.json()).toEqual({ data: { ok: true } });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends no pair token before a phone was paired', async () => {
    securePage();

    await remoteFetch(CHATS_URL);

    expect(kit.sealedFetch).toHaveBeenCalledWith(SESSION, CHATS_URL, {}, { pairToken: undefined });
  });

  it('shakes hands before sending, so the very first request is already sealed', async () => {
    securePage();

    await remoteFetch(CHATS_URL);

    expect(kit.ensureE2EESession.mock.invocationCallOrder[0]).toBeLessThan(
      kit.sealedFetch.mock.invocationCallOrder[0] ?? 0,
    );
  });

  it('sends nothing when the handshake fails', async () => {
    storeMobilePairToken('pair-1');
    kit.ensureE2EESession.mockRejectedValue(new E2EEHandshakeError('failed', 'unreachable'));

    await expect(remoteFetch(CHATS_URL)).rejects.toBeInstanceOf(E2EEHandshakeError);

    expect(kit.sealedFetch).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('opens a new session once and sends the request again when the desktop forgot the old one', async () => {
    securePage();
    storeMobilePairToken('pair-1');
    kit.sealedFetch
      .mockResolvedValueOnce(sessionUnknown())
      .mockResolvedValueOnce(jsonResponse({ data: { again: true } }));
    kit.renewE2EESession.mockResolvedValue(RENEWED);
    const init = { method: 'POST', body: '{"a":1}' };

    const answer = await remoteFetch(CHATS_URL, init);

    expect(kit.renewE2EESession).toHaveBeenCalledWith(SESSION, BACKEND);
    expect(kit.sealedFetch).toHaveBeenNthCalledWith(2, RENEWED, CHATS_URL, init, { pairToken: 'pair-1' });
    expect(await answer.json()).toEqual({ data: { again: true } });
  });

  it('retries only once: a second refusal is the answer', async () => {
    securePage();
    kit.sealedFetch.mockImplementation(() => Promise.resolve(sessionUnknown()));
    kit.renewE2EESession.mockResolvedValue(RENEWED);

    const answer = await remoteFetch(CHATS_URL);

    expect(answer.status).toBe(409);
    expect(kit.sealedFetch).toHaveBeenCalledTimes(2);
    expect(kit.renewE2EESession).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['another 409', JSON.stringify({ detail: 'busy', code: 'agent_busy' })],
    ['a 409 without JSON', 'conflict'],
  ])('does not renew the session for %s, and the caller can still read it', async (_name, body) => {
    securePage();
    kit.sealedFetch.mockResolvedValue(new Response(body, { status: 409 }));

    const answer = await remoteFetch(CHATS_URL);

    expect(kit.renewE2EESession).not.toHaveBeenCalled();
    expect(await answer.text()).toBe(body);
  });
});

describe('remoteFetchNow', () => {
  it('sends over the open session in the same task, so a closing page can still send', () => {
    securePage();
    storeMobilePairToken('pair-1');

    void remoteFetchNow(CHATS_URL, { method: 'POST' });

    expect(kit.sealedFetch).toHaveBeenCalledWith(SESSION, CHATS_URL, { method: 'POST' }, { pairToken: 'pair-1' });
  });

  it('sends nothing when the page has a desktop key but no open session yet', async () => {
    kit.readServerPublicKey.mockReturnValue(SERVER_KEY);
    storeMobilePairToken('pair-1');

    await expect(remoteFetchNow(CHATS_URL)).rejects.toBeInstanceOf(E2EEHandshakeError);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(kit.sealedFetch).not.toHaveBeenCalled();
  });

  it('is a plain request without the pair token, sent in the same task, on a page without a desktop key', () => {
    storeMobilePairToken('pair-1');

    void remoteFetchNow(CHATS_URL, { headers: { Accept: 'text/plain' } });

    expect(fetchMock).toHaveBeenCalledWith(CHATS_URL, { headers: { Accept: 'text/plain' } });
  });
});

/** A page opened from this address, as the browser reports it. */
function openedFrom(origin: string): void {
  const url = new URL(origin);
  vi.stubGlobal('window', { location: { protocol: url.protocol, hostname: url.hostname, origin: url.origin } });
}

describe('buildMobileHubUrl', () => {
  it('prefers the tunnel, then the ingress, then the origin of this page', () => {
    openedFrom('http://192.168.1.8:3000');

    expect(buildMobileHubUrl('/mobile', 'https://tunnel.example', 'https://ingress.example')).toBe(
      'https://tunnel.example/mobile',
    );
    expect(buildMobileHubUrl('/mobile', '', 'https://ingress.example')).toBe('https://ingress.example/mobile');
    expect(buildMobileHubUrl('/mobile', '', '')).toBe('http://192.168.1.8:3000/mobile');
  });

  it('uses the address of this page when a phone can open it too', () => {
    openedFrom('https://desktop.example.com');

    expect(buildMobileHubUrl('/mobile', '', '')).toBe('https://desktop.example.com/mobile');
  });

  it.each([
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    'http://127.3.4.5:3000',
    'http://[::1]:3000',
    'http://0.0.0.0:3000',
    'http://desktop.localhost:3000',
    'tauri://localhost',
  ])('gives no link on %s: only this machine can open that address', (origin) => {
    openedFrom(origin);

    expect(buildMobileHubUrl('/mobile#e2ee=KEY&pair=tok', '', '')).toBeNull();
  });

  it('still uses the tunnel or the ingress on a page only this machine can open', () => {
    openedFrom('http://localhost:3000');

    expect(buildMobileHubUrl('/mobile', 'https://tunnel.example', '')).toBe('https://tunnel.example/mobile');
    expect(buildMobileHubUrl('/mobile', '', 'https://ingress.example')).toBe('https://ingress.example/mobile');
  });

  it('joins base and path with exactly one slash', () => {
    expect(buildMobileHubUrl('mobile/hub', 'https://tunnel.example/', '')).toBe('https://tunnel.example/mobile/hub');
    expect(buildMobileHubUrl('/mobile/hub', 'https://tunnel.example', '')).toBe('https://tunnel.example/mobile/hub');
  });

  it('gives no link when there is no page address to put the path on', () => {
    vi.stubGlobal('window', undefined);

    expect(buildMobileHubUrl('mobile', '', '')).toBeNull();
  });

  it('keeps the fragment of the issued path: it carries the desktop key and the pairing token', () => {
    expect(buildMobileHubUrl('/mobile?x=1#e2ee=KEY&pair=tok', 'https://tunnel.example', '')).toBe(
      'https://tunnel.example/mobile?x=1#e2ee=KEY&pair=tok',
    );
  });
});

describe('mobileApiRequest sending', () => {
  it('calls the backend with the session cookie and without the pair token in the open', async () => {
    storeMobilePairToken('pair-1');

    await mobileApiRequest('/api/v1/chats', { method: 'GET' });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(CHATS_URL);
    expect(init).toEqual({ method: 'GET', credentials: 'include' });
  });

  it('sends no pair header before a phone was paired', async () => {
    await mobileApiRequest('/api/v1/chats');

    expect(fetchMock.mock.calls[0]?.[1]?.headers).toBeUndefined();
  });

  it('keeps the headers and the text body it was given', async () => {
    const headers = new Headers({ 'X-Custom': '1' });

    await mobileApiRequest('/api/v1/chats', { method: 'POST', headers, body: '{"a":1}' });

    const init = fetchMock.mock.calls[0]?.[1];
    expect(init?.headers).toBe(headers);
    expect(init?.body).toBe('{"a":1}');
  });

  it('goes through the secure transport, with the cookie, when the page has a desktop key', async () => {
    securePage();

    await mobileApiRequest('/api/v1/chats', { method: 'POST', body: '{"a":1}' });

    expect(kit.sealedFetch).toHaveBeenCalledWith(
      SESSION,
      CHATS_URL,
      { method: 'POST', body: '{"a":1}', credentials: 'include' },
      { pairToken: undefined },
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('does not send anything when the handshake fails', async () => {
    kit.ensureE2EESession.mockRejectedValue(new E2EEHandshakeError('failed', 'unreachable'));

    await expect(mobileApiRequest('/api/v1/chats')).rejects.toBeInstanceOf(E2EEHandshakeError);

    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('mobileApiRequest answers', () => {
  it('fails with the status when the server refuses', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'nope' }, 503));

    await expect(mobileApiRequest('/api/v1/chats')).rejects.toThrow('Mobile API failed: 503');
  });

  it.each([
    ['unwraps the data of an envelope', { success: true, data: { a: 1 } }, { a: 1 }],
    ['returns null data as it is', { success: true, data: null }, null],
    ['returns an object without data whole', { success: true }, { success: true }],
    ['returns a list whole', [1, 2], [1, 2]],
    ['returns null as it is', null, null],
    ['returns plain text as it is', 'ok', 'ok'],
    [
      'has no use for anything that only looks sealed: opening happens in the transport',
      { v: 2, c: 'cipher' },
      { v: 2, c: 'cipher' },
    ],
  ])('%s', async (_name, payload, expected) => {
    fetchMock.mockResolvedValue(jsonResponse(payload));

    await expect(mobileApiRequest('/api/v1/chats')).resolves.toEqual(expected);
  });
});

describe('mobileRemotePost', () => {
  it('sends JSON bodies with an explicit application/json content type', async () => {
    const body = { agent_id: 'builtin-general', project_id: null, initial_message: '帮我调研三家竞品的定价策略' };

    await mobileRemotePost('/api/v1/remote-access/mobile/spawn', body);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BACKEND}/api/v1/remote-access/mobile/spawn`);
    expect(init?.method).toBe('POST');
    // FastAPI only parses a JSON body when the content type declares it; a
    // missing header makes every remote POST fail with 422 "field required".
    expect(init?.headers).toMatchObject({ 'Content-Type': 'application/json' });
    expect(JSON.parse(init?.body as string)).toEqual(body);
  });

  it('answers with the data of the envelope', async () => {
    await expect(mobileRemotePost('/api/v1/remote-access/mobile/spawn', {})).resolves.toEqual({ ok: true });
  });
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
