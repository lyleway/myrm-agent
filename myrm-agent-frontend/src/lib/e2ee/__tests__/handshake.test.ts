import { randomBytes as nobleRandomBytes, x25519PublicKey, x25519SharedSecret } from '@/lib/e2ee/curve';
import { describe, expect, it, vi } from 'vitest';
import { decodeUrlBase64, encodeUrlBase64 } from '../base64';
import { E2EEHandshakeError, type E2EEHandshakeFailure } from '../errors';
import { performHandshake } from '../handshake';
import { E2EE_HANDSHAKE_PATH, E2EE_PROLOGUE } from '../protocol';
import { FakeDaemon } from './fakeDaemon';
import { NoiseResponderDouble } from './noiseResponderDouble';

const BASE = 'http://desktop.test';

const jsonAnswer = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }));

async function failureOf(attempt: Promise<unknown>): Promise<E2EEHandshakeFailure> {
  const error: unknown = await attempt.then(
    () => new Error('the handshake succeeded'),
    (rejection: unknown) => rejection,
  );
  expect(error).toBeInstanceOf(E2EEHandshakeError);
  return (error as E2EEHandshakeError).reason;
}

/**
 * The reply of the desktop `daemon` to the hello in `init`, sealed by its real key. A reply that is otherwise
 * flawless is what lets a test blame a refusal on the one thing it changed.
 */
function sealedReply(daemon: FakeDaemon, init: RequestInit | undefined, sessionId: string): string {
  const { msg } = JSON.parse(String(init?.body)) as { msg: string };
  const responder = new NoiseResponderDouble(E2EE_PROLOGUE, daemon.staticSecret);
  responder.readMessage(decodeUrlBase64(msg));
  return encodeUrlBase64(responder.writeMessage(new TextEncoder().encode(sessionId)));
}

