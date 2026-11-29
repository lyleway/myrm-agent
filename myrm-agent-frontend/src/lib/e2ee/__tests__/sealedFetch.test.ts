import { beforeEach, describe, expect, it, vi } from 'vitest';
import { E2EECryptoError, E2EEUnsupportedRequestError } from '../errors';
import { performHandshake } from '../handshake';
import { sealedFetch } from '../sealedFetch';
import type { E2EESession } from '../session';
import { FakeDaemon, type DaemonReply } from './fakeDaemon';

const BASE = 'http://desktop.test';
const CHATS = `${BASE}/api/v1/chats`;

let daemon: FakeDaemon;
let session: E2EESession;

beforeEach(async () => {
  daemon = new FakeDaemon();
  session = await performHandshake(BASE, daemon.publicKeyB64, { send: daemon.fetch });
});

const call = (url: string, init: RequestInit = {}, pairToken?: string) =>
  sealedFetch(session, url, init, { pairToken, send: daemon.fetch });

/** The answers the desktop gave, as the wire carried them, in the order they were given. */
function recordAnswers(): string[] {
  const answers: string[] = [];
  const send = daemon.fetch.getMockImplementation();
  daemon.fetch.mockImplementation(async (input, init) => {
    const answer = await (send as NonNullable<typeof send>)(input, init);
    answers.push(await answer.clone().text());
    return answer;
  });
  return answers;
}

/** The desktop's answers go through `rewrite` on their way to the browser: a hostile or merely sloppy intermediary. */
function interfere(rewrite: (wire: string) => string): void {
  const send = daemon.fetch.getMockImplementation() as NonNullable<
    ReturnType<typeof daemon.fetch.getMockImplementation>
  >;
  daemon.fetch.mockImplementation(async (input, init) => {
    const answer = await send(input, init);
    return new Response(rewrite(await answer.text()), { status: answer.status, headers: answer.headers });
  });
}

describe('a request on a secure session', () => {
  it('reaches the desktop sealed: body and pair token are opened there, and neither crosses the wire in the clear', async () => {
    await call(CHATS, { method: 'POST', body: '{"message":"my secret plan"}' }, 'pair-token-123');

    expect(daemon.seen).toEqual([
      { method: 'POST', path: '/api/v1/chats', body: '{"message":"my secret plan"}', pairToken: 'pair-token-123' },
    ]);
    const captured = daemon.wire.slice(1).join('\n');
    expect(captured).not.toContain('my secret plan');
    expect(captured).not.toContain('pair-token-123');
  });

  it('names its session, declares the sealed content type, and carries no plain pair header', async () => {
    await call(CHATS, { method: 'POST', body: '{}', headers: { 'Content-Type': 'application/json' } }, 'pair');

    const headers = new Headers(daemon.fetch.mock.calls[1]?.[1]?.headers);
    expect(headers.get('x-e2ee-session')).toBe(session.sessionId);
    expect(headers.get('content-type')).toBe('application/e2ee+json');
    expect(headers.get('x-pair-token')).toBeNull();
    expect(headers.get('x-e2ee-pair-token')).toBeTruthy();
  });

  it('keeps the other headers and options of the caller', async () => {
    const signal = new AbortController().signal;

    await call(CHATS, {
      headers: { Accept: 'application/json', 'X-Custom': '1' },
      signal,
      credentials: 'include',
      cache: 'no-store',
    });

    const init = daemon.fetch.mock.calls[1]?.[1];
    const headers = new Headers(init?.headers);
    expect(headers.get('accept')).toBe('application/json');
    expect(headers.get('x-custom')).toBe('1');
    expect(init).toMatchObject({ signal, credentials: 'include', cache: 'no-store' });
  });

  it('sends no body and no pair token when there is none', async () => {
    await call(CHATS);

    const init = daemon.fetch.mock.calls[1]?.[1];
    expect(init?.body).toBeUndefined();
    expect(new Headers(init?.headers).get('x-e2ee-pair-token')).toBeNull();
    expect(daemon.seen).toEqual([{ method: 'GET', path: '/api/v1/chats' }]);
  });

  it('leaves an empty body alone, because the desktop expects none to be sealed', async () => {
    await call(CHATS, { method: 'POST', body: '', headers: { 'Content-Type': 'application/json' } });

    const init = daemon.fetch.mock.calls[1]?.[1];
    expect(init?.body).toBe('');
    expect(new Headers(init?.headers).get('content-type')).toBe('application/json');
  });

  it('binds its frames to the decoded path, so a percent-encoded address and the route the desktop matches agree', async () => {
    await call(`${BASE}/api/v1/chats/%E4%BD%A0%E5%A5%BD/messages?limit=5&q=%E4%BD%A0`, {
      method: 'POST',
      body: '{"a":1}',
    });

    expect(daemon.seen[0]).toMatchObject({ path: '/api/v1/chats/你好/messages', body: '{"a":1}' });
  });

  it('binds its frames to the method in upper case, whichever way the caller wrote it', async () => {
    await call(CHATS, { method: 'patch', body: '{"a":1}' });

    expect(daemon.seen[0]).toMatchObject({ method: 'PATCH', body: '{"a":1}' });
  });

  it('accepts a relative address, since only its path matters', async () => {
    await call('/api/v1/chats', { method: 'POST', body: '{"a":1}' });

    expect(daemon.seen[0]).toMatchObject({ path: '/api/v1/chats', body: '{"a":1}' });
  });

  it.each([
    ['a form', () => new FormData(), 'POST'],
    ['bytes', () => new Uint8Array([1, 2]), 'POST'],
    ['a stream', () => new ReadableStream(), 'POST'],
    ['text on GET', () => 'x', 'GET'],
    ['text on DELETE', () => 'x', 'DELETE'],
  ])('refuses %s, because it would have to travel in the clear, and sends nothing', async (_name, body, method) => {
    await expect(call(CHATS, { method, body: body() as BodyInit })).rejects.toBeInstanceOf(E2EEUnsupportedRequestError);

    expect(daemon.fetch).toHaveBeenCalledTimes(1);
  });

  it('refuses an address whose path cannot be bound', async () => {
    await expect(call(`${BASE}/api/%zz`)).rejects.toBeInstanceOf(E2EEUnsupportedRequestError);

    expect(daemon.fetch).toHaveBeenCalledTimes(1);
  });

  it('goes out before the first await, so a page that is closing can still send it', () => {
    void call(CHATS, { method: 'POST', body: '{"a":1}', keepalive: true });

    expect(daemon.fetch).toHaveBeenCalledTimes(2);
  });
});

