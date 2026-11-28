/** @vitest-environment jsdom */
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ShellTerminalModel } from '@/hooks/terminal/useShellTerminalSession';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import { resetTerminalViewStub, terminalViewStub } from '@/test-utils/terminalViewStub';
import { deferred } from '@/test-utils/deferred';
import useChatStore from '@/store/useChatStore';

const mocks = vi.hoisted(() => ({
  model: { phase: 'looking' } as ShellTerminalModel,
  reportSize: vi.fn(),
  start: vi.fn(),
  end: vi.fn<() => Promise<boolean>>(),
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
}));

vi.mock('sonner', () => ({ toast: mocks.toast }));
vi.mock('@/components/features/terminal/LazyTerminalView', async () => ({
  LazyTerminalView: (await import('@/test-utils/terminalViewStub')).StubTerminalView,
}));
vi.mock('@/hooks/terminal/useShellTerminalSession', () => ({
  useShellTerminalSession: () => ({
    model: mocks.model,
    reportSize: mocks.reportSize,
    start: mocks.start,
    end: mocks.end,
  }),
}));

import { ShellTerminalPanel } from '../tabs/ShellTerminalPanel';

const show = (model: ShellTerminalModel) => {
  mocks.model = model;
  return render(<ShellTerminalPanel chatId="chat-1" />);
};
const viewReports = (state: TerminalConnectionState) => act(() => terminalViewStub.props?.onStateChange?.(state));
const button = (name: string) => screen.queryByRole('button', { name });

describe('ShellTerminalPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetTerminalViewStub();
    mocks.end.mockResolvedValue(true);
    useChatStore.setState({ inputMessage: '' });
  });

  describe('the screen', () => {
    it.each([['looking'], ['opening']] as const)('is busy starting while %s, with no session on the view', (phase) => {
      show({ phase });

      expect(screen.getByText('starting')).toBeInTheDocument();
      expect(terminalViewStub.props?.sessionId).toBeNull();
      expect(button('endAction')).not.toBeInTheDocument();
      expect(button('insertAction')).not.toBeInTheDocument();
    });

    it('hands the view to the shell it found, and the view takes the focus', () => {
      show({ phase: 'attached', sessionId: 's1' });

      expect(screen.getByTestId('terminal-view')).toHaveAttribute('data-session', 's1');
      expect(terminalViewStub.props?.focusOnMount).toBe(true);
      expect(screen.queryByText('starting')).not.toBeInTheDocument();
    });

    it('passes the size of the view on, since a shell is opened to fit it', () => {
      show({ phase: 'looking' });

      terminalViewStub.props?.onSize?.({ columns: 90, rows: 28 });

      expect(mocks.reportSize).toHaveBeenCalledWith({ columns: 90, rows: 28 });
    });

    it('says nothing is running, and starts a terminal on request', async () => {
      show({ phase: 'empty' });

      expect(screen.getByText('emptyTitle')).toBeInTheDocument();
      expect(screen.getByText('emptyHint')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'startAction' }));

      expect(mocks.start).toHaveBeenCalledTimes(1);
    });

    it.each([
      ['unavailable', 'unavailable'],
      ['workspaceMissing', 'workspaceMissing'],
      ['limit', 'limitReached'],
      ['notInstalled', 'notInstalled'],
      ['failed', 'startFailed'],
    ] as const)(
      'says in words why a terminal could not start (%s), and offers to try again',
      async (failure, words) => {
        show({ phase: 'failed', failure });

        expect(screen.getByText(words)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'retry' }));

        expect(mocks.start).toHaveBeenCalledTimes(1);
      },
    );
  });

  describe('ending it', () => {
    it('ends the shell on request, and says nothing when that worked', async () => {
      show({ phase: 'attached', sessionId: 's1' });

      await userEvent.click(screen.getByRole('button', { name: 'endAction' }));

      expect(mocks.end).toHaveBeenCalledTimes(1);
      expect(mocks.toast.error).not.toHaveBeenCalled();
    });

    it('says so when the shell could not be ended', async () => {
      mocks.end.mockResolvedValue(false);
      show({ phase: 'attached', sessionId: 's1' });

      await userEvent.click(screen.getByRole('button', { name: 'endAction' }));

      expect(mocks.toast.error).toHaveBeenCalledWith('endFailed');
    });

    it('cannot be asked twice while the server is ending the shell', async () => {
      const ending = deferred<boolean>();
      mocks.end.mockReturnValue(ending.promise);
      show({ phase: 'attached', sessionId: 's1' });

      await userEvent.click(screen.getByRole('button', { name: 'endAction' }));
      expect(button('endAction')).toBeDisabled();
      await act(async () => ending.resolve(true));

      expect(button('endAction')).toBeEnabled();
      expect(mocks.end).toHaveBeenCalledTimes(1);
    });
  });

  describe('when the shell is over', () => {
    it.each<[string, TerminalConnectionState]>([
      ['the process ended', { phase: 'ended', exitCode: 0 }],
      ['the server no longer has it', { phase: 'closed', reason: 'notFound' }],
    ])(
      'puts a new terminal one press away once %s, in place of the controls of a running one',
      async (_name, state) => {
        show({ phase: 'attached', sessionId: 's1' });

        viewReports(state);

        expect(button('endAction')).not.toBeInTheDocument();
        expect(button('insertAction')).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'newAction' }));
        expect(mocks.start).toHaveBeenCalledTimes(1);
      },
    );

    it.each<[string, TerminalConnectionState]>([
      ['it is reconnecting', { phase: 'reconnecting', attempt: 2 }],
      ['the retries ran out', { phase: 'closed', reason: 'lost' }],
      ['the connection is not offered a terminal', { phase: 'closed', reason: 'unavailable' }],
    ])('keeps the controls of a running shell while %s', (_name, state) => {
      show({ phase: 'attached', sessionId: 's1' });

      viewReports(state);

      expect(button('endAction')).toBeInTheDocument();
      expect(button('newAction')).not.toBeInTheDocument();
    });

    it('offers no new terminal when no shell is shown at all', () => {
      show({ phase: 'empty' });

      viewReports({ phase: 'ended', exitCode: 0 });

      expect(button('newAction')).not.toBeInTheDocument();
    });
  });

  describe('inserting a selection into the chat', () => {
    it('adds the selected text, fenced, after what the person already typed', async () => {
      useChatStore.setState({ inputMessage: 'why does this fail?' });
      terminalViewStub.selection = '';
      show({ phase: 'attached', sessionId: 's1' });
      terminalViewStub.selection = 'error: not found\n';

      await userEvent.click(screen.getByRole('button', { name: 'insertAction' }));

      expect(useChatStore.getState().inputMessage).toBe('why does this fail?\n\n```\nerror: not found\n```\n');
      expect(mocks.toast.success).toHaveBeenCalledWith('inserted');
    });

    it.each([[''], ['   \n ']])('asks for a selection first when there is none (%j)', async (selection) => {
      useChatStore.setState({ inputMessage: 'unchanged' });
      show({ phase: 'attached', sessionId: 's1' });
      terminalViewStub.selection = selection;

      await userEvent.click(screen.getByRole('button', { name: 'insertAction' }));

      expect(mocks.toast.info).toHaveBeenCalledWith('nothingSelected');
      expect(useChatStore.getState().inputMessage).toBe('unchanged');
      expect(mocks.toast.success).not.toHaveBeenCalled();
    });
  });
});
