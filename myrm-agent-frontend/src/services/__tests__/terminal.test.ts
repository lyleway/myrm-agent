/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
  authToken: vi.fn<() => string | null>(),
  tauri: vi.fn<() => boolean>(),
  gateway: vi.fn<() => boolean>(),
}));

vi.mock('@/services/api', () => ({ apiClient: { get: mocks.get, post: mocks.post, delete: mocks.delete } }));
vi.mock('@/lib/guest', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/guest')>()),
  getAuthToken: mocks.authToken,
}));
vi.mock('@/lib/deploy-mode', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/deploy-mode')>()),
  isTauriRuntime: mocks.tauri,
  isRemoteGatewayActive: mocks.gateway,
}));
vi.mock('@/lib/api-url', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api-url')>()),
  getWsUrl: (endpoint: string) => `ws://localhost:8000/api/v1${endpoint}`,
}));

import {
  classifyTerminalError,
  encodeResizeFrame,
  endTerminalSession,
  getTerminalAvailability,
  isBrowserRemoteFromServer,
  listTerminalSessions,
  openTerminalSession,
  parseTerminalTextFrame,
  terminalStreamUrl,
} from '../terminal';

const sessionBody = {
  id: 'abc',
  kind: 'shell',
  program: '/bin/zsh',
  chat_id: 'chat-1',
  backend: null,
  account: null,
  columns: 100,
  rows: 30,
  created_at: 1700000000,
  exit_code: null,
};

