'use client';

/**
 * [INPUT]
 * - @/hooks/terminal/useTerminalConnection::TerminalConnectionState (POS: where the attachment stands)
 * - @/lib/utils/classnameUtils::cn
 * - useTranslations from next-intl (namespace: 'terminal')
 *
 * [OUTPUT]
 * - TerminalStatusBanner: A pill over the terminal that says what the attachment is doing, once it is not simply live
 *
 * [POS]
 * The terminal view's one voice for connection trouble and the end of the process, in the user's language. It floats over
 * the screen instead of taking a row from it, and lets clicks through everywhere but its own button.
 */

import { Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import { cn } from '@/lib/utils/classnameUtils';

interface TerminalStatusBannerProps {
  state: TerminalConnectionState;
  onRetry: () => void;
}

export function TerminalStatusBanner({ state, onRetry }: TerminalStatusBannerProps) {
  const t = useTranslations('terminal');

  let message: string;
  let busy = false;
  let retry = false;
  switch (state.phase) {
    case 'idle':
    case 'live':
      return null;
    case 'connecting':
      message = t('connecting');
      busy = true;
      break;
    case 'reconnecting':
      message = t('reconnecting');
      busy = true;
      break;
    case 'ended':
      message =
        state.exitCode === null || state.exitCode === 0 ? t('exited') : t('exitedWithCode', { code: state.exitCode });
      break;
    case 'closed':
      switch (state.reason) {
        case 'notFound':
          message = t('notFound');
          break;
        case 'unavailable':
          message = t('unavailable');
          break;
        case 'invalid':
          message = t('invalid');
          break;
        case 'lost':
          message = t('lost');
          retry = true;
          break;
      }
      break;
  }

  return (
    <div className="pointer-events-none absolute inset-x-0 top-3 flex justify-center px-3">
      <output
        className={cn(
          'pointer-events-auto flex max-w-full items-center gap-2 rounded-full border border-border bg-popover/90 py-1.5 pl-3.5 text-xs text-popover-foreground backdrop-blur-md',
          retry ? 'pr-1.5' : 'pr-3.5',
        )}
      >
        {busy && <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" aria-hidden="true" />}
        <span className="min-w-0 truncate">{message}</span>
        {retry && (
          <button
            type="button"
            onClick={onRetry}
            className="shrink-0 rounded-full bg-primary px-3 py-1 font-medium text-primary-foreground transition-colors hover:bg-primary/90"
          >
            {t('retry')}
          </button>
        )}
      </output>
    </div>
  );
}
