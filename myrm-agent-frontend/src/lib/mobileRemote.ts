/**
 * [INPUT]
 * - @/lib/utils/apiConfig::getBackendUrl (POS: the one exit for the backend base address)
 * - @/lib/e2ee/sealedFetch::sealedFetch (POS: `fetch` that seals the request and opens the response inside a secure session)
 * - @/lib/e2ee/sessionManager::ensureE2EESession, getE2EESession, readServerPublicKey, renewE2EESession (POS: the page's secure-session lifecycle: remembers the desktop key, opens the session once, handshakes again after a desktop restart)
 * - @/lib/e2ee/session::E2EESession (POS: one in-memory secure session with the desktop)
 * - @/lib/e2ee/protocol::E2EE_SESSION_UNKNOWN_CODE (POS: wire constants of the remote-access E2EE protocol)
 * - @/lib/e2ee/errors::E2EEHandshakeError (POS: error types of the E2EE layer)
 * - @/lib/e2ee/base64::decodeUrlBase64 (POS: unpadded URL-safe base64)
 * - @/lib/urlFragment::readFragmentParam, removeFragmentParam (POS: reads and removes one parameter of the link fragment, which no server, tunnel or relay sees)
 * - @/lib/utils/urlUtils::isLoopbackHost (POS: URL and host checks)
 *
 * [OUTPUT]
 * - getMobilePairToken / storeMobilePairToken / refreshMobilePairToken / scheduleMobilePairRefresh: the page's pair token (link fragment, then tab storage, memory when the browser refuses storage) and its renewal before it expires
 * - ensureMobileE2EE: the page's secure session, opened on first use; `null` when the link carried no desktop key
 * - remoteFetch / remoteFetchNow: `fetch` for a page that may be a paired phone; sealed, with the pair token inside the seal, when the page has a desktop key; plain and without any token when it has none (`remoteFetchNow` serves a closing page and only uses a session that is already open)
 * - MobileWriteNotReplayedError: the explicit error a write gets after the desktop forgot its session; it re-handshakes, never replays the write
 * - mobileApiRequest / mobileRemotePost: JSON requests to the desktop through `remoteFetch`; a refused request throws `MobileApiError`, which carries the status
 * - mintVoiceTicket: trades the pair token, inside the seal, for a one-minute ticket that opens the voice socket
 * - buildMobileHubUrl: the absolute link a phone opens, or `null` when no address a phone could reach exists
 * - isMobileRemotePath / isMobileRemoteSurface: whether a path, or this page, is the paired-phone remote surface (`/mobile`)
 *
 * [POS]
 * Transport and token keeper of the paired-phone remote surface. A page opened from a pairing link keeps the pair token
 * that the link's fragment carried and sends its requests through `remoteFetch`: sealed end to end, the pair token
 * inside the seal, when the link also carried the desktop key; otherwise plain and without any token, which a desktop
 * reached through a tunnel refuses. A WebSocket address cannot carry the seal, so a voice socket gets a one-minute
 * ticket that was traded for inside it.
 */

import { getBackendUrl } from '@/lib/utils/apiConfig';
import { decodeUrlBase64 } from '@/lib/e2ee/base64';
import { E2EEHandshakeError } from '@/lib/e2ee/errors';
import { E2EE_SESSION_UNKNOWN_CODE } from '@/lib/e2ee/protocol';
import { sealedFetch } from '@/lib/e2ee/sealedFetch';
import type { E2EESession } from '@/lib/e2ee/session';
import { ensureE2EESession, getE2EESession, readServerPublicKey, renewE2EESession } from '@/lib/e2ee/sessionManager';
import { readFragmentParam, removeFragmentParam } from '@/lib/urlFragment';
import { registerMobileRemoteFetchNow } from './mobileRemoteBridge';
import { MobileApiError } from './mobileRemoteError';

export { buildMobileHubUrl, isMobileRemotePath, isMobileRemoteSurface } from './mobileRemotePath';
export { MobileApiError } from './mobileRemoteError';