describe('a JSON answer', () => {
  it('is opened, so the caller reads plain JSON with the status the desktop gave', async () => {
    daemon.respond = () => ({ status: 201, json: { data: { id: 'c1', title: '你好' } } });

    const answer = await call(CHATS, { method: 'POST', body: '{}' });

    expect(answer.status).toBe(201);
    expect(await answer.json()).toEqual({ data: { id: 'c1', title: '你好' } });
  });

  it('is opened when it is an error as well', async () => {
    daemon.respond = () => ({ status: 404, json: { detail: 'Chat not found' } });

    const answer = await call(CHATS);

    expect(answer.ok).toBe(false);
    expect(answer.status).toBe(404);
    expect(await answer.json()).toEqual({ detail: 'Chat not found' });
  });

  it('says it is JSON and no longer claims the length of the ciphertext', async () => {
    const answer = await call(CHATS);

    expect(answer.headers.get('content-type')).toBe('application/json');
    expect(answer.headers.get('content-length')).toBeNull();
  });

  it('is not readable on the wire', async () => {
    const answers = recordAnswers();
    daemon.respond = () => ({ json: { data: { secret: 'the launch code' } } });

    await call(CHATS);

    expect(answers.at(-1)).not.toContain('the launch code');
  });

  it('is refused when a single character of it was changed on the way', async () => {
    interfere((wire) => wire.replace(/"c":"(.)/, (_all, first: string) => `"c":"${first === 'A' ? 'B' : 'A'}`));

    await expect(call(CHATS)).rejects.toBeInstanceOf(E2EECryptoError);
  });

  it('is refused when it is an old answer played again in place of the next one', async () => {
    let first = '';
    interfere((wire) => (first ||= wire));

    await call(CHATS);

    await expect(call(CHATS)).rejects.toThrow('Frame counter rejected');
  });

  it('is refused when it was sealed for another request', async () => {
    const other = await daemon.fetch(`${BASE}/api/v1/other`, {
      headers: { 'x-e2ee-session': session.sessionId },
    });
    const wrongAnswer = await other.text();
    // The answer to /api/v1/other was never opened by the browser, so only its binding can stop it.
    interfere(() => wrongAnswer);

    await expect(call(CHATS)).rejects.toBeInstanceOf(E2EECryptoError);
  });

  it.each([
    ['not an envelope', 'plain text'],
    ['an envelope of another version', '{"v":1,"c":"AAAA"}'],
    ['an envelope without a frame', '{"v":2}'],
    ['an empty frame', '{"v":2,"c":""}'],
  ])('is refused when it is %s', async (_name, body) => {
    const send = vi.fn(() =>
      Promise.resolve(new Response(body, { status: 200, headers: { 'content-type': 'application/e2ee+json' } })),
    );

    await expect(sealedFetch(session, CHATS, {}, { send })).rejects.toThrow('Invalid E2EE envelope');
  });
});

describe('an event stream', () => {
  const EVENTS = [
    'event: message\ndata: {"type":"message","text":"你好，世界"}\n\n',
    ': keepalive\n\n',
    'event: heartbeat\ndata: null\n\n',
    'data: {"type":"message_end"}\n\n',
  ];
  const PLAIN = EVENTS.join('');
  const stream = (reply: Partial<DaemonReply> = {}): void => {
    daemon.respond = () => ({ events: EVENTS, ...reply }) as DaemonReply;
  };

  it.each([1, 7, 64, 100_000])(
    'is handed on as the plain stream the application wrote, in chunks of %i bytes',
    async (chunkSize) => {
      stream({ chunkSize });

      const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);

      expect(answer.status).toBe(200);
      expect(answer.headers.get('content-type')).toContain('text/event-stream');
      expect(await answer.text()).toBe(PLAIN);
    },
  );

  it('is not readable on the wire', async () => {
    const answers = recordAnswers();
    stream();

    await (await call(`${BASE}/api/v1/agents/chat/c1/attach`)).text();

    expect(answers.at(-1)).not.toContain('你好');
    expect(answers.at(-1)).not.toContain('message_end');
    expect(answers.at(-1)).toContain('event: e2ee_frame');
  });

  it('delivers events as they arrive instead of holding them back until the stream ends', async () => {
    stream();
    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);
    const reader = answer.body?.getReader() as ReadableStreamDefaultReader<Uint8Array>;

    const first = await reader.read();

    expect(new TextDecoder().decode(first.value)).toBe(EVENTS[0]);
    await reader.cancel();
  });

  it('loses the blocks an intermediary adds between sealed events, such as its own keepalives', async () => {
    stream();
    interfere((wire) => wire.replace(/\n\n/g, '\n\n: relay keepalive\n\nretry: 1000\n\n'));

    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);

    expect(await answer.text()).toBe(PLAIN);
  });

  it('accepts the line endings of an intermediary that rewrites them', async () => {
    stream();
    interfere((wire) => wire.replace(/\n/g, '\r\n'));

    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);

    expect(await answer.text()).toBe(PLAIN);
  });

  it('fails the moment an event that was not sealed shows up, after delivering what was sealed before it', async () => {
    stream();
    interfere((wire) => wire.replace('\n\n', '\n\nevent: message\ndata: {"type":"approval_granted"}\n\n'));
    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);
    const reader = answer.body?.getReader() as ReadableStreamDefaultReader<Uint8Array>;

    expect(new TextDecoder().decode((await reader.read()).value)).toBe(EVENTS[0]);
    await expect(reader.read()).rejects.toThrow('Unsealed event on a secure stream');
  });

  it('fails on an event with a single character changed', async () => {
    stream();
    interfere((wire) => wire.replace(/"c":"(.)/, (_all, first: string) => `"c":"${first === 'A' ? 'B' : 'A'}`));
    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);

    await expect(answer.text()).rejects.toBeInstanceOf(E2EECryptoError);
  });

  it('fails on an event that is played twice', async () => {
    stream({ events: [EVENTS[0] as string] });
    interfere((wire) => wire + wire);
    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);

    await expect(answer.text()).rejects.toThrow('Frame counter rejected');
  });

  it('ends quietly when the connection ends in the middle of an event', async () => {
    stream({ events: [EVENTS[0] as string, EVENTS[2] as string] });
    interfere((wire) => wire.slice(0, wire.lastIndexOf('\n\n') - 5));

    const answer = await call(`${BASE}/api/v1/agents/chat/c1/attach`);

    expect(await answer.text()).toBe(EVENTS[0]);
  });

  it('leaves a stream that came back with an error status as it is', async () => {
    const send = vi.fn(() =>
      Promise.resolve(
        new Response('event: error\ndata: {}\n\n', { status: 502, headers: { 'content-type': 'text/event-stream' } }),
      ),
    );

    const answer = await sealedFetch(session, CHATS, {}, { send });

    expect(answer.status).toBe(502);
    expect(await answer.text()).toBe('event: error\ndata: {}\n\n');
  });
});

