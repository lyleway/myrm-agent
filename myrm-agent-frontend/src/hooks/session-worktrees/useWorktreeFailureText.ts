
/**
 * [INPUT]
 * - @/services/sessionWorktreeTypes::WorktreeFailure (type only)
 * - useTranslations from use-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - useWorktreeFailureText: The sentence, in the user's language, for why a request about the copies did not complete
 *
 * [POS]
 * One wording of these failures for every screen that talks to the copies. The server's own message is never shown: it is
 * English and meant for logs, so a failure is told by its reason.
 */

import { useTranslations } from 'use-intl';
import type { WorktreeFailure } from '@/services/sessionWorktreeTypes';

export function useWorktreeFailureText(): (failure: WorktreeFailure) => string {
  const t = useTranslations('sessionWorktrees');
  return (failure) => {
    switch (failure) {
      case 'chat-busy':
        return t('failures.chatBusy');
      case 'incognito-chat':
        return t('failures.incognito');
      case 'directory-missing':
        return t('failures.directoryMissing');
      case 'unreadable':
        return t('failures.unreadable');
      case 'chat-not-found':
      case 'worktree-not-found':
        return t('failures.gone');
      case 'undelivered-work':
        return t('failures.undeliveredWork');
      case 'remove-failed':
        return t('failures.removeFailed');
      case 'fork-not-isolated':
        return t('failures.forkNotIsolated');
      case 'empty-message':
        return t('failures.emptyMessage');
      case 'nothing-to-commit':
        return t('failures.nothingToCommit');
      case 'detached-head':
      case 'invalid-branch':
        return t('failures.noBranch');
      case 'unfinished-operation':
        return t('failures.unfinishedOperation');
      case 'no-remote':
        return t('failures.noRemote');
      case 'unsupported-remote':
        return t('failures.unsupportedRemote');
      case 'lfs-unsupported':
        return t('failures.lfsUnsupported');
      case 'remote-changed':
        return t('failures.remoteChanged');
      case 'rejected':
        return t('failures.rejected');
      case 'unsafe-repository':
        return t('failures.unsafeRepository');
      case 'pr-exists':
        return t('failures.prExists');
      case 'auth-required':
        return t('failures.authRequired');
      case 'network':
      case 'timeout':
        return t('failures.unreachable');
      case 'gh-missing':
        return t('failures.ghMissing');
      case 'gh-unauthenticated':
        return t('failures.ghUnauthenticated');
      case 'deployment':
        return t('failures.deployment');
      case 'remote':
        return t('failures.remote');
      default:
        return t('failures.generic');
    }
  };
}
