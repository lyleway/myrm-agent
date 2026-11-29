'use client';

/**
 * [INPUT]
 * - @/services/agentSessionTypes::SessionFailure (type only)
 * - useTranslations from next-intl (namespace: 'chat.import')
 *
 * [OUTPUT]
 * - useSessionFailureText: the sentence, in the user's language, for why a request about saved conversations did not complete
 *
 * [POS]
 * One wording of these failures for every part of the import. The server's own message is never shown: it is English and
 * meant for logs, so a failure is told by its reason.
 */

import { useTranslations } from 'next-intl';
import type { SessionFailure } from '@/services/agentSessionTypes';

export function useSessionFailureText(): (failure: SessionFailure) => string {
  const t = useTranslations('chat.import');
  return (failure) => {
    switch (failure) {
      case 'deployment':
        return t('failures.deployment');
      case 'remote':
        return t('failures.remote');
      case 'agent_not_found':
        return t('failures.agentNotFound');
      case 'session_not_found':
        return t('failures.sessionNotFound');
      case 'folder_required':
        return t('failures.folderRequired');
      case 'invalid_folder':
        return t('failures.invalidFolder');
      case 'invalid_cursor':
        return t('failures.invalidCursor');
      case 'unsupported':
        return t('failures.unsupported');
      case 'in_use_by_task':
        return t('failures.inUseByTask');
      case 'empty':
        return t('failures.empty');
      case 'too_large':
        return t('failures.tooLarge');
      case 'source_unavailable':
        return t('failures.sourceUnavailable');
      default:
        return t('failures.generic');
    }
  };
}