describe('an answer that is not sealed', () => {
  const plain = (body: string, status = 200, type = 'application/json') =>
    vi.fn(() => Promise.resolve(new Response(body, { status, headers: { 'content-type': type } })));

  it.each([
    ['JSON', '{"data":{"approved":true}}', 'application/json'],
    ['text', 'approved', 'text/plain'],
    ['a page', '<html>approved</html>', 'text/html'],
  ])(
    'is refused when it is %s with content, because anyone on the way could have written it',
    async (_name, body, type) => {
      await expect(sealedFetch(session, CHATS, {}, { send: plain(body, 200, type) })).rejects.toThrow(
        'Unsealed response',
      );
    },
  );

  it.each([
    ['empty', plain('')],
    ['a 204', vi.fn(() => Promise.resolve(new Response(null, { status: 204 })))],
  ])('is accepted when it says nothing: %s', async (_name, send) => {
    const answer = await sealedFetch(session, CHATS, {}, { send });

    expect(answer.ok).toBe(true);
    expect(await answer.text()).toBe('');
  });

  it.each([401, 403, 409, 413, 500, 503])('is accepted as the refusal it is when the status is %i', async (status) => {
    const body = JSON.stringify({ detail: 'refused' });

    const answer = await sealedFetch(session, CHATS, {}, { send: plain(body, status) });

    expect(answer.status).toBe(status);
    expect(await answer.json()).toEqual({ detail: 'refused' });
  });
});
