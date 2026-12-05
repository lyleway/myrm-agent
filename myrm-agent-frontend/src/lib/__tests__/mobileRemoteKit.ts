import { vi } from 'vitest';

import { E2EESession } from '@/lib/e2ee/session';

export const BACKEND = 'http://backend.test';

/** A fixed, whole-second "now" so token expiry arithmetic is exact. */
export const NOW = Date.UTC(2026, 0, 1);

/** Opaque to the code under test, which only hands it to the (mocked) secure transport. */
export const SESSION = new E2EESession('session-1', new Uint8Array(32), {
  initiatorToResponder: new Uint8Array(32),
  responderToInitiator: new Uint8Array(32),
});

const hoisted = vi.hoisted(() => ({
  ensureE2EESession: vi.fn<(baseUrl: string) => Promise<E2EESession | null>>(),
  getE2EESession: vi.fn<() => E2EESession | null>(),
  readServerPublicKey: vi.fn<() => string | undefined>(),
  renewE2EESession: vi.fn<(stale: E2EESession, baseUrl: string) => Promise<E2EESession>>(),
  sealedFetch: vi.fn<typeof import('@/lib/e2ee/sealedFetch').sealedFetch>(),
}));

export { hoisted as kit };

/** The desktop key a secure page was opened with; opaque to the code under test. */
export const SERVER_KEY = 'c2VydmVyLWtleQ';

/** A page that was not opened from a link with a desktop key: no session, no key. Call after `vi.resetAllMocks()`. */
export function plainPage(): void {
  hoisted.ensureE2EESession.mockResolvedValue(null);
  hoisted.getE2EESession.mockReturnValue(null);
  hoisted.readServerPublicKey.mockReturnValue(undefined);
}

/** A page opened from a link that carries the desktop key, with a session open. Call after `vi.resetAllMocks()`. */
export function securePage(): void {
  hoisted.ensureE2EESession.mockResolvedValue(SESSION);
  hoisted.getE2EESession.mockReturnValue(SESSION);
  hoisted.readServerPublicKey.mockReturnValue(SERVER_KEY);
  hoisted.sealedFetch.mockResolvedValue(jsonResponse({ data: { ok: true } }));
}

/** The session manager with every entry point replaced, so that the code under test never opens a real session. */
export const sessionManagerMock = () => ({
  ensureE2EESession: hoisted.ensureE2EESession,
  getE2EESession: hoisted.getE2EESession,
  readServerPublicKey: hoisted.readServerPublicKey,
  renewE2EESession: hoisted.renewE2EESession,
});

export const sealedFetchMock = () => ({ sealedFetch: hoisted.sealedFetch });

export const apiConfigMock = () => ({ getBackendUrl: () => BACKEND });

/** A pair token as the server issues it: URL-safe base64 of the JSON payload, a dot, then the signature. */
export function pairToken(payload: Record<string, unknown>, signature = 'sig'): string {
  const body = btoa(JSON.stringify(payload)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `${body}.${signature}`;
}

/** A pair token that expires `seconds` after the current (possibly faked) time. */
export const tokenExpiringIn = (seconds: number): string => pairToken({ exp: Date.now() / 1000 + seconds });

/** The part of a fetch answer the client reads. */
export function jsonResponse(body: unknown, status = 200): Response {
  const answer: Pick<Response, 'ok' | 'status' | 'json'> = {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  };
  return answer as Response;
}
