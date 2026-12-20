/**
 * The workspace stream connection: one SSE connection that carries the status of every chat session. A turn's own
 * content never travels on it, so a content frame from the server is ignored and nothing accumulates for it.
 *
 * The first block drives the callbacks by hand on a stubbed library; the second runs the real fetch-event-source over
 * a scripted fetch, because whether the stream stops, retries or reconnects is decided by the library's own loop.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type StreamOptions = {
  credentials: RequestCredentials;
  onopen: (response: Response) => Promise<void>;
  onmessage: (event: { event: string; data: string }) => void;
};

type OpenStream = (url: string, options: StreamOptions) => Promise<void>;

const harness = vi.hoisted(() => ({
  options: null as StreamOptions | null,
  realStream: null as OpenStream | null,
  e2eBase: null as string | null,
  opened: vi.fn<(url: string) => void>(),
  chat: { setSessionStatus: vi.fn(), initSessionStatuses: vi.fn() },
  apiRequest: vi.fn(),
}));

vi.mock('@microsoft/fetch-event-source', () => ({
  // A plain function rather than a spy: a spy attaches its own handler to the promise it returns, which would hide an
  // unhandled rejection from the code under test.
  fetchEventSource: (url: string, options: StreamOptions) => {
    harness.opened(url);
    harness.options = options;
    return harness.realStream?.(url, options) ?? new Promise<void>(() => undefined);
  },
}));
vi.mock('@/lib/api', () => ({
  getApiUrl: (path: string) => `http://api.test/api/v1${path}`,
  apiRequest: harness.apiRequest,
}));
vi.mock('@/lib/deploy-mode', () => ({
  getApiBaseUrl: () => 'http://api.test/api/v1',
  resolveE2eApiBase: () => harness.e2eBase,
}));
vi.mock('@/lib/utils/authHeaders', () => ({ getAuthHeaders: () => ({}) }));
vi.mock('@/store/useChatStore', () => ({ default: { getState: () => harness.chat } }));

import { connectionManager } from '../ConnectionManager';

const RECONNECTED_EVENT = 'myrm_workspace_stream_reconnected';
const STREAM_RESPONSE = () => new Response('', { status: 200, headers: { 'content-type': 'text/event-stream' } });

function openedStream(): StreamOptions {
  if (!harness.options) {
    throw new Error('the workspace stream was never opened');
  }
  return harness.options;
}

const unhandledRejection = vi.fn();

beforeEach(() => {
  harness.options = null;
  harness.realStream = null;
  harness.e2eBase = null;
  harness.chat.setSessionStatus.mockReset();
  harness.chat.initSessionStatuses.mockReset();
  harness.apiRequest.mockReset().mockResolvedValue({ activeSessions: [{ chatId: 'chat-live', agentType: 'general' }] });
  harness.opened.mockClear();
  unhandledRejection.mockReset();
  process.on('unhandledRejection', unhandledRejection);
});

afterEach(() => {
  process.off('unhandledRejection', unhandledRejection);
  connectionManager.disconnect();
  vi.restoreAllMocks();
});

/** Lets every rejection that nobody handled surface before the test looks for one. */
const settle = () => new Promise((resolve) => setImmediate(resolve));

