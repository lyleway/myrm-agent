/** @vitest-environment jsdom */
import { Activity, type ReactNode } from 'react';
import { act, render, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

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
  isBrowserRemoteFromServer: () => false,
}));

import { useLoginTerminalSession, type LoginTerminal } from '../useLoginTerminalSession';
import { useShellTerminalSession, type ShellTerminal } from '../useShellTerminalSession';

const SIZE = { columns: 100, rows: 30 };

const session = (id: string): TerminalSession => ({
  id,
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

/**
 * Hiding a subtree with `Activity` runs the cleanup of its effects, showing it runs the effects again, with the state kept:
 * the effects run twice for one opening, which the session hooks must not turn into two terminals.
 */
function inActivity(content: (mode: 'visible' | 'hidden') => ReactNode) {
  const view = render(<Activity mode="visible">{content('visible')}</Activity>);
  return {
    hide: () => view.rerender(<Activity mode="hidden">{content('hidden')}</Activity>),
    show: () => view.rerender(<Activity mode="visible">{content('visible')}</Activity>),
  };
}

describe('the session hooks when their effects run again while a terminal is being opened', () => {
  beforeEach(() => {
    mocks.list.mockReset();
    mocks.open.mockReset();
    mocks.end.mockReset();
    mocks.list.mockResolvedValue([]);
    mocks.end.mockResolvedValue(undefined);
  });

  it('opens one shell, and shows it once it is open', async () => {
    const opened = deferred<TerminalSession>();
    mocks.open.mockReturnValue(opened.promise);
    let latest!: ShellTerminal;
    const Probe = () => {
      latest = useShellTerminalSession('chat-1');
      return null;
    };
    const { hide, show } = inActivity(() => <Probe />);
    await waitFor(() => expect(latest.model.phase).toBe('opening'));
    act(() => latest.reportSize(SIZE));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledTimes(1));

    hide();
    show();
    await act(async () => opened.resolve(session('fresh')));

    expect(mocks.open).toHaveBeenCalledTimes(1);
    expect(latest.model).toEqual({ phase: 'attached', sessionId: 'fresh' });
  });

  it('does not act on what it found while its effects were stopped, and finds again when they run again', async () => {
    const found = deferred<TerminalSession[]>();
    mocks.list.mockReturnValueOnce(found.promise);
    let latest!: ShellTerminal;
    const Probe = () => {
      latest = useShellTerminalSession('chat-1');
      return null;
    };
    const { hide, show } = inActivity(() => <Probe />);
    expect(mocks.list).toHaveBeenCalledTimes(1);

    hide();
    await act(async () => found.resolve([session('running')]));
    expect(latest.model).toEqual({ phase: 'looking' });
    mocks.list.mockResolvedValueOnce([session('running')]);
    show();

    await waitFor(() => expect(latest.model).toEqual({ phase: 'attached', sessionId: 'running' }));
    expect(mocks.list).toHaveBeenCalledTimes(2);
  });

  it('opens one login terminal, and shows it once it is open', async () => {
    const opened = deferred<TerminalSession>();
    mocks.open.mockReturnValue(opened.promise);
    let latest!: LoginTerminal;
    const Probe = () => {
      latest = useLoginTerminalSession({ backend: 'claude' });
      return null;
    };
    const { hide, show } = inActivity(() => <Probe />);
    act(() => latest.reportSize(SIZE));
    await waitFor(() => expect(mocks.open).toHaveBeenCalledTimes(1));

    hide();
    show();
    await act(async () => opened.resolve({ ...session('login-1'), kind: 'login' }));

    expect(mocks.open).toHaveBeenCalledTimes(1);
    expect(latest.model).toEqual({ phase: 'attached', sessionId: 'login-1' });
  });
});
