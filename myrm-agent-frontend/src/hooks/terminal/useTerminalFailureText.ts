'use client';

/**
 * [INPUT]
 * - @/services/terminal::TerminalRequestFailure (type only)
 * - useTranslations from next-intl (namespace: 'terminal')
 *
 * [OUTPUT]
 * - useTerminalFailureText: The sentence, in the user's language, for why a terminal could not be opened
 *
 * [POS]
 * One wording of terminal failures for every screen that opens terminals. The server's own message is never shown: it is
 * English and meant for logs, so a failure is told by its kind.
 */

import { useTranslations } from 'next-intl';
import type { TerminalRequestFailure } from '@/services/terminal';

export function useTerminalFailureText(): (failure: TerminalRequestFailure) => string {
  const t = useTranslations('terminal');
  return (failure) => {
    switch (failure) {
      case 'unavailable':
        return t('unavailable');
      case 'workspaceMissing':
        return t('workspaceMissing');
      case 'limit':
        return t('limitReached');
      case 'notInstalled':
        return t('notInstalled');
      default:
        return t('startFailed');
    }
  };
}
