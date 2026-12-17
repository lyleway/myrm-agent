/** @vitest-environment jsdom */
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { LoginTerminalModel } from '@/hooks/terminal/useLoginTerminalSession';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import { resetTerminalViewStub, terminalViewStub } from '@/test-utils/terminalViewStub';

const mocks = vi.hoisted(() => ({
  model: { phase: 'opening' } as LoginTerminalModel,
  reportSize: vi.fn(),
  restart: vi.fn(),
  target: vi.fn(),
}));

vi.mock('@/components/features/terminal/LazyTerminalView', async () => ({
  LazyTerminalView: (await import('@/test-utils/terminalViewStub')).StubTerminalView,
}));
vi.mock('@/hooks/terminal/useLoginTerminalSession', () => ({
  useLoginTerminalSession: (target: unknown) => {
    mocks.target(target);
    return { model: mocks.model, reportSize: mocks.reportSize, restart: mocks.restart };
  },
}));

import ExternalAgentLoginTerminal from '../ExternalAgentLoginTerminal';

const show = (model: LoginTerminalModel, props: { account?: string; onExit?: () => void } = {}) => {
  mocks.model = model;
  const onExit = props.onExit ?? vi.fn();
  const view = render(<ExternalAgentLoginTerminal backend="claude" account={props.account} onExit={onExit} />);
  return { onExit, view };
};
const viewReports = (state: TerminalConnectionState) => act(() => terminalViewStub.props?.onStateChange?.(state));

describe('ExternalAgentLoginTerminal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetTerminalViewStub();
  });

  it('opens the login of the agent and account it was given', () => {
    show({ phase: 'opening' }, { account: 'work' });

    expect(mocks.target).toHaveBeenCalledWith({ backend: 'claude', account: 'work' });
  });

  it('is busy starting while the terminal opens, with no session on the view, and passes the size on', () => {
    show({ phase: 'opening' });

    expect(screen.getByText('starting')).toBeInTheDocument();
    expect(terminalViewStub.props?.sessionId).toBeNull();
    terminalViewStub.props?.onSize?.({ columns: 90, rows: 20 });
    expect(mocks.reportSize).toHaveBeenCalledWith({ columns: 90, rows: 20 });
  });

  it('hands the view the terminal once it is open, and the view takes the focus for the person to type', () => {
    show({ phase: 'attached', sessionId: 'login-1' });

    expect(screen.getByTestId('terminal-view')).toHaveAttribute('data-session', 'login-1');
    expect(terminalViewStub.props?.focusOnMount).toBe(true);
    expect(screen.queryByText('starting')).not.toBeInTheDocument();
  });

  it.each([
    ['unavailable', 'unavailable'],
    ['workspaceMissing', 'workspaceMissing'],
    ['limit', 'limitReached'],
    ['notInstalled', 'notInstalled'],
    ['failed', 'startFailed'],
  ] as const)('says in words why the terminal could not open (%s), and offers to try again', async (failure, words) => {
    show({ phase: 'failed', failure });

    expect(screen.getByText(words)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'retry' }));

    expect(mocks.restart).toHaveBeenCalledTimes(1);
  });

  describe('when the program ends', () => {
    it('tells its parent, so it can ask what the login left behind, and offers to start the login again', async () => {
      const { onExit } = show({ phase: 'attached', sessionId: 'login-1' });
      expect(screen.queryByRole('button', { name: 'terminalLoginRestart' })).not.toBeInTheDocument();

      viewReports({ phase: 'ended', exitCode: 0 });

      expect(onExit).toHaveBeenCalledTimes(1);
      await userEvent.click(screen.getByRole('button', { name: 'terminalLoginRestart' }));
      expect(mocks.restart).toHaveBeenCalledTimes(1);
    });

    it('offers to start again, without calling it an end, when the server no longer has the terminal', () => {
      const { onExit } = show({ phase: 'attached', sessionId: 'login-1' });

      viewReports({ phase: 'closed', reason: 'notFound' });

      expect(screen.getByRole('button', { name: 'terminalLoginRestart' })).toBeInTheDocument();
      expect(onExit).not.toHaveBeenCalled();
    });

    it.each<[string, TerminalConnectionState]>([
      ['connecting', { phase: 'connecting' }],
      ['live', { phase: 'live' }],
      ['reconnecting', { phase: 'reconnecting', attempt: 1 }],
      ['lost for good', { phase: 'closed', reason: 'lost' }],
    ])('does not tell its parent, nor offer to start again, while the terminal is %s', (_name, state) => {
      const { onExit } = show({ phase: 'attached', sessionId: 'login-1' });

      viewReports(state);

      expect(onExit).not.toHaveBeenCalled();
      expect(screen.queryByRole('button', { name: 'terminalLoginRestart' })).not.toBeInTheDocument();
    });

    it('offers no restart when there is no terminal to have ended', () => {
      show({ phase: 'opening' });

      viewReports({ phase: 'ended', exitCode: 0 });

      expect(screen.queryByRole('button', { name: 'terminalLoginRestart' })).not.toBeInTheDocument();
    });

    it('says the login command finished when it exits with 0', () => {
      show({ phase: 'attached', sessionId: 'login-1' });

      viewReports({ phase: 'ended', exitCode: 0 });

      expect(screen.getByText('terminalLoginEndedOk')).toBeInTheDocument();
      expect(screen.queryByText('terminalLoginEndedFailed')).not.toBeInTheDocument();
    });

    it('says the login command did not finish normally when it exits otherwise, and advises a delegated task', () => {
      show({ phase: 'attached', sessionId: 'login-1' });

      viewReports({ phase: 'ended', exitCode: 1 });

      expect(screen.getByText('terminalLoginEndedFailed')).toBeInTheDocument();
      expect(screen.getByText('terminalLoginEndedAdvice')).toBeInTheDocument();
      expect(screen.queryByText('terminalLoginEndedOk')).not.toBeInTheDocument();
    });

    it('says nothing about an exit while the program is still running', () => {
      show({ phase: 'attached', sessionId: 'login-1' });

      viewReports({ phase: 'live' });

      expect(screen.queryByText('terminalLoginEndedOk')).not.toBeInTheDocument();
      expect(screen.queryByText('terminalLoginEndedFailed')).not.toBeInTheDocument();
    });

    it('calls the latest callback of its parent, without starting over when the parent renders again', () => {
      const first = vi.fn();
      const second = vi.fn();
      const { view } = show({ phase: 'attached', sessionId: 'login-1' }, { onExit: first });

      view.rerender(<ExternalAgentLoginTerminal backend="claude" onExit={second} />);
      viewReports({ phase: 'ended', exitCode: 1 });

      expect(first).not.toHaveBeenCalled();
      expect(second).toHaveBeenCalledTimes(1);
    });
  });
});