describe('terminal service', () => {
  beforeEach(() => {
    mocks.get.mockReset();
    mocks.post.mockReset();
    mocks.delete.mockReset();
    mocks.authToken.mockReset();
    mocks.authToken.mockReturnValue(null);
    mocks.tauri.mockReset();
    mocks.tauri.mockReturnValue(false);
    mocks.gateway.mockReset();
    mocks.gateway.mockReturnValue(false);
  });

  describe('availability', () => {
    it('asks the server, silently, and passes the answer through', async () => {
      mocks.get.mockResolvedValue({ available: false, reason: 'remote' });

      await expect(getTerminalAvailability()).resolves.toEqual({ available: false, reason: 'remote' });
      expect(mocks.get).toHaveBeenCalledWith('/terminal/availability', { silent: true });
    });
  });

  describe('opening a terminal', () => {
    it('sends the request in the server vocabulary, with absent fields as null and remote off', async () => {
      mocks.post.mockResolvedValue(sessionBody);

      await openTerminalSession({ kind: 'shell', chatId: 'chat-1', columns: 100, rows: 30 });

      expect(mocks.post).toHaveBeenCalledWith(
        '/terminal/sessions',
        { kind: 'shell', chat_id: 'chat-1', backend: null, account: null, remote: false, columns: 100, rows: 30 },
        { silent: true },
      );
    });

    it('carries the agent, the account and the remote flag of a login', async () => {
      mocks.post.mockResolvedValue({
        ...sessionBody,
        kind: 'login',
        backend: 'claude',
        account: 'work',
        chat_id: null,
      });

      await openTerminalSession({
        kind: 'login',
        backend: 'claude',
        account: 'work',
        remote: true,
        columns: 80,
        rows: 24,
      });

      expect(mocks.post.mock.calls[0][1]).toEqual({
        kind: 'login',
        chat_id: null,
        backend: 'claude',
        account: 'work',
        remote: true,
        columns: 80,
        rows: 24,
      });
    });

    it('hands back the session in the vocabulary of the app', async () => {
      mocks.post.mockResolvedValue(sessionBody);

      await expect(openTerminalSession({ kind: 'shell', columns: 100, rows: 30 })).resolves.toEqual({
        id: 'abc',
        kind: 'shell',
        program: '/bin/zsh',
        chatId: 'chat-1',
        backend: null,
        account: null,
        columns: 100,
        rows: 30,
        createdAt: 1700000000,
        exitCode: null,
      });
    });
  });

  describe('listing and ending', () => {
    it('lists the terminals of a chat', async () => {
      mocks.get.mockResolvedValue([sessionBody, { ...sessionBody, id: 'def', exit_code: 0 }]);

      const sessions = await listTerminalSessions('chat-1');

      expect(mocks.get).toHaveBeenCalledWith('/terminal/sessions', { params: { chat_id: 'chat-1' }, silent: true });
      expect(sessions.map((session) => [session.id, session.exitCode])).toEqual([
        ['abc', null],
        ['def', 0],
      ]);
    });

    it('lists every terminal of the user when no chat is named', async () => {
      mocks.get.mockResolvedValue([]);

      await listTerminalSessions();

      expect(mocks.get).toHaveBeenCalledWith('/terminal/sessions', { params: { chat_id: undefined }, silent: true });
    });

    it('ends a terminal by its id, escaping what is not safe in a path', async () => {
      mocks.delete.mockResolvedValue(undefined);

      await endTerminalSession('a/b c');

      expect(mocks.delete).toHaveBeenCalledWith('/terminal/sessions/a%2Fb%20c', { silent: true });
    });
  });

  describe('the stream address', () => {
    it('carries the token of the session in the query, since a browser cannot set a header on a socket', () => {
      mocks.authToken.mockReturnValue('tok en&x=1');

      expect(terminalStreamUrl('abc')).toBe(
        'ws://localhost:8000/api/v1/terminal/sessions/abc/stream?token=tok+en%26x%3D1',
      );
    });

    it('has no query when nobody is signed in', () => {
      expect(terminalStreamUrl('abc')).toBe('ws://localhost:8000/api/v1/terminal/sessions/abc/stream');
    });

    it('escapes the id', () => {
      expect(terminalStreamUrl('a/b')).toContain('/terminal/sessions/a%2Fb/stream');
    });
  });

  describe('frames', () => {
    it('reads the exit report, with the code when there is one', () => {
      expect(parseTerminalTextFrame('{"type":"exit","exit_code":130}')).toEqual({ type: 'exit', exitCode: 130 });
      expect(parseTerminalTextFrame('{"type":"exit","exit_code":null}')).toEqual({ type: 'exit', exitCode: null });
      expect(parseTerminalTextFrame('{"type":"exit"}')).toEqual({ type: 'exit', exitCode: null });
      expect(parseTerminalTextFrame('{"type":"exit","exit_code":"3"}')).toEqual({ type: 'exit', exitCode: null });
    });

    it.each([['not json'], ['null'], ['3'], ['"exit"'], ['[]'], ['{"type":"resize"}'], ['{}']])(
      'does not take %s for an exit report',
      (text) => {
        expect(parseTerminalTextFrame(text)).toBeNull();
      },
    );

    it('writes the resize control frame the server reads', () => {
      expect(JSON.parse(encodeResizeFrame(120, 40))).toEqual({ type: 'resize', columns: 120, rows: 40 });
    });
  });

  describe('classifying a failure', () => {
    it.each([
      [403, 'unavailable'],
      [503, 'unavailable'],
      [404, 'workspaceMissing'],
      [409, 'notInstalled'],
      [429, 'limit'],
      [400, 'failed'],
      [500, 'failed'],
    ] as const)('maps status %i to %s', (status, kind) => {
      expect(classifyTerminalError(new ApiError('x', status))).toBe(kind);
    });

    it('calls anything else a plain failure', () => {
      expect(classifyTerminalError(new Error('network'))).toBe('failed');
      expect(classifyTerminalError('boom')).toBe('failed');
    });
  });

  describe('whether the browser is on another machine than the server', () => {
    const at = (hostname: string) => {
      vi.stubGlobal('location', { hostname });
    };

    afterEach(() => {
      vi.unstubAllGlobals();
    });

    it.each([['localhost'], ['127.0.0.1'], ['[::1]']])('is not the case at %s', (host) => {
      at(host);

      expect(isBrowserRemoteFromServer()).toBe(false);
    });

    it.each([['192.168.1.20'], ['my-server.example.com'], ['127.0.0.1.example.com']])('is the case at %s', (host) => {
      at(host);

      expect(isBrowserRemoteFromServer()).toBe(true);
    });

    it('is not the case in the desktop shell, whose own server is on this machine', () => {
      at('tauri.localhost');
      mocks.tauri.mockReturnValue(true);

      expect(isBrowserRemoteFromServer()).toBe(false);
    });

    it('is the case in the desktop shell once it talks to a remote gateway', () => {
      at('tauri.localhost');
      mocks.tauri.mockReturnValue(true);
      mocks.gateway.mockReturnValue(true);

      expect(isBrowserRemoteFromServer()).toBe(true);
    });
  });
});
