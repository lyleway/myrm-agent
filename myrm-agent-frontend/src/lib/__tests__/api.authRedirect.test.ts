/**
 * What an authentication failure does to a page depends on where the page was opened. A visitor who reached this
 * server over the network (a phone on the LAN) gets a 401 on a password-protected host and has no other way to the
 * login page than this redirect, but a 403 is a refusal that signing in again cannot lift; a paired phone on the
 * remote surface holds a pair token instead of the password and stays where it is; a loopback tab is never challenged
 * and the desktop shell must not be sent away. The deployment-mode logic is the real one here, only the transport is
 * stubbed.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest, fetchWithTimeout } from '../api';

vi.mock('@/lib/utils/toast', () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() }),
}));
vi.mock('@/lib/backend-health', () => ({
  ensureLocalBackendReady: () => Promise.resolve(true),
  markLocalBackendUnreachable: () => undefined,
}));
vi.mock('@/lib/local-backend-dev', () => ({
  BACKEND_UNREACHABLE_CODE: 'BACKEND_UNREACHABLE',
  resolveBackendUnreachableMessage: () => Promise.resolve('Backend not reachable.'),
}));
vi.mock('@/store/useConfigStore', () => ({
  default: { getState: () => ({ personalSettings: undefined }) },
}));

const LAN_PAGE = 'http://192.168.1.50:3000/chat?agent=7';
const LOGIN_BACK_TO_LAN_PAGE = '/auth/login?redirect=%2Fchat%3Fagent%3D7';

function memoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
    clear: () => store.clear(),
  } as Storage;
}

function defineGlobal(name: string, value: unknown): void {
  Object.defineProperty(globalThis, name, { configurable: true, value });
}

describe('authentication failure redirect, by where the page was opened', () => {
  const originals = {
    window: globalThis.window,
    document: globalThis.document,
    localStorage: globalThis.localStorage,
    sessionStorage: globalThis.sessionStorage,
    fetch: globalThis.fetch,
    deployMode: process.env.NEXT_PUBLIC_DEPLOY_MODE,
  };
  let localStorageStub: Storage;
  let fetchStub: ReturnType<typeof vi.fn>;

  /** Opens `url` as the current page; `shell` adds window members such as the desktop shell's `__TAURI__`. */
  function openPage(url: string, shell: Record<string, unknown> = {}): Location {
    const { hostname, pathname, search, hash } = new URL(url);
    const location = { hostname, pathname, search, hash, href: '' } as Location;
    defineGlobal('window', { location, localStorage: localStorageStub, ...shell });
    return location;
  }

  function answerWith(status: number, body?: unknown): void {
    fetchStub.mockResolvedValueOnce(
      new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: body === undefined ? {} : { 'content-type': 'application/json' },
      }),
    );
  }

  function expectSignedOutAndSentTo(page: Location, loginPath: string): void {
    expect(page.href).toBe(loginPath);
    expect(localStorageStub.getItem('auth_token')).toBeNull();
  }

  function expectStillSignedInOn(page: Location): void {
    expect(page.href).toBe('');
    expect(localStorageStub.getItem('auth_token')).toBe('signed-in');
  }

  beforeEach(() => {
    process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
    localStorageStub = memoryStorage();
    localStorageStub.setItem('auth_token', 'signed-in');
    fetchStub = vi.fn();
    defineGlobal('localStorage', localStorageStub);
    defineGlobal('sessionStorage', memoryStorage());
    defineGlobal('document', { cookie: '' });
    defineGlobal('fetch', fetchStub);
  });

  afterEach(() => {
    defineGlobal('window', originals.window);
    defineGlobal('document', originals.document);
    defineGlobal('localStorage', originals.localStorage);
    defineGlobal('sessionStorage', originals.sessionStorage);
    defineGlobal('fetch', originals.fetch);
    if (originals.deployMode === undefined) {
      delete process.env.NEXT_PUBLIC_DEPLOY_MODE;
    } else {
      process.env.NEXT_PUBLIC_DEPLOY_MODE = originals.deployMode;
    }
  });

  describe('a browser tab opened on a LAN address', () => {
    it('signs out on a 401 response and returns to this page after login', async () => {
      const page = openPage(LAN_PAGE);
      answerWith(401);

      await fetchWithTimeout('/chats', {}, 0);

      expectSignedOutAndSentTo(page, LOGIN_BACK_TO_LAN_PAGE);
    });

    it('does the same for business code 40101 in a 200 response', async () => {
      const page = openPage(LAN_PAGE);
      answerWith(200, { success: false, code: 40101, message: 'sign in first' });

      await expect(apiRequest('/chats', { silent: true })).rejects.toMatchObject({ businessCode: '40101' });

      expectSignedOutAndSentTo(page, LOGIN_BACK_TO_LAN_PAGE);
    });

    it('keeps the visitor signed in on a 403 response: a refusal is not lifted by signing in again', async () => {
      const page = openPage(LAN_PAGE);
      answerWith(403);

      await fetchWithTimeout('/goals', {}, 0);

      expectStillSignedInOn(page);
    });

    it('keeps the visitor signed in on business code 40301', async () => {
      const page = openPage(LAN_PAGE);
      answerWith(200, { success: false, code: 40301, message: 'not allowed' });

      await expect(apiRequest('/chats', { silent: true })).rejects.toMatchObject({ businessCode: '40301' });

      expectStillSignedInOn(page);
    });

    it('does not send the login page to itself', async () => {
      const page = openPage('http://192.168.1.50:3000/auth/login');
      answerWith(401);

      await fetchWithTimeout('/chats', {}, 0);

      expect(page.href).toBe('');
    });

    it('leaves the address fragment out of the way back: a pairing link keeps its pair token there, away from every server', async () => {
      const page = openPage(`${LAN_PAGE}#e2ee=desktop-key&pair=secret-token`);
      answerWith(401);

      await fetchWithTimeout('/chats', {}, 0);

      expectSignedOutAndSentTo(page, LOGIN_BACK_TO_LAN_PAGE);
    });
  });

  describe('a paired phone on the remote surface, which holds a pair token and not the password', () => {
    it.each(['http://192.168.1.50:3000/mobile', 'https://demo.trycloudflare.com/mobile/status/c-1'])(
      'keeps its session on a 401 (%s): the page shell also asks for things outside the token',
      async (url) => {
        const page = openPage(url);
        answerWith(401);

        await fetchWithTimeout('/notifications/stream', {}, 0);

        expectStillSignedInOn(page);
      },
    );

    it('keeps its session on business code 40101 in a 200 response', async () => {
      const page = openPage('http://192.168.1.50:3000/mobile/takeover/c-1');
      answerWith(200, { success: false, code: 40101, message: 'sign in first' });

      await expect(apiRequest('/chats', { silent: true })).rejects.toMatchObject({ businessCode: '40101' });

      expectStillSignedInOn(page);
    });
  });

  describe('pages that are never challenged', () => {
    it.each(['http://127.0.0.1:3000/mobile', 'http://localhost:3000/mobile'])(
      'a loopback tab (%s) keeps its session on a 401',
      async (url) => {
        const page = openPage(url);
        answerWith(401);

        await fetchWithTimeout('/chats', {}, 0);

        expectStillSignedInOn(page);
      },
    );

    it('the desktop shell keeps its session even when its page host is not loopback', async () => {
      const page = openPage('http://desktop.myrm.local/mobile', { __TAURI__: {} });
      answerWith(401);

      await fetchWithTimeout('/chats', {}, 0);

      expectStillSignedInOn(page);
    });
  });

  describe('a sandbox build', () => {
    beforeEach(() => {
      process.env.NEXT_PUBLIC_DEPLOY_MODE = 'sandbox';
    });

    it.each([401, 403])('signs out on a %s response', async (status) => {
      const page = openPage('https://app.example.com/chat');
      answerWith(status);

      await fetchWithTimeout('/chats', {}, 0);

      expectSignedOutAndSentTo(page, '/auth/login?redirect=%2Fchat');
    });

    it('signs out on a 401 on the remote surface as well: the exemption is for browsers over the network only', async () => {
      const page = openPage('https://app.example.com/mobile');
      answerWith(401);

      await fetchWithTimeout('/chats', {}, 0);

      expectSignedOutAndSentTo(page, '/auth/login?redirect=%2Fmobile');
    });

    it('leaves a 403 from a companion feature gate alone', async () => {
      const page = openPage('https://app.example.com/chat');
      answerWith(403);

      await fetchWithTimeout('/companion/status', {}, 0);

      expectStillSignedInOn(page);
    });
  });
});
