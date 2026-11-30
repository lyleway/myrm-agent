/** @vitest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import { deferred } from '@/test-utils/deferred';
import type { OpenTerminalRequest, TerminalSession } from '@/services/terminal';

const mocks = vi.hoisted(() => ({
  list: vi.fn<(chatId?: string) => Promise<TerminalSession[]>>(),
  open: vi.fn<(request: OpenTerminalRequest) => Promise<TerminalSession>>(),
  end: vi.fn<(id: string) => Promise<void>>(),
}));

vi.mock('@/services/terminal', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/terminal')>()),
  listTerminalSessions: mocks.list,
  openTerminalSession: mocks.open,
  endTerminalSession: mocks.end,
}));

import { useShellTerminalSession } from '../useShellTerminalSession';

const SIZE = { columns: 100, rows: 30 };

const session = (id: string, overrides: Partial<TerminalSession> = {}): TerminalSession => ({
  id,
  kind: 'shell',
  program: '/bin/zsh',
  chatId: 'chat-1',
  backend: null,
  account: null,
  columns: 80,
  rows: 24,
  createdAt: 1700000000,
  exitCode: null,
  ...overrides,
});

const mount = (chatId = 'chat-1') => renderHook(() => useShellTerminalSession(chatId));
const reportSize = (result: { current: { reportSize: (size: typeof SIZE) => void } }) =>
  act(() => result.current.reportSize(SIZE));

describe('useShellTerminalSession', () => {
  beforeEach(() => {
    mocks.list.mockReset();
    mocks.open.mockReset();
    mocks.end.mockReset();
    mocks.list.mockResolvedValue([]);
    mocks.end.mockResolvedValue(undefined);
  });

  describe('finding the shell of the chat', () => {
    it('looks first, and shows the latest shell that is still running', async () => {
      mocks.list.mockResolvedValue([
        session('old-exited', { exitCode: 0 }),
        session('older-running'),
        session('login', { kind: 'login', backend: 'claude' }),
        session('latest-running'),
        session('latest-login', { kind: 'login', backend: 'codex' }),
      ]);
      const { result } = mount();
      expect(result.current.model).toEqual({ phase: 'looking' });

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'latest-running' }));
      expect(mocks.list).toHaveBeenCalledWith('chat-1');
      expect(mocks.open).not.toHaveBeenCalled();
    });

    it('skips a later shell that has already exited in favour of an earlier one still running', async () => {
      mocks.list.mockResolvedValue([session('running'), session('exited-later', { exitCode: 1 })]);
      const { result } = mount();

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'running' }));
    });

    it('opens no shell of its own while one is running', async () => {
      mocks.list.mockResolvedValue([session('running')]);
      const { result } = mount();
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));

      await reportSize(result);

      expect(mocks.open).not.toHaveBeenCalled();
    });

    it('says why it could not look', async () => {
      mocks.list.mockRejectedValue(new ApiError('forbidden', 403));
      const { result } = mount();

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'failed', failure: 'unavailable' }));
    });

    it('ignores what it found once the view is left', async () => {
      const found = deferred<TerminalSession[]>();
      mocks.list.mockReturnValue(found.promise);
      const { result, unmount } = mount();

      unmount();
      await act(async () => found.resolve([session('running')]));

      expect(result.current.model).toEqual({ phase: 'looking' });
    });
  });

  describe('opening one', () => {
    it('opens a shell to fit the view when there is none, and only once the size is known', async () => {
      mocks.open.mockResolvedValue(session('fresh'));
      const { result } = mount();
      await waitFor(() => expect(result.current.model).toEqual({ phase: 'opening' }));
      expect(mocks.open).not.toHaveBeenCalled();

      await reportSize(result);

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'fresh' }));
      expect(mocks.open).toHaveBeenCalledWith({ kind: 'shell', chatId: 'chat-1', ...SIZE });
    });

    it('opens right after looking when the size was reported first', async () => {
      mocks.open.mockResolvedValue(session('fresh'));
      const { result } = mount();
      await reportSize(result);

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'fresh' }));
    });

    it('opens one shell however often the size is reported while it is opening', async () => {
      const opened = deferred<TerminalSession>();
      mocks.open.mockReturnValue(opened.promise);
      const { result } = mount();
      await waitFor(() => expect(result.current.model.phase).toBe('opening'));

      await reportSize(result);
      await reportSize(result);
      await act(async () => result.current.reportSize({ columns: 120, rows: 40 }));
      await act(async () => opened.resolve(session('fresh')));

      expect(mocks.open).toHaveBeenCalledTimes(1);
      expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'fresh' });
    });

    it.each([
      [429, 'limit'],
      [404, 'workspaceMissing'],
      [503, 'unavailable'],
      [500, 'failed'],
    ] as const)('says why it could not open (%i)', async (status, failure) => {
      mocks.open.mockRejectedValue(new ApiError('no', status));
      const { result } = mount();
      await reportSize(result);

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'failed', failure }));
    });

    it('ends a shell it opened for a view that was left in the meantime, so a glance leaves nothing running', async () => {
      const opened = deferred<TerminalSession>();
      mocks.open.mockReturnValue(opened.promise);
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(mocks.open).toHaveBeenCalled());

      unmount();
      await act(async () => opened.resolve(session('orphan')));

      expect(mocks.end).toHaveBeenCalledWith('orphan');
    });

    it('does not mind failing to end that orphan', async () => {
      const opened = deferred<TerminalSession>();
      mocks.open.mockReturnValue(opened.promise);
      mocks.end.mockRejectedValue(new Error('gone'));
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(mocks.open).toHaveBeenCalled());
      unmount();

      await act(async () => opened.resolve(session('orphan')));

      expect(mocks.end).toHaveBeenCalledTimes(1);
    });
  });

  describe('start', () => {
    it('opens a fresh shell after the previous one was ended', async () => {
      mocks.list.mockResolvedValue([]);
      mocks.open.mockResolvedValueOnce(session('first')).mockResolvedValueOnce(session('second'));
      const { result } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'first' }));

      act(() => result.current.start());

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'second' }));
      expect(mocks.end).toHaveBeenCalledWith('first');
      expect(mocks.open).toHaveBeenLastCalledWith({ kind: 'shell', chatId: 'chat-1', ...SIZE });
    });

    it('lets the old shell go without waiting for it, and without minding that it fails to', async () => {
      mocks.open.mockResolvedValueOnce(session('first')).mockResolvedValueOnce(session('second'));
      mocks.end.mockRejectedValue(new Error('already gone'));
      const { result } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));

      act(() => result.current.start());

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'second' }));
    });

    it('opens one from nothing, and tries again after a failure', async () => {
      mocks.open.mockRejectedValueOnce(new ApiError('busy', 500)).mockResolvedValueOnce(session('fresh'));
      const { result } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('failed'));

      act(() => result.current.start());

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'fresh' }));
      expect(mocks.end).not.toHaveBeenCalled();
    });
  });

  describe('end', () => {
    it('ends the shell on the server and shows that nothing is running', async () => {
      mocks.list.mockResolvedValue([session('running')]);
      const { result } = mount();
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));

      let ended = false;
      await act(async () => {
        ended = await result.current.end();
      });

      expect(ended).toBe(true);
      expect(mocks.end).toHaveBeenCalledWith('running');
      expect(result.current.model).toEqual({ phase: 'empty' });
    });

    it('keeps showing the shell, and says so, when the server could not end it', async () => {
      mocks.list.mockResolvedValue([session('running')]);
      mocks.end.mockRejectedValue(new ApiError('boom', 500));
      const { result } = mount();
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));

      let ended = true;
      await act(async () => {
        ended = await result.current.end();
      });

      expect(ended).toBe(false);
      expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'running' });
    });

    it('has nothing to end without a shell, and asks the server nothing', async () => {
      const { result } = mount();
      await waitFor(() => expect(result.current.model.phase).toBe('opening'));

      let ended = false;
      await act(async () => {
        ended = await result.current.end();
      });

      expect(ended).toBe(true);
      expect(mocks.end).not.toHaveBeenCalled();
    });
  });
});
