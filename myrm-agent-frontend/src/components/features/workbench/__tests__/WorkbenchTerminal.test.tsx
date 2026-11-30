/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { TerminalAvailabilityState } from '@/hooks/terminal/useTerminalAvailability';

const mocks = vi.hoisted(() => ({
  availability: { status: 'loading' } as TerminalAvailabilityState,
  asked: vi.fn(),
}));

vi.mock('@/hooks/terminal/useTerminalAvailability', () => ({
  useTerminalAvailability: (...args: unknown[]) => {
    mocks.asked(...args);
    return mocks.availability;
  },
}));
vi.mock('../tabs/ShellTerminalPanel', () => ({
  ShellTerminalPanel: ({ chatId }: { chatId: string }) => <div data-testid="shell-panel">Shell of {chatId}</div>,
}));
vi.mock('../tabs/CommandConsole', () => ({
  CommandConsole: ({ chatId }: { chatId: string }) => <div data-testid="command-console">Console of {chatId}</div>,
}));

import { WorkbenchTerminal } from '../tabs/WorkbenchTerminal';

const show = (availability: TerminalAvailabilityState) => {
  mocks.availability = availability;
  return render(<WorkbenchTerminal chatId="chat-9" />);
};

describe('WorkbenchTerminal', () => {
  beforeEach(() => {
    mocks.asked.mockClear();
  });

  it('shows a spinner until the server says what it offers, rather than the wrong panel', () => {
    show({ status: 'loading' });

    expect(screen.getByRole('status', { name: 'starting' })).toBeInTheDocument();
    expect(screen.queryByTestId('shell-panel')).not.toBeInTheDocument();
    expect(screen.queryByTestId('command-console')).not.toBeInTheDocument();
  });

  it('shows the real terminal of the chat where one is offered', () => {
    show({ status: 'available' });

    expect(screen.getByTestId('shell-panel')).toHaveTextContent('Shell of chat-9');
    expect(screen.queryByTestId('command-console')).not.toBeInTheDocument();
  });

  it.each([['deployment'], ['remote'], ['host'], ['unknown']] as const)(
    'shows the command console of the chat where no terminal is offered (%s)',
    (reason) => {
      show({ status: 'unavailable', reason });

      expect(screen.getByTestId('command-console')).toHaveTextContent('Console of chat-9');
      expect(screen.queryByTestId('shell-panel')).not.toBeInTheDocument();
    },
  );

  it('asks what is offered as soon as it is shown, not only when a dialog is open', () => {
    show({ status: 'available' });

    expect(mocks.asked).toHaveBeenCalledWith();
  });
});
