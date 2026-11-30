import { readFragmentParam } from '@/lib/urlFragment';

import { E2EEHandshakeError } from './errors';
import { performHandshake } from './handshake';
import type { E2EESession } from './session';

const SERVER_KEY_STORAGE_KEY = 'mobile_e2ee_server_key';
const SERVER_KEY_FRAGMENT = 'e2ee';

/**
 * The desktop key for this page when the browser refused to keep it in session storage (privacy settings, in-app
 * browsers): the secure connection has to survive until the page is closed. It outranks storage.
 */
let heldServerKey: string | undefined;

type Established = { session: E2EESession; serverKey: string };

let current: Established | null = null;
let establishing: { serverKey: string; promise: Promise<E2EESession> } | null = null;

function rememberServerKey(serverKey: string): void {
  try {
    sessionStorage.setItem(SERVER_KEY_STORAGE_KEY, serverKey);
    heldServerKey = undefined;
  } catch {
    heldServerKey = serverKey;
  }
}

function storedServerKey(): string | undefined {
  try {
    return sessionStorage.getItem(SERVER_KEY_STORAGE_KEY) ?? undefined;
  } catch {
    return undefined;
  }
}

/**
 * The desktop's static key, base64: from the `#e2ee=` fragment of the QR link (a fragment never reaches a server or
 * a relay) and, once seen there, from session storage, which outlives the fragment when the app navigates.
 * `undefined` means the page was not opened from a link that carries a key, so there is nobody to encrypt to.
 */
export function readServerPublicKey(): string | undefined {
  if (typeof window === 'undefined') {
    return undefined;
  }
  const fromLink = readFragmentParam(SERVER_KEY_FRAGMENT);
  if (fromLink) {
    rememberServerKey(fromLink);
    return fromLink;
  }
  return heldServerKey ?? storedServerKey();
}

/** The session this page holds right now, without opening one. */
export function getE2EESession(): E2EESession | null {
  return current?.session ?? null;
}

function establish(baseUrl: string, serverKey: string): Promise<E2EESession> {
  if (establishing?.serverKey === serverKey) {
    return establishing.promise;
  }
  const promise = performHandshake(baseUrl, serverKey)
    .then((session) => {
      current = { session, serverKey };
      return session;
    })
    .finally(() => {
      if (establishing?.promise === promise) {
        establishing = null;
      }
    });
  establishing = { serverKey, promise };
  return promise;
}

/**
 * The page's session: the one it holds, or a fresh handshake (shared by every caller that asks meanwhile).
 * `null` only when the page has no desktop key. A page that has one never falls back to plain requests: a failed
 * handshake rejects, so the pair token and the content never travel unprotected by accident.
 */
export async function ensureE2EESession(baseUrl: string): Promise<E2EESession | null> {
  const serverKey = readServerPublicKey();
  if (!serverKey) {
    return null;
  }
  if (current?.serverKey === serverKey) {
    return current.session;
  }
  return establish(baseUrl, serverKey);
}

/**
 * Replaces a session the desktop no longer knows (it restarted or expired the session). Requests that find the same
 * session gone at once renew it once between them: whoever arrives after the first renewal reuses its result.
 */
export function renewE2EESession(stale: E2EESession, baseUrl: string): Promise<E2EESession> {
  if (current && current.session !== stale) {
    return Promise.resolve(current.session);
  }
  const serverKey = readServerPublicKey();
  if (!serverKey) {
    return Promise.reject(new E2EEHandshakeError('failed', 'The link carries no desktop key'));
  }
  if (current?.session === stale) {
    current = null;
  }
  return establish(baseUrl, serverKey);
}