describe('ConnectionManager', () => {
  it('opens the workspace stream once, however often it is asked to connect', () => {
    connectionManager.connect();
    connectionManager.connect();

    expect(harness.opened).toHaveBeenCalledTimes(1);
    expect(harness.opened).toHaveBeenCalledWith('http://api.test/api/v1/workspace/stream');
  });

  it('announces readiness and seeds the sidebar from the sessions generating right now once the stream opens', async () => {
    const ready = vi.fn();
    window.addEventListener('myrm_workspace_stream_ready', ready);
    connectionManager.connect();

    await openedStream().onopen(STREAM_RESPONSE());

    expect(ready).toHaveBeenCalledTimes(1);
    await vi.waitFor(() =>
      expect(harness.chat.initSessionStatuses).toHaveBeenCalledWith({ 'chat-live': 'generating' }),
    );
    window.removeEventListener('myrm_workspace_stream_ready', ready);
  });

  it('refuses a response that is not an event stream', async () => {
    connectionManager.connect();

    await expect(openedStream().onopen(new Response('', { status: 502 }))).rejects.toThrow(
      'Failed to connect to workspace stream',
    );
  });

  it('shows a session_status frame as the status of that chat', () => {
    connectionManager.connect();

    openedStream().onmessage({
      event: 'session_status',
      data: JSON.stringify({ chat_id: 'chat-1', status: 'awaiting_approval', agent_type: 'general' }),
    });

    expect(harness.chat.setSessionStatus).toHaveBeenCalledWith('chat-1', 'awaiting_approval');
  });

  it('logs and skips a session_status frame it cannot parse', () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    connectionManager.connect();

    openedStream().onmessage({ event: 'session_status', data: '{not json' });

    expect(harness.chat.setSessionStatus).not.toHaveBeenCalled();
    expect(logged).toHaveBeenCalledTimes(1);
  });

  it('announces a reconnect so views resync, but not the first connection', async () => {
    const reconnected = vi.fn();
    window.addEventListener(RECONNECTED_EVENT, reconnected);
    connectionManager.connect();

    await openedStream().onopen(STREAM_RESPONSE());
    expect(reconnected).not.toHaveBeenCalled();

    await openedStream().onopen(STREAM_RESPONSE());
    expect(reconnected).toHaveBeenCalledTimes(1);
    window.removeEventListener(RECONNECTED_EVENT, reconnected);
  });

  it('does not consume turn content: a content frame is ignored and no content hook exists', () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    connectionManager.connect();

    openedStream().onmessage({
      event: 'multiplex',
      data: JSON.stringify({ chat_id: 'chat-1', message_id: 'msg-1', raw_chunk: 'data: {"type":"message"}\n\n' }),
    });

    expect(logged).not.toHaveBeenCalled();
    expect(harness.chat.setSessionStatus).not.toHaveBeenCalled();
    expect('registerMultiplexHandler' in connectionManager).toBe(false);
    expect('__MYRM_MULTIPLEX_STATS__' in window).toBe(false);
  });

  it('lets a caller wait for the stream, also through the page bridge, and answers at once when it is open', async () => {
    const waiting = window.__MYRM_WAIT_WORKSPACE_STREAM__?.();
    await openedStream().onopen(STREAM_RESPONSE());

    expect(await waiting).toEqual({ ok: true, origin: 'http://api.test' });
    expect(await connectionManager.waitUntilReady()).toEqual({ ok: true, origin: 'http://api.test' });
    expect(harness.opened).toHaveBeenCalledTimes(1);
  });

  it('stops waiting when the stream does not open in time, and says so', async () => {
    expect(await connectionManager.waitUntilReady(10)).toEqual({
      ok: false,
      origin: 'http://api.test',
      err: 'workspace-stream-ready-timeout',
    });
  });

  it('publishes no E2E handles in a production build', async () => {
    const handles = { wait: window.__MYRM_WAIT_WORKSPACE_STREAM__, status: window.__MYRM_WORKSPACE_STREAM_STATUS__ };
    delete window.__MYRM_WAIT_WORKSPACE_STREAM__;
    delete window.__MYRM_WORKSPACE_STREAM_STATUS__;
    vi.stubEnv('NODE_ENV', 'production');
    vi.resetModules();
    try {
      await import('../ConnectionManager');

      expect(window.__MYRM_WAIT_WORKSPACE_STREAM__).toBeUndefined();
      expect(window.__MYRM_WORKSPACE_STREAM_STATUS__).toBeUndefined();
    } finally {
      vi.unstubAllEnvs();
      window.__MYRM_WAIT_WORKSPACE_STREAM__ = handles.wait;
      window.__MYRM_WORKSPACE_STREAM_STATUS__ = handles.status;
    }
  });

  it.each([
    { e2eBase: null, credentials: 'include' },
    { e2eBase: 'http://e2e.test/api/v1', credentials: 'omit' },
  ])('asks for $credentials credentials when the E2E base is $e2eBase', ({ e2eBase, credentials }) => {
    harness.e2eBase = e2eBase;
    connectionManager.connect();

    expect(openedStream().credentials).toBe(credentials);
  });

  it('logs a stream that dies of something unexpected instead of leaving an unhandled rejection', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    harness.realStream = () => Promise.reject(new Error('library failed'));

    connectionManager.connect();
    await settle();

    expect(logged).toHaveBeenCalledWith('Workspace stream stopped unexpectedly:', new Error('library failed'));
    expect(unhandledRejection).not.toHaveBeenCalled();
  });

  it('seeds the sidebar with nothing when the snapshot lists no sessions', async () => {
    harness.apiRequest.mockResolvedValue({});
    connectionManager.connect();

    await openedStream().onopen(STREAM_RESPONSE());

    await vi.waitFor(() => expect(harness.chat.initSessionStatuses).toHaveBeenCalledWith({}));
  });

  it('keeps the stream open when the sessions snapshot cannot be fetched', async () => {
    harness.apiRequest.mockRejectedValue(new Error('offline'));
    connectionManager.connect();

    await openedStream().onopen(STREAM_RESPONSE());
    await settle();

    expect(harness.apiRequest).toHaveBeenCalledTimes(1);
    expect(harness.chat.initSessionStatuses).not.toHaveBeenCalled();
    expect(window.__MYRM_WORKSPACE_STREAM_STATUS__?.()).toEqual({ connected: true, origin: 'http://api.test' });
    expect(unhandledRejection).not.toHaveBeenCalled();
  });
});