describe('performHandshake', () => {
  it('opens a session with the desktop whose key the link carries', async () => {
    const daemon = new FakeDaemon();

    const session = await performHandshake(BASE, daemon.publicKeyB64, { send: daemon.fetch });

    expect(session.sessionId).toBe('session-1');
    expect(session.serverPublicKey).toEqual(decodeUrlBase64(daemon.publicKeyB64));
    expect(daemon.handshakes).toBe(1);
  });

  it('sends the first Noise message and nothing else: a key, a tag, the version and no identity', async () => {
    const daemon = new FakeDaemon();

    await performHandshake(BASE, daemon.publicKeyB64, { send: daemon.fetch });

    const [url, init] = daemon.fetch.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}${E2EE_HANDSHAKE_PATH}`);
    expect(init?.method).toBe('POST');
    const hello = JSON.parse(String(init?.body)) as { type: string; version: number; msg: string };
    expect(Object.keys(hello).sort()).toEqual(['msg', 'type', 'version']);
    expect(hello.type).toBe('e2ee_hello');
    expect(hello.version).toBe(2);
    expect(decodeUrlBase64(hello.msg)).toHaveLength(32 + 16);
  });

  it('gives every page its own session', async () => {
    const daemon = new FakeDaemon();

    const first = await performHandshake(BASE, daemon.publicKeyB64, { send: daemon.fetch });
    const second = await performHandshake(BASE, daemon.publicKeyB64, { send: daemon.fetch });

    expect(first.sessionId).not.toBe(second.sessionId);
  });

  it('is told to upgrade by a desktop that speaks a newer protocol', async () => {
    const send = vi.fn(() => jsonAnswer({ detail: { code: 'e2ee_upgrade_required' } }, 426));

    expect(await failureOf(performHandshake(BASE, new FakeDaemon().publicKeyB64, { send }))).toBe('upgrade_required');
  });

  it.each([400, 404, 500, 503])('fails on a refusal with status %i', async (status) => {
    const send = vi.fn(() => jsonAnswer({ detail: 'no' }, status));

    expect(await failureOf(performHandshake(BASE, new FakeDaemon().publicKeyB64, { send }))).toBe('failed');
  });

  it('fails, keeping the cause, when the desktop cannot be reached', async () => {
    const cause = new TypeError('Failed to fetch');
    const send = vi.fn(() => Promise.reject(cause));

    const error = await performHandshake(BASE, new FakeDaemon().publicKeyB64, { send }).catch(
      (rejection: unknown) => rejection,
    );

    expect(error).toBeInstanceOf(E2EEHandshakeError);
    expect((error as E2EEHandshakeError).cause).toBe(cause);
  });

  it('fails when the desktop holds another key than the link names', async () => {
    const daemon = new FakeDaemon();
    const other = encodeUrlBase64(x25519PublicKey(nobleRandomBytes(32)));

    expect(await failureOf(performHandshake(BASE, other, { send: daemon.fetch }))).toBe('failed');
  });

  it('refuses a reply that was not sealed by the key of the link, however well formed', async () => {
    const forged = encodeUrlBase64(nobleRandomBytes(32 + 16 + 12));
    const send = vi.fn(() => jsonAnswer({ data: { type: 'e2ee_ready', version: 2, msg: forged } }));

    expect(await failureOf(performHandshake(BASE, new FakeDaemon().publicKeyB64, { send }))).toBe('failed');
  });

  it.each([
    ['without the data envelope', {}],
    ['without a message', { data: { type: 'e2ee_ready', version: 2 } }],
    ['with a message that is not text', { data: { type: 'e2ee_ready', version: 2, msg: 5 } }],
    ['with a message that is not base64', { data: { type: 'e2ee_ready', version: 2, msg: '***' } }],
  ])('refuses a reply %s', async (_name, body) => {
    const send = vi.fn(() => jsonAnswer(body));

    expect(await failureOf(performHandshake(BASE, new FakeDaemon().publicKeyB64, { send }))).toBe('failed');
  });

  it('refuses a reply that is not JSON', async () => {
    const send = vi.fn(() => Promise.resolve(new Response('<html>captive portal</html>', { status: 200 })));

    expect(await failureOf(performHandshake(BASE, new FakeDaemon().publicKeyB64, { send }))).toBe('failed');
  });

  it('opens the session of a reply put together by hand, which is what the refusals below are measured against', async () => {
    const daemon = new FakeDaemon();
    const send = vi.fn(async (_url: string, init?: RequestInit) =>
      jsonAnswer({ data: { type: 'e2ee_ready', version: 2, msg: sealedReply(daemon, init, 'by-hand') } }),
    );

    expect((await performHandshake(BASE, daemon.publicKeyB64, { send })).sessionId).toBe('by-hand');
  });

  it.each([
    ['of another type', { type: 'e2ee_hello' }],
    ['of another version', { version: 1 }],
  ])('refuses a reply %s although the desktop key sealed it', async (_name, override) => {
    const daemon = new FakeDaemon();
    const send = vi.fn(async (_url: string, init?: RequestInit) =>
      jsonAnswer({
        data: { type: 'e2ee_ready', version: 2, msg: sealedReply(daemon, init, 'by-hand'), ...override },
      }),
    );

    expect(await failureOf(performHandshake(BASE, daemon.publicKeyB64, { send }))).toBe('failed');
  });

  it('refuses a session that carries no id', async () => {
    const daemon = new FakeDaemon();
    const send = vi.fn(async (_url: string, init?: RequestInit) =>
      jsonAnswer({ data: { type: 'e2ee_ready', version: 2, msg: sealedReply(daemon, init, '') } }),
    );

    expect(await failureOf(performHandshake(BASE, daemon.publicKeyB64, { send }))).toBe('failed');
  });

  it.each([
    ['not base64', '***'],
    ['of the wrong length', encodeUrlBase64(new Uint8Array(31))],
    ['empty', ''],
  ])('refuses a link whose key is %s without sending anything', async (_name, key) => {
    const send = vi.fn<typeof fetch>();

    expect(await failureOf(performHandshake(BASE, key, { send }))).toBe('failed');
    expect(send).not.toHaveBeenCalled();
  });
});
