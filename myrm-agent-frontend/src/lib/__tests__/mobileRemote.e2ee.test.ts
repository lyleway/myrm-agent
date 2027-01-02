/**
 * The remote channel of a paired phone with nothing replaced: the real handshake, the real frames, and a desktop that
 * does its half of the cryptography (`FakeDaemon`). What the unit tests of `mobileRemote` assume about the secure
 * transport is checked here against the transport itself.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeDaemon } from '@/lib/e2ee/__tests__/fakeDaemon';

vi.mock('@/lib/utils/apiConfig', () => ({ getBackendUrl: () => 'http://desktop.test' }));

const goTo = (url: string) => window.history.replaceState(null, '', url);

/** A fresh module each time: the session of a page lives as long as its modules. */
async function loadPage() {
  vi.resetModules();
  return import('../mobileRemote');
}

let daemon: FakeDaemon;

beforeEach(() => {
  sessionStorage.clear();
  daemon = new FakeDaemon();
  daemon.respond = () => ({ json: { data: { ok: true } } });
  vi.stubGlobal('fetch', daemon.fetch);
  goTo(`/mobile#e2ee=${daemon.publicKeyB64}`);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('a phone scanned a link with the desktop key', () => {
  it('shakes hands, then sends its very first request sealed, pair token included', async () => {
    const { mobileRemotePost, storeMobilePairToken } = await loadPage();
    storeMobilePairToken('pair-1');

    const data = await mobileRemotePost<{ ok: boolean }>('/api/v1/remote-access/mobile/spawn', { agent_id: 'a1' });

    expect(data).toEqual({ ok: true });
    expect(daemon.handshakes).toBe(1);
    expect(daemon.seen).toEqual([
      { method: 'POST', path: '/api/v1/remote-access/mobile/spawn', body: '{"agent_id":"a1"}', pairToken: 'pair-1' },
    ]);
  });

  it('uses one session for everything it sends afterwards', async () => {
    const { mobileApiRequest, storeMobilePairToken } = await loadPage();
    storeMobilePairToken('pair-1');

    await mobileApiRequest('/api/v1/chats');
    await mobileApiRequest('/api/v1/chats');
    await Promise.all([mobileApiRequest('/api/v1/chats'), mobileApiRequest('/api/v1/chats')]);

    expect(daemon.handshakes).toBe(1);
    expect(daemon.seen).toHaveLength(4);
  });

  it('never lets the pair token cross the wire in the clear', async () => {
    const { mobileApiRequest, storeMobilePairToken } = await loadPage();
    storeMobilePairToken('pair-token-xyz');

    await mobileApiRequest('/api/v1/chats', { method: 'POST', body: '{"secret":"s3cret"}' });

    const captured = daemon.wire.join('\n');
    expect(captured).not.toContain('pair-token-xyz');
    expect(captured).not.toContain('s3cret');
    expect(captured.toLowerCase()).not.toContain('x-pair-token');
  });

  it('picks up again, once, for a safe read when the desktop restarted and forgot its sessions', async () => {
    const { mobileApiRequest } = await loadPage();
    await mobileApiRequest('/api/v1/chats');
    daemon.forgetSessions();

    await expect(mobileApiRequest('/api/v1/chats')).resolves.toEqual({ ok: true });

    expect(daemon.handshakes).toBe(2);
    expect(daemon.seen).toHaveLength(2);
  });

  it('renews the session but never replays a write when the desktop restarted and forgot its sessions', async () => {
    const { mobileApiRequest, MobileWriteNotReplayedError } = await loadPage();
    await mobileApiRequest('/api/v1/chats');
    daemon.forgetSessions();

    await expect(mobileApiRequest('/api/v1/chats', { method: 'POST', body: '{"a":1}' })).rejects.toBeInstanceOf(
      MobileWriteNotReplayedError,
    );

    expect(daemon.handshakes).toBe(2);
    expect(daemon.seen).toHaveLength(1);
  });

  it('sends nothing but the handshake when it cannot be completed, so the pair token never goes out unprotected', async () => {
    const { mobileApiRequest, storeMobilePairToken } = await loadPage();
    storeMobilePairToken('pair-1');
    daemon.refuseHandshakeWith = 503;

    await expect(mobileApiRequest('/api/v1/chats')).rejects.toMatchObject({ name: 'E2EEHandshakeError' });

    expect(daemon.fetch).toHaveBeenCalledTimes(1);
    expect(daemon.wire.join('\n').toLowerCase()).not.toContain('pair');
  });

  it('refuses to talk to a desktop that does not hold the key of the link', async () => {
    const { mobileApiRequest } = await loadPage();
    goTo(`/mobile#e2ee=${new FakeDaemon().publicKeyB64}`);

    await expect(mobileApiRequest('/api/v1/chats')).rejects.toMatchObject({
      name: 'E2EEHandshakeError',
      reason: 'failed',
    });

    expect(daemon.seen).toHaveLength(0);
  });

  it('is told to reload by a desktop that moved to a newer protocol', async () => {
    const { mobileApiRequest } = await loadPage();
    daemon.refuseHandshakeWith = 426;

    await expect(mobileApiRequest('/api/v1/chats')).rejects.toMatchObject({ reason: 'upgrade_required' });
  });
});

describe('a phone on a link without the desktop key', () => {
  it('sends plain requests that carry no pair token: it never leaves the page in the clear', async () => {
    goTo('/mobile');
    const plain = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ data: { plain: true } }));
    vi.stubGlobal('fetch', plain);
    const { mobileApiRequest, storeMobilePairToken } = await loadPage();
    storeMobilePairToken('pair-1');

    await expect(mobileApiRequest('/api/v1/chats')).resolves.toEqual({ plain: true });

    expect(plain).toHaveBeenCalledWith('http://desktop.test/api/v1/chats', { credentials: 'include' });
    expect(daemon.handshakes).toBe(0);
  });
});
