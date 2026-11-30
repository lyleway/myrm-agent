/** @vitest-environment jsdom */
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useEffect } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { TerminalAvailabilityState } from '@/hooks/terminal/useTerminalAvailability';
import type { ExternalAgentAuthStatus, ExternalAgentTerminalLogin } from '@/services/external-agents';

const stableT = (key: string, values?: Record<string, string>) =>
  values ? `${key}:${Object.values(values).join('/')}` : key;

const mocks = vi.hoisted(() => ({
  terminalLogin: vi.fn(),
  availability: { status: 'available' } as TerminalAvailabilityState,
  availabilityAsked: vi.fn(),
  terminalMounts: vi.fn(),
  terminalUnmounts: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('sonner', () => ({ toast: mocks.toast }));
vi.mock('@/lib/utils/clipboardUtils', () => ({ writeToClipboard: vi.fn() }));
vi.mock('@/services/external-agents', () => ({ getExternalAgentTerminalLogin: mocks.terminalLogin }));
vi.mock('@/services/terminal', () => ({ isBrowserRemoteFromServer: () => false }));
vi.mock('@/hooks/terminal/useTerminalAvailability', () => ({
  useTerminalAvailability: (enabled: boolean) => {
    mocks.availabilityAsked(enabled);
    return mocks.availability;
  },
}));
// The terminal inside the dialog is tested on its own (ExternalAgentLoginTerminal.test.tsx); here it is a marker that
// shows what the dialog hands it and lets the test end its program.
vi.mock('../ExternalAgentLoginTerminal', () => ({
  default: function LoginTerminalMarker({
    backend,
    account,
    onExit,
  }: {
    backend: string;
    account?: string;
    onExit: () => void;
  }) {
    useEffect(() => {
      mocks.terminalMounts();
      return () => mocks.terminalUnmounts();
    }, []);
    return (
      <div data-testid="login-terminal" data-backend={backend} data-account={account ?? ''}>
        <button type="button" onClick={onExit}>
          program ends
        </button>
      </div>
    );
  },
}));

import ExternalAgentTerminalLoginDialog from '../ExternalAgentTerminalLoginDialog';
import { agentRow } from './knownAgents';

const RECHECK_MS = 4000;
const CLOSE_MS = 1500;

const status = (): ExternalAgentAuthStatus => agentRow('claude', { path: '/usr/local/bin/claude', version: '2.1.0' });

const answer = (overrides: Partial<ExternalAgentTerminalLogin> = {}): ExternalAgentTerminalLogin => ({
  backend: 'claude',
  account: null,
  authenticated: false,
  authStatus: 'not_authenticated',
  defaultShell: 'posix',
  commands: { posix: 'posix-command', powershell: 'powershell-command' },
  ...overrides,
});

const renderDialog = (overrides: Partial<React.ComponentProps<typeof ExternalAgentTerminalLoginDialog>> = {}) => {
  const props = { open: true, onOpenChange: vi.fn(), status: status(), onChanged: vi.fn(), ...overrides };
  const view = render(<ExternalAgentTerminalLoginDialog {...props} />);
  return {
    ...props,
    rerender: (next: Partial<typeof props>) => view.rerender(<ExternalAgentTerminalLoginDialog {...props} {...next} />),
  };
};

const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

describe('ExternalAgentTerminalLoginDialog with a terminal offered', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mocks.terminalLogin.mockReset();
    mocks.terminalLogin.mockResolvedValue(answer());
    mocks.availability = { status: 'available' };
    mocks.availabilityAsked.mockClear();
    mocks.terminalMounts.mockClear();
    mocks.terminalUnmounts.mockClear();
    mocks.toast.success.mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  describe('which login it shows', () => {
    it('runs the login in a terminal inside the dialog, for the agent and the account, instead of showing a command', async () => {
      renderDialog({ account: 'work' });

      const terminal = await screen.findByTestId('login-terminal');

      expect(terminal).toHaveAttribute('data-backend', 'claude');
      expect(terminal).toHaveAttribute('data-account', 'work');
      expect(screen.queryByText('posix-command')).not.toBeInTheDocument();
      expect(screen.getByText('terminalLoginInAppHint:claude')).toBeInTheDocument();
    });

    it('gives a login for another account a terminal of its own, ending the old one', async () => {
      const { rerender } = renderDialog({ account: 'work' });
      await screen.findByTestId('login-terminal');

      rerender({ account: 'home' });

      expect(await screen.findByTestId('login-terminal')).toHaveAttribute('data-account', 'home');
      expect(mocks.terminalUnmounts).toHaveBeenCalledTimes(1);
      expect(mocks.terminalMounts).toHaveBeenCalledTimes(2);
    });

    it('asks whether a terminal is offered only while it is open', () => {
      const { rerender } = renderDialog({ open: false });
      expect(mocks.availabilityAsked).toHaveBeenLastCalledWith(false);

      rerender({ open: true });

      expect(mocks.availabilityAsked).toHaveBeenLastCalledWith(true);
    });

    it('shows neither the terminal nor the command, only that it is preparing, until it knows what is offered', async () => {
      mocks.availability = { status: 'loading' };
      renderDialog();
      await screen.findByText('terminalLoginPreparing');

      await advance(RECHECK_MS);

      expect(screen.queryByTestId('login-terminal')).not.toBeInTheDocument();
      expect(screen.queryByText('posix-command')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'terminalLoginOwnTerminal' })).not.toBeInTheDocument();
    });

    it('asks the CLI who is logged in meanwhile, so a login made in the terminal is noticed', async () => {
      renderDialog({ account: 'work' });
      await screen.findByTestId('login-terminal');

      expect(mocks.terminalLogin).toHaveBeenCalledWith('claude', 'work', false);
      expect(screen.getByText('terminalLoginWaiting')).toBeInTheDocument();
    });

    it('reports the login and closes once the CLI says it is made, as with a terminal of the user own', async () => {
      mocks.terminalLogin.mockResolvedValueOnce(answer()).mockResolvedValue(answer({ authenticated: true }));
      const { onChanged, onOpenChange } = renderDialog();
      await screen.findByTestId('login-terminal');

      await advance(RECHECK_MS);
      expect(mocks.toast.success).toHaveBeenCalledWith('loginSuccess');
      expect(onChanged).toHaveBeenCalledTimes(1);

      await advance(CLOSE_MS);
      expect(onOpenChange).toHaveBeenCalledWith(false);
    });
  });

  describe('when the program in the terminal ends', () => {
    it('asks at once what it left behind, rather than at the next round', async () => {
      renderDialog();
      await screen.findByTestId('login-terminal');
      expect(mocks.terminalLogin).toHaveBeenCalledTimes(1);

      await userEvent.click(screen.getByRole('button', { name: 'program ends' }));

      await vi.waitFor(() => expect(mocks.terminalLogin).toHaveBeenCalledTimes(2));
    });

    it('shows that the check is under way, as when the user asked for it', async () => {
      renderDialog();
      await screen.findByTestId('login-terminal');
      mocks.terminalLogin.mockReturnValueOnce(new Promise(() => undefined));

      await userEvent.click(screen.getByRole('button', { name: 'program ends' }));

      expect(await screen.findByRole('button', { name: 'terminalLoginCheck' })).toBeDisabled();
    });
  });

  describe('a terminal of the user own', () => {
    it('shows the command instead of the terminal when the user prefers their own, and ends the terminal in the dialog', async () => {
      renderDialog();
      await screen.findByTestId('login-terminal');

      await userEvent.click(screen.getByRole('button', { name: 'terminalLoginOwnTerminal' }));

      expect(await screen.findByText('posix-command')).toBeInTheDocument();
      expect(screen.queryByTestId('login-terminal')).not.toBeInTheDocument();
      expect(mocks.terminalUnmounts).toHaveBeenCalledTimes(1);
      expect(screen.getByText('terminalLoginHint:claude')).toBeInTheDocument();
    });

    it('goes back to the terminal in the dialog on request, with a fresh one', async () => {
      renderDialog();
      await screen.findByTestId('login-terminal');
      await userEvent.click(screen.getByRole('button', { name: 'terminalLoginOwnTerminal' }));
      await screen.findByText('posix-command');

      await userEvent.click(screen.getByRole('button', { name: 'terminalLoginInApp' }));

      expect(await screen.findByTestId('login-terminal')).toBeInTheDocument();
      expect(mocks.terminalMounts).toHaveBeenCalledTimes(2);
      expect(screen.queryByText('posix-command')).not.toBeInTheDocument();
    });

    it('starts from the terminal in the dialog again when the dialog is opened anew', async () => {
      const { rerender } = renderDialog();
      await screen.findByTestId('login-terminal');
      await userEvent.click(screen.getByRole('button', { name: 'terminalLoginOwnTerminal' }));
      await screen.findByText('posix-command');

      rerender({ open: false });
      rerender({ open: true });

      expect(await screen.findByTestId('login-terminal')).toBeInTheDocument();
    });
  });

  describe('closing', () => {
    it('ends the terminal when the dialog is closed', async () => {
      const { rerender } = renderDialog();
      await screen.findByTestId('login-terminal');

      rerender({ open: false });

      expect(screen.queryByTestId('login-terminal')).not.toBeInTheDocument();
      expect(mocks.terminalUnmounts).toHaveBeenCalledTimes(1);
    });

    it('closes by its own button', async () => {
      const { onOpenChange } = renderDialog();
      await screen.findByTestId('login-terminal');

      await userEvent.click(screen.getByRole('button', { name: 'loginClose' }));

      expect(onOpenChange).toHaveBeenCalledWith(false);
    });

    it('leaves Escape to the program in the terminal instead of closing the dialog', async () => {
      const { onOpenChange } = renderDialog();
      await screen.findByTestId('login-terminal');

      await userEvent.keyboard('{Escape}');

      expect(onOpenChange).not.toHaveBeenCalled();
      expect(screen.getByTestId('login-terminal')).toBeInTheDocument();
    });

    it('lets Escape close the dialog where there is no terminal to give it to', async () => {
      mocks.availability = { status: 'unavailable', reason: 'remote' };
      const { onOpenChange } = renderDialog();
      await screen.findByText('posix-command');

      await userEvent.keyboard('{Escape}');

      expect(onOpenChange).toHaveBeenCalledWith(false);
    });

    it('lets Escape close the dialog again once the user chose a terminal of their own', async () => {
      const { onOpenChange } = renderDialog();
      await screen.findByTestId('login-terminal');
      await userEvent.click(screen.getByRole('button', { name: 'terminalLoginOwnTerminal' }));
      await screen.findByText('posix-command');

      await userEvent.keyboard('{Escape}');

      expect(onOpenChange).toHaveBeenCalledWith(false);
    });
  });
});
