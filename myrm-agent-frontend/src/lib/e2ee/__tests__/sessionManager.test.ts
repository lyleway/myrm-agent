import { randomBytes as nobleRandomBytes, x25519PublicKey, x25519SharedSecret } from '@/lib/e2ee/curve';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { encodeUrlBase64 } from '../base64';
import { FakeDaemon } from './fakeDaemon';

const BASE = 'http://desktop.test';
const STORAGE_KEY = 'mobile_e2ee_server_key';

const goTo = (url: string) => window.history.replaceState(null, '', url);

/** A fresh module each time: the session and the held key live as long as the module does (so errors are matched by name). */
async function loadManager() {
  vi.resetModules();
  return import('../sessionManager');
}

let daemon: FakeDaemon;

beforeEach(() => {
  sessionStorage.clear();
  goTo('/mobile');
  daemon = new FakeDaemon();
  vi.stubGlobal('fetch', daemon.fetch);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the desktop key of the page', () => {
  it('is absent when the page was not opened from a link that carries one', async () => {
    const { readServerPublicKey } = await loadManager();

    expect(readServerPublicKey()).toBeUndefined();
  });

  it('comes from the fragment of the link, and stays after the fragment is gone', async () => {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const { readServerPublicKey } = await loadManager();

    expect(readServerPublicKey()).toBe(daemon.publicKeyB64);
    goTo('/mobile/status/c1');
    expect(readServerPublicKey()).toBe(daemon.publicKeyB64);
    expect(sessionStorage.getItem(STORAGE_KEY)).toBe(daemon.publicKeyB64);
  });

  it('is replaced by the key of a newly scanned link', async () => {
    sessionStorage.setItem(STORAGE_KEY, 'old-key');
    goTo('/mobile#e2ee=new-key');
    const { readServerPublicKey } = await loadManager();

    expect(readServerPublicKey()).toBe('new-key');
    expect(sessionStorage.getItem(STORAGE_KEY)).toBe('new-key');
  });

  it('is read percent-decoded, the way the link writes it', async () => {
    goTo('/mobile#e2ee=a%2Bb%2Fc%3D');
    const { readServerPublicKey } = await loadManager();

    expect(readServerPublicKey()).toBe('a+b/c=');
  });

  it('is kept in memory for the page when the browser refuses session storage', async () => {
    vi.stubGlobal('sessionStorage', {
      getItem: () => {
        throw new DOMException('denied', 'SecurityError');
      },
      setItem: () => {
        throw new DOMException('quota', 'QuotaExceededError');
      },
    });
    goTo('/mobile#e2ee=held-key');
    const { readServerPublicKey } = await loadManager();

    expect(readServerPublicKey()).toBe('held-key');
    goTo('/mobile/status/c1');
    expect(readServerPublicKey()).toBe('held-key');
  });

  it('is absent when storage cannot be read and the link has none', async () => {
    vi.stubGlobal('sessionStorage', {
      getItem: () => {
        throw new DOMException('denied', 'SecurityError');
      },
    });
    const { readServerPublicKey } = await loadManager();

    expect(readServerPublicKey()).toBeUndefined();
  });
});

describe('ensureE2EESession', () => {
  it('opens no session, and talks to nobody, when the page has no desktop key', async () => {
    const { ensureE2EESession, getE2EESession } = await loadManager();

    await expect(ensureE2EESession(BASE)).resolves.toBeNull();

    expect(daemon.fetch).not.toHaveBeenCalled();
    expect(getE2EESession()).toBeNull();
  });

  it('opens a session with the desktop of the link and keeps it', async () => {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const { ensureE2EESession, getE2EESession } = await loadManager();

    const session = await ensureE2EESession(BASE);

    expect(session?.sessionId).toBe('session-1');
    expect(getE2EESession()).toBe(session);
    await expect(ensureE2EESession(BASE)).resolves.toBe(session);
    expect(daemon.handshakes).toBe(1);
  });

  it('shakes hands once for every caller that asks while the handshake is on its way', async () => {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const { ensureE2EESession } = await loadManager();

    const sessions = await Promise.all([ensureE2EESession(BASE), ensureE2EESession(BASE), ensureE2EESession(BASE)]);

    expect(daemon.handshakes).toBe(1);
    expect(new Set(sessions).size).toBe(1);
  });

  it('rejects when the handshake fails, and tries again on the next request instead of remembering the failure', async () => {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const { ensureE2EESession } = await loadManager();
    daemon.refuseHandshakeWith = 503;

    await expect(ensureE2EESession(BASE)).rejects.toMatchObject({ name: 'E2EEHandshakeError', reason: 'failed' });
    daemon.refuseHandshakeWith = null;

    await expect(ensureE2EESession(BASE)).resolves.toMatchObject({ sessionId: 'session-1' });
    expect(daemon.handshakes).toBe(2);
  });

  it('opens a new session when the page is given another desktop key', async () => {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const { ensureE2EESession } = await loadManager();
    const first = await ensureE2EESession(BASE);
    const other = new FakeDaemon();
    vi.stubGlobal('fetch', other.fetch);
    goTo(`/mobile#e2ee=${other.publicKeyB64}`);

    const second = await ensureE2EESession(BASE);

    expect(second).not.toBe(first);
    expect(second?.serverPublicKey).toEqual(x25519PublicKey(other.staticSecret));
  });
});

describe('renewE2EESession', () => {
  async function secured() {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const manager = await loadManager();
    const session = await manager.ensureE2EESession(BASE);
    if (!session) {
      throw new Error('expected a session');
    }
    return { ...manager, session };
  }

  it('replaces the session the desktop forgot with a fresh one', async () => {
    const { renewE2EESession, getE2EESession, session } = await secured();

    const renewed = await renewE2EESession(session, BASE);

    expect(renewed).not.toBe(session);
    expect(getE2EESession()).toBe(renewed);
    expect(daemon.handshakes).toBe(2);
  });

  it('renews once for all the requests that find the same session gone', async () => {
    const { renewE2EESession, session } = await secured();

    const renewed = await Promise.all([renewE2EESession(session, BASE), renewE2EESession(session, BASE)]);

    expect(renewed[0]).toBe(renewed[1]);
    expect(daemon.handshakes).toBe(2);
  });

  it('hands a request that arrives after the renewal the new session, without another handshake', async () => {
    const { renewE2EESession, session } = await secured();
    const renewed = await renewE2EESession(session, BASE);

    await expect(renewE2EESession(session, BASE)).resolves.toBe(renewed);

    expect(daemon.handshakes).toBe(2);
  });

  it('rejects when the link no longer carries a key to handshake with', async () => {
    const { renewE2EESession, session } = await secured();
    sessionStorage.clear();
    goTo('/mobile');
    vi.stubGlobal('sessionStorage', { getItem: () => null, setItem: () => undefined });

    await expect(renewE2EESession(session, BASE)).rejects.toMatchObject({
      name: 'E2EEHandshakeError',
      reason: 'failed',
    });
  });
});

describe('the key of a daemon in the clear', () => {
  it('is never sent: the handshake carries only what the desktop needs to answer', async () => {
    goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
    const { ensureE2EESession } = await loadManager();

    await ensureE2EESession(BASE);

    const sent = daemon.wire.join('\n');
    expect(sent).not.toContain(daemon.publicKeyB64);
    expect(sent).not.toContain(encodeUrlBase64(daemon.staticSecret));
  });
});
