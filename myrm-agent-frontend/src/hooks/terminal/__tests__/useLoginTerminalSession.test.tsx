/** @vitest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import { deferred } from '@/test-utils/deferred';
import type { OpenTerminalRequest, TerminalSession } from '@/services/terminal';

const mocks = vi.hoisted(() => ({
  open: vi.fn<(request: OpenTerminalRequest) => Promise<TerminalSession>>(),
  end: vi.fn<(id: string) => Promise<void>>(),
  remote: vi.fn<() => boolean>(),
}));

vi.mock('@/services/terminal', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/terminal')>()),
  openTerminalSession: mocks.open,
  endTerminalSession: mocks.end,
  isBrowserRemoteFromServer: mocks.remote,
}));

import { useLoginTerminalSession } from '../useLoginTerminalSession';

const SIZE = { columns: 100, rows: 30 };

const session = (id: string): TerminalSession => ({
  id,
  kind: 'login',
  program: 'claude',
  chatId: null,
  backend: 'claude',
  account: null,
  columns: 100,
  rows: 30,
  createdAt: 1700000000,
  exitCode: null,
});

type Target = { backend: string; account?: string };
const mount = (target: Target = { backend: 'claude' }) =>
  renderHook((props: Target) => useLoginTerminalSession(props), { initialProps: target });
const reportSize = (result: { current: { reportSize: (size: typeof SIZE) => void } }) =>
  act(() => result.current.reportSize(SIZE));

describe('useLoginTerminalSession', () => {
  beforeEach(() => {
    mocks.open.mockReset();
    mocks.end.mockReset();
    mocks.remote.mockReset();
    mocks.remote.mockReturnValue(false);
    mocks.end.mockResolvedValue(undefined);
  });

  describe('opening', () => {
    it('is opening, and asks the server for nothing until the view has a size', () => {
      const { result } = mount();

      expect(result.current.model).toEqual({ phase: 'opening' });
      expect(mocks.open).not.toHaveBeenCalled();
    });

    it('opens the login of the agent to fit the view, and attaches to it', async () => {
      mocks.open.mockResolvedValue(session('login-1'));
      const { result } = mount({ backend: 'codex', account: 'work' });

      await reportSize(result);

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'login-1' }));
      expect(mocks.open).toHaveBeenCalledWith({
        kind: 'login',
        backend: 'codex',
        account: 'work',
        remote: false,
        ...SIZE,
      });
    });

    it('opens the login of the CLI itself when no account is named', async () => {
      mocks.open.mockResolvedValue(session('login-1'));
      const { result } = mount({ backend: 'claude' });

      await reportSize(result);

      await waitFor(() => expect(mocks.open).toHaveBeenCalled());
      expect(mocks.open.mock.calls[0][0].account).toBeUndefined();
    });

    it('asks for a login that works from another machine when the browser is on one', async () => {
      mocks.remote.mockReturnValue(true);
      mocks.open.mockResolvedValue(session('login-1'));
      const { result } = mount();

      await reportSize(result);

      await waitFor(() => expect(mocks.open).toHaveBeenCalled());
      expect(mocks.open.mock.calls[0][0].remote).toBe(true);
    });

    it('opens one terminal however often the size is reported while it opens', async () => {
      const opened = deferred<TerminalSession>();
      mocks.open.mockReturnValue(opened.promise);
      const { result } = mount();

      await reportSize(result);
      await reportSize(result);
      await act(async () => opened.resolve(session('login-1')));

      expect(mocks.open).toHaveBeenCalledTimes(1);
    });

    it.each([
      [403, 'unavailable'],
      [409, 'notInstalled'],
      [429, 'limit'],
      [500, 'failed'],
    ] as const)('says why it could not open (%i)', async (status, failure) => {
      mocks.open.mockRejectedValue(new ApiError('no', status));
      const { result } = mount();

      await reportSize(result);

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'failed', failure }));
    });
  });

  describe('leaving', () => {
    it('ends the login terminal when the view is left, so a login CLI never waits for a code nobody will type', async () => {
      mocks.open.mockResolvedValue(session('login-1'));
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));

      unmount();

      expect(mocks.end).toHaveBeenCalledWith('login-1');
    });

    it('does not mind failing to end it', async () => {
      mocks.open.mockResolvedValue(session('login-1'));
      mocks.end.mockRejectedValue(new Error('already gone'));
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));

      expect(() => unmount()).not.toThrow();
    });

    it('ends nothing when it never opened one', () => {
      const { unmount } = mount();

      unmount();

      expect(mocks.end).not.toHaveBeenCalled();
    });

    it('ends a terminal that was still opening when the view was left, once it exists', async () => {
      const opened = deferred<TerminalSession>();
      mocks.open.mockReturnValue(opened.promise);
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(mocks.open).toHaveBeenCalled());

      unmount();
      expect(mocks.end).not.toHaveBeenCalled();
      await act(async () => opened.resolve(session('orphan')));

      expect(mocks.end).toHaveBeenCalledWith('orphan');
    });

    it('does not report a failure to a view that was left', async () => {
      const opened = deferred<TerminalSession>();
      mocks.open.mockReturnValue(opened.promise);
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(mocks.open).toHaveBeenCalled());

      unmount();
      await act(async () => opened.reject(new ApiError('late', 500)));

      expect(result.current.model).toEqual({ phase: 'opening' });
    });
  });

  describe('restart', () => {
    it('ends the current terminal and opens a fresh one', async () => {
      mocks.open.mockResolvedValueOnce(session('first')).mockResolvedValueOnce(session('second'));
      const { result } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'first' }));

      act(() => result.current.restart());

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'second' }));
      expect(mocks.end).toHaveBeenCalledWith('first');
      expect(mocks.end).toHaveBeenCalledTimes(1);
    });

    it('opens again after a failure, with nothing to end', async () => {
      mocks.open.mockRejectedValueOnce(new ApiError('busy', 500)).mockResolvedValueOnce(session('fresh'));
      const { result } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('failed'));

      act(() => result.current.restart());

      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'fresh' }));
      expect(mocks.end).not.toHaveBeenCalled();
    });

    it('does not end the old terminal a second time when the view is left before the fresh one opened', async () => {
      const second = deferred<TerminalSession>();
      mocks.open.mockResolvedValueOnce(session('first')).mockReturnValueOnce(second.promise);
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));
      act(() => result.current.restart());
      await waitFor(() => expect(mocks.open).toHaveBeenCalledTimes(2));

      unmount();

      expect(mocks.end.mock.calls.map(([id]) => id)).toEqual(['first']);
    });

    it('ends the restarted terminal as well when the view is left afterwards', async () => {
      mocks.open.mockResolvedValueOnce(session('first')).mockResolvedValueOnce(session('second'));
      const { result, unmount } = mount();
      await reportSize(result);
      await waitFor(() => expect(result.current.model.phase).toBe('attached'));
      act(() => result.current.restart());
      await waitFor(() => expect(result.current.model).toEqual({ phase: 'attached', sessionId: 'second' }));

      unmount();

      expect(mocks.end.mock.calls.map(([id]) => id)).toEqual(['first', 'second']);
    });
  });
});
