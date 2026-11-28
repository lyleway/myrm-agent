/** @vitest-environment jsdom */
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import type { MockLocale } from '@/test-utils/realIntl';

const { intl } = vi.hoisted(() => ({ intl: { locale: 'en' as MockLocale } }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

import { TerminalStatusBanner } from '../TerminalStatusBanner';

const show = (state: TerminalConnectionState, onRetry = vi.fn()) => {
  render(<TerminalStatusBanner state={state} onRetry={onRetry} />);
  return onRetry;
};

beforeEach(() => {
  intl.locale = 'en';
});

afterEach(() => {
  cleanup();
});

describe('TerminalStatusBanner', () => {
  it.each<[string, TerminalConnectionState]>([
    ['idle', { phase: 'idle' }],
    ['live', { phase: 'live' }],
  ])('says nothing while the terminal is %s', (_name, state) => {
    show(state);

    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  describe.each<[MockLocale, Record<string, string>]>([
    [
      'en',
      {
        connecting: 'Connecting...',
        reconnecting: 'Connection lost. Reconnecting...',
        ended: 'The process has ended.',
        endedWithCode: 'The process ended with exit code 3.',
        notFound: 'This terminal is no longer running.',
        unavailable: 'Terminals are not available on this connection.',
        invalid: 'The terminal connection was closed unexpectedly.',
        lost: 'Could not reconnect to the terminal.',
        retry: 'Try again',
      },
    ],
    [
      'zh',
      {
        connecting: '正在连接...',
        reconnecting: '连接已断开，正在重新连接...',
        ended: '进程已结束。',
        endedWithCode: '进程已结束，退出码 3。',
        notFound: '该终端已不在运行。',
        unavailable: '当前连接不提供终端。',
        invalid: '终端连接被意外关闭。',
        lost: '无法重新连接到终端。',
        retry: '重试',
      },
    ],
  ])('in %s', (locale, words) => {
    beforeEach(() => {
      intl.locale = locale;
    });

    it('says it is connecting, and that it is reconnecting after a drop', () => {
      show({ phase: 'connecting' });
      expect(screen.getByRole('status')).toHaveTextContent(words.connecting);
      cleanup();

      show({ phase: 'reconnecting', attempt: 2 });
      expect(screen.getByRole('status')).toHaveTextContent(words.reconnecting);
    });

    it('says the process ended, and with which exit code when it did not end cleanly', () => {
      show({ phase: 'ended', exitCode: 3 });
      expect(screen.getByRole('status')).toHaveTextContent(words.endedWithCode);
      cleanup();

      show({ phase: 'ended', exitCode: 0 });
      expect(screen.getByRole('status')).toHaveTextContent(words.ended);
      cleanup();

      show({ phase: 'ended', exitCode: null });
      expect(screen.getByRole('status')).toHaveTextContent(words.ended);
    });

    it.each(['notFound', 'unavailable', 'invalid'] as const)('says why attaching stopped for good: %s', (reason) => {
      show({ phase: 'closed', reason });

      expect(screen.getByRole('status')).toHaveTextContent(words[reason]);
      expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('offers to try again only when the retries merely ran out', async () => {
      const onRetry = show({ phase: 'closed', reason: 'lost' });
      expect(screen.getByRole('status')).toHaveTextContent(words.lost);

      await userEvent.click(screen.getByRole('button', { name: words.retry }));

      expect(onRetry).toHaveBeenCalledTimes(1);
    });
  });

  it('offers no way to retry while it is still trying by itself', () => {
    show({ phase: 'reconnecting', attempt: 1 });

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