const MOBILE_PAIR_STORAGE_KEY = 'mobile_pair_token';
const PAIR_FRAGMENT = 'pair';
const PAIR_REFRESH_LEAD_MS = 5 * 60 * 1000;
const MIN_REFRESH_DELAY_MS = 30_000;
/** A voice ticket trade that a stalled network leaves hanging would hold the microphone open with no socket to feed. */
const VOICE_TICKET_TIMEOUT_MS = 8_000;
/** Methods that are idempotent reads; a write (anything else) is never auto-replayed after a lost session. */
const SAFE_READ_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

/** A write hit the desktop's plaintext 409 e2ee_session_unknown: the session was renewed, the write itself was not replayed. */
export class MobileWriteNotReplayedError extends Error {
  readonly code = E2EE_SESSION_UNKNOWN_CODE;
  readonly status = 409;

  constructor(
    message = 'e2ee_session_unknown on a write: session renewed, request not replayed; verify server state before sending again',
  ) {
    super(message);
    this.name = 'MobileWriteNotReplayedError';
  }
}

type PairingTokenResponse = {
  token: string;
  mobilePath?: string;
  mobileUrl?: string;
};

type PairTokenPayload = {
  chat_id?: string | null;
  purpose?: string;
  exp?: number;
};

function decodePairPayload(token: string): PairTokenPayload | null {
  const [bodyB64] = token.split('.');
  try {
    return JSON.parse(new TextDecoder().decode(decodeUrlBase64(bodyB64))) as PairTokenPayload;
  } catch {
    return null;
  }
}

/**
 * The token for this page when the browser refused to keep it in session storage (privacy settings, in-app
 * browsers): the remote has to work with it until the page is closed. It outranks storage, which may still hold
 * an older token.
 */
let heldPairToken: string | undefined;

function readStoredPairToken(): string | undefined {
  try {
    return sessionStorage.getItem(MOBILE_PAIR_STORAGE_KEY) ?? undefined;
  } catch {
    return undefined;
  }
}

export function getMobilePairToken(): string | undefined {
  if (typeof window === 'undefined') {
    return undefined;
  }
  const fromLink = readFragmentParam(PAIR_FRAGMENT);
  if (fromLink) {
    storeMobilePairToken(fromLink);
    // The token belongs in this tab's storage, not in an address that can be copied or shared.
    removeFragmentParam(PAIR_FRAGMENT);
    return fromLink;
  }
  return heldPairToken ?? readStoredPairToken();
}

export function storeMobilePairToken(token: string): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    sessionStorage.setItem(MOBILE_PAIR_STORAGE_KEY, token);
    heldPairToken = undefined;
  } catch {
    heldPairToken = token;
  }
}

/** The page's secure session, opened on first use; `null` when the page was not opened from a link that carries a desktop key. */
export function ensureMobileE2EE(): Promise<E2EESession | null> {
  return ensureE2EESession(getBackendUrl());
}

/** The desktop answers a session it no longer knows with a plain 409 that names this code. */
async function isSessionUnknown(response: Response): Promise<boolean> {
  if (response.status !== 409) {
    return false;
  }
  try {
    return ((await response.clone().json()) as { code?: unknown }).code === E2EE_SESSION_UNKNOWN_CODE;
  } catch {
    return false;
  }
}

/**
 * `fetch` for a page that may be a paired phone. With a desktop key in the link the request is sealed end to end,
 * the pair token inside the seal; without one it is a plain request that carries no pair token: the pair token never
 * travels in the clear. A page that has a key never falls back to the plain form.
 *
 * The exact plaintext `409 e2ee_session_unknown` means the desktop forgot the session (it restarted or expired it).
 * A safe read (GET/HEAD/OPTIONS) renews the session and is replayed once; a write renews the session and throws
 * `MobileWriteNotReplayedError` without replaying, because an intermediary can forge that plaintext refusal after the
 * desktop already executed the write. Any other 409 is returned as the handler's own conflict.
 */