describe('ConnectionManager on the real fetch-event-source', () => {
  const fakeFetch = vi.fn<typeof fetch>();

  /** A healthy event stream the test can end by hand: `serverEnd()` is the server closing it cleanly. */
  function openStream(): { response: Response; serverEnd: () => void } {
    const body = new TransformStream<Uint8Array, Uint8Array>();
    const writer = body.writable.getWriter();
    return {
      response: new Response(body.readable, { status: 200, headers: { 'content-type': 'text/event-stream' } }),
      serverEnd: () => void writer.close(),
    };
  }

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    const library = await vi.importActual<typeof import('@microsoft/fetch-event-source')>(
      '@microsoft/fetch-event-source',
    );
    harness.realStream = library.fetchEventSource;
    fakeFetch.mockReset();
    vi.stubGlobal('fetch', fakeFetch);
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  afterEach(() => {
    connectionManager.disconnect();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it.each([401, 403])(
    'stops for good on a %i: one request, disconnected, ready rejected, and connect() starts over',
    async (status) => {
      fakeFetch.mockImplementation(async () => new Response('', { status }));

      const ready = connectionManager.waitUntilReady(60_000);
      await vi.advanceTimersByTimeAsync(10_000);

      expect(fakeFetch).toHaveBeenCalledTimes(1);
      expect(window.__MYRM_WORKSPACE_STREAM_STATUS__?.()).toEqual({ connected: false, origin: null });
      expect(await ready).toMatchObject({ ok: false, err: expect.stringContaining(String(status)) });
      await settle();
      expect(unhandledRejection).not.toHaveBeenCalled();

      const opened = vi.fn();
      window.addEventListener('myrm_workspace_stream_ready', opened);
      fakeFetch.mockImplementation(async () => openStream().response);
      connectionManager.connect();
      await vi.advanceTimersByTimeAsync(0);

      expect(fakeFetch).toHaveBeenCalledTimes(2);
      expect(opened).toHaveBeenCalledTimes(1);
      window.removeEventListener('myrm_workspace_stream_ready', opened);
    },
  );

  it('reconnects within a second when the server ends a healthy stream, and announces the reconnect', async () => {
    const first = openStream();
    fakeFetch.mockResolvedValueOnce(first.response).mockImplementation(async () => openStream().response);
    const reconnected = vi.fn();
    window.addEventListener(RECONNECTED_EVENT, reconnected);

    connectionManager.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(fakeFetch).toHaveBeenCalledTimes(1);
    expect(reconnected).not.toHaveBeenCalled();

    first.serverEnd();
    await vi.advanceTimersByTimeAsync(999);
    expect(fakeFetch).toHaveBeenCalledTimes(1);
    expect(window.__MYRM_WORKSPACE_STREAM_STATUS__?.()).toEqual({ connected: false, origin: null });
    await vi.advanceTimersByTimeAsync(1);

    expect(fakeFetch).toHaveBeenCalledTimes(2);
    expect(reconnected).toHaveBeenCalledTimes(1);
    expect(window.__MYRM_WORKSPACE_STREAM_STATUS__?.()).toEqual({ connected: true, origin: 'http://api.test' });
    window.removeEventListener(RECONNECTED_EVENT, reconnected);
  });

  it('does not reconnect after disconnect(), even when the server ends the stream at that moment', async () => {
    const first = openStream();
    fakeFetch.mockResolvedValueOnce(first.response).mockImplementation(async () => openStream().response);
    connectionManager.connect();
    await vi.advanceTimersByTimeAsync(0);

    connectionManager.disconnect();
    first.serverEnd();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fakeFetch).toHaveBeenCalledTimes(1);

    connectionManager.connect();
    await vi.advanceTimersByTimeAsync(0);
    expect(fakeFetch).toHaveBeenCalledTimes(2);
  });

  it('cancels a reconnect that is still waiting when disconnect() is called', async () => {
    const first = openStream();
    fakeFetch.mockResolvedValueOnce(first.response).mockImplementation(async () => openStream().response);
    connectionManager.connect();
    await vi.advanceTimersByTimeAsync(0);
    first.serverEnd();
    await vi.advanceTimersByTimeAsync(500);

    connectionManager.disconnect();
    await vi.advanceTimersByTimeAsync(10_000);

    expect(fakeFetch).toHaveBeenCalledTimes(1);
  });

  it('never reconnects faster than once a second when the server ends every stream at once', async () => {
    const requestedAt: number[] = [];
    fakeFetch.mockImplementation(async () => {
      requestedAt.push(Date.now());
      const stream = openStream();
      stream.serverEnd();
      return stream.response;
    });

    connectionManager.connect();
    await vi.advanceTimersByTimeAsync(5_500);

    expect(requestedAt).toHaveLength(6);
    const gaps = requestedAt.slice(1).map((at, index) => at - (requestedAt[index] ?? 0));
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(1_000);
  });

  it('retries after a second, without logging, when the browser aborts the request on its own', async () => {
    fakeFetch
      .mockRejectedValueOnce(new DOMException('aborted by the browser', 'AbortError'))
      .mockImplementation(async () => openStream().response);

    connectionManager.connect();
    await vi.advanceTimersByTimeAsync(999);
    expect(fakeFetch).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);

    expect(fakeFetch).toHaveBeenCalledTimes(2);
    expect(console.error).not.toHaveBeenCalled();
    expect(window.__MYRM_WORKSPACE_STREAM_STATUS__?.()).toEqual({ connected: true, origin: 'http://api.test' });
  });
});
