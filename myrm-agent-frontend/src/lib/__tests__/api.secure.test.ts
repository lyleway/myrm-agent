/**
 * The request entry points of the app on a page that opened a secure session: callers keep reading plain JSON and plain
 * event streams, and what crosses the wire is sealed. Everything below `fetch` is real.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeDaemon } from '@/lib/e2ee/__tests__/fakeDaemon';

vi.mock('@/lib/utils/apiConfig', () => ({ getBackendUrl: () => 'http://127.0.0.1:8080' }));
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
vi.mock('@/store/useConfigStore', () => ({ default: { getState: () => ({ personalSettings: undefined }) } }));

const EVENTS = ['event: message\ndata: {"type":"message","text":"你好"}\n\n', 'event: heartbeat\ndata: null\n\n'];

let daemon: FakeDaemon;
let fetchWithTimeout: typeof import('../api').fetchWithTimeout;
let fetchOnPageExit: typeof import('../api').fetchOnPageExit;
let ensureMobileE2EE: typeof import('../mobileRemote').ensureMobileE2EE;

beforeEach(async () => {
  sessionStorage.clear();
  daemon = new FakeDaemon();
  vi.stubGlobal('fetch', daemon.fetch);
  window.history.replaceState(null, '', `/mobile#e2ee=${daemon.publicKeyB64}`);
  // The session of a page lives as long as its modules: every test is a fresh page.
  vi.resetModules();
  ({ fetchWithTimeout, fetchOnPageExit } = await import('../api'));
  ({ ensureMobileE2EE } = await import('../mobileRemote'));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('fetchWithTimeout on a secure page', () => {
  it('opens the session on first use and seals the body', async () => {
    daemon.respond = () => ({ json: { data: { id: 'c1' } } });

    const answer = await fetchWithTimeout('/chats', { method: 'POST', body: '{"title":"private"}' });

    expect(await answer.json()).toEqual({ data: { id: 'c1' } });
    expect(daemon.seen).toEqual([{ method: 'POST', path: '/api/v1/chats', body: '{"title":"private"}' }]);
    expect(daemon.wire.join('\n')).not.toContain('private');
  });

  it('hands the attach stream to its reader as the plain stream the application wrote', async () => {
    daemon.respond = () => ({ events: EVENTS, chunkSize: 11 });

    const answer = await fetchWithTimeout('/agents/chat/c1/attach', { headers: { Accept: 'text/event-stream' } }, 0);

    expect(await answer.text()).toBe(EVENTS.join(''));
    expect(daemon.seen[0]).toMatchObject({ method: 'GET', path: '/api/v1/agents/chat/c1/attach' });
  });

  it('lets an error that came unsealed through, as the error it is', async () => {
    daemon.respond = () => ({
      status: 503,
      plain: '{"detail":"Service unavailable"}',
      contentType: 'application/json',
    });

    const answer = await fetchWithTimeout('/chats');

    expect(answer.status).toBe(503);
    expect(await answer.json()).toEqual({ detail: 'Service unavailable' });
  });
});

describe('fetchOnPageExit on a secure page', () => {
  it('sends over the open session in the same task', async () => {
    await ensureMobileE2EE();
    daemon.fetch.mockClear();

    fetchOnPageExit('/webui/vnc/resume', { method: 'POST', body: '{"id":"x"}' });

    expect(daemon.fetch).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(daemon.seen).toHaveLength(1));
    expect(daemon.seen[0]).toMatchObject({ method: 'POST', path: '/webui/vnc/resume', body: '{"id":"x"}' });
  });

  it('sends nothing at all when the page has no session yet, rather than something unsealed', async () => {
    fetchOnPageExit('/webui/vnc/resume', { method: 'POST', body: '{"id":"x"}' });
    await Promise.resolve();

    expect(daemon.fetch).not.toHaveBeenCalled();
  });
});