export async function remoteFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const session = await ensureMobileE2EE();
  if (!session) {
    return fetch(url, init);
  }
  const pairToken = getMobilePairToken();
  const answer = await sealedFetch(session, url, init, { pairToken });
  if (!(await isSessionUnknown(answer))) {
    return answer;
  }
  const renewed = await renewE2EESession(session, getBackendUrl());
  if (!SAFE_READ_METHODS.has((init.method ?? 'GET').toUpperCase())) {
    throw new MobileWriteNotReplayedError();
  }
  return sealedFetch(renewed, url, init, { pairToken });
}

/**
 * `remoteFetch` for a page that is closing: it goes out in the same task, so it can only use a session that is
 * already open, and a page that has a desktop key but no session yet sends nothing rather than something unsealed.
 */
export function remoteFetchNow(url: string, init: RequestInit = {}): Promise<Response> {
  const session = getE2EESession();
  if (session) {
    return sealedFetch(session, url, init, { pairToken: getMobilePairToken() });
  }
  if (readServerPublicKey()) {
    return Promise.reject(new E2EEHandshakeError('failed', 'No secure session is open yet'));
  }
  return fetch(url, init);
}

registerMobileRemoteFetchNow(remoteFetchNow);

async function mobileFetch(path: string, init: RequestInit = {}): Promise<Response> {
  return remoteFetch(`${getBackendUrl()}${path}`, { ...init, credentials: 'include' });
}

export async function mobileApiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await mobileFetch(path, init);
  if (!response.ok) {
    throw new MobileApiError(response.status);
  }
  const payload = (await response.json()) as unknown;
  if (payload && typeof payload === 'object' && 'data' in payload) {
    return (payload as { data: T }).data;
  }
  return payload as T;
}

export async function mobileRemotePost<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return mobileApiRequest<T>(path, {
    method: 'POST',
    // FastAPI only parses a JSON body when the content type says so; without
    // this header every remote POST is rejected with 422 "field required".
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export async function refreshMobilePairToken(): Promise<string | undefined> {
  const current = getMobilePairToken();
  if (!current) {
    return undefined;
  }
  const payload = await mobileApiRequest<PairingTokenResponse>('/api/v1/remote-access/pairing-token/refresh', {
    method: 'POST',
  });
  const token = payload.token;
  if (!token) {
    return undefined;
  }
  storeMobilePairToken(token);
  return token;
}

/**
 * A WebSocket address cannot carry the sealed pair header, and an address is what a tunnel reads. A paired phone
 * therefore trades its token, inside the seal, for a ticket that lives a minute and opens the voice socket only.
 * `null` when this page holds no pair token (a desktop browser needs none) or the trade fails or stalls; the socket
 * is then opened without a ticket, which a desktop that trusts this page's network accepts and a tunnel refuses.
 */
export async function mintVoiceTicket(): Promise<string | null> {
  if (!getMobilePairToken()) {
    return null;
  }
  try {
    const { ticket } = await mobileApiRequest<{ ticket?: string }>('/api/v1/remote-access/pairing-token/ws-ticket', {
      method: 'POST',
      signal: AbortSignal.timeout(VOICE_TICKET_TIMEOUT_MS),
    });
    return ticket ?? null;
  } catch {
    return null;
  }
}

/**
 * Keeps the pair token fresh until the returned function is called: renews it shortly before it expires and,
 * when a renewal fails, tries again after the minimum delay. Stopping cancels the pending timer and keeps a
 * renewal that is already in flight from scheduling the next one.
 */
export function scheduleMobilePairRefresh(): () => void {
  if (typeof window === 'undefined') {
    return () => undefined;
  }

  let timer: number | undefined;
  let stopped = false;

  const schedule = () => {
    if (stopped) {
      return;
    }
    const token = getMobilePairToken();
    if (!token) {
      return;
    }
    const payload = decodePairPayload(token);
    if (!payload?.exp) {
      return;
    }
    const refreshAt = payload.exp * 1000 - PAIR_REFRESH_LEAD_MS;
    const delay = Math.max(refreshAt - Date.now(), MIN_REFRESH_DELAY_MS);
    timer = window.setTimeout(() => {
      refreshMobilePairToken()
        .catch((error: unknown) => console.warn('Failed to refresh mobile pair token:', error))
        .finally(schedule);
    }, delay);
  };

  schedule();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
  };
}
