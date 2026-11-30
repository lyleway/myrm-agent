'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::listWorktrees, SESSION_WORKTREES_CHANGED_EVENT (POS: the chat's copies, each as it is on disk now; the copies changed elsewhere)
 * - @/services/sessionWorktreeTypes::WorktreeList (type only)
 *
 * [OUTPUT]
 * - SessionWorktreesState: loading, the copies, or a failed read
 * - useSessionWorktrees: the copies of one chat, with `reload`
 *
 * [POS]
 * Reads the per-chat copies for the panel. `reload` replaces the list quietly: the old one stays on screen until the new
 * one arrives, and a failed reload keeps it, because the copies are still there. An answer for a chat that is no longer
 * the one asked about is never shown for the new one. A change announced for this chat from elsewhere (the `/sandbox`
 * command) reloads too.
 */

import { useCallback, useEffect, useState } from 'react';
import { listWorktrees, SESSION_WORKTREES_CHANGED_EVENT } from '@/services/sessionWorktrees';
import type { WorktreeList } from '@/services/sessionWorktreeTypes';

export type SessionWorktreesState =
  { status: 'loading' } | { status: 'ready'; list: WorktreeList } | { status: 'failed' };

type Answer = { chatId: string } & ({ status: 'ready'; list: WorktreeList } | { status: 'failed' });

const LOADING: SessionWorktreesState = { status: 'loading' };

export function useSessionWorktrees(chatId: string): { state: SessionWorktreesState; reload: () => void } {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    listWorktrees(chatId)
      .then((list) => {
        if (!cancelled) {
          setAnswer({ chatId, status: 'ready', list });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAnswer((previous) =>
            previous?.chatId === chatId && previous.status === 'ready' ? previous : { chatId, status: 'failed' },
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [chatId, version]);

  const reload = useCallback(() => setVersion((current) => current + 1), []);

  useEffect(() => {
    const onChanged = (event: Event) => {
      if ((event as CustomEvent<{ chatId: string }>).detail?.chatId === chatId) {
        reload();
      }
    };
    window.addEventListener(SESSION_WORKTREES_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(SESSION_WORKTREES_CHANGED_EVENT, onChanged);
  }, [chatId, reload]);

  const state: SessionWorktreesState = answer?.chatId === chatId ? answer : LOADING;
  return { state, reload };
}
