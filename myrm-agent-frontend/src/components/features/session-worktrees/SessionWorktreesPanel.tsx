'use client';

/**
 * [INPUT]
 * - @/hooks/session-worktrees/useSessionWorktrees, useWorktreeAction (POS: the chat's copies; one request at a time)
 * - @/services/sessionWorktrees::isolateChat (POS: gives the chat copies of the repositories it works in)
 * - @/store/useChatStore (POS: whether a reply is running)
 * - ./WorktreeCard, ./IsolationNotice, ./WorktreeSetupForm (POS: one copy; what isolating left to know; how a new copy is prepared)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - SessionWorktreesPanel: The workbench tab for the chat's separate copies of its repositories
 *
 * [POS]
 * Where a conversation's edits are kept apart from the person's own folders and handed over when they are ready: the
 * copies, what each changed, and the commit, push and pull request that deliver them. The copies are read again whenever
 * a reply finishes, because that is when the agent has changed them; a reply that is running blocks making copies, which the
 * server would refuse for the same reason.
 */

import { useEffect, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { FolderGit2, Loader2, RefreshCw } from 'lucide-react';
import { Button } from '@/components/primitives/button';
import { useSessionWorktrees } from '@/hooks/session-worktrees/useSessionWorktrees';
import { useWorktreeAction } from '@/hooks/session-worktrees/useWorktreeAction';
import { isolateChat } from '@/services/sessionWorktrees';
import type { Isolation, UnavailableReason } from '@/services/sessionWorktreeTypes';
import useChatStore from '@/store/useChatStore';
import { IsolationNotice } from './IsolationNotice';
import { WorktreeCard } from './WorktreeCard';
import { WorktreeSetupForm } from './WorktreeSetupForm';

interface SessionWorktreesPanelProps {
  chatId: string;
}

function DeliveryNote({ reason }: { reason: UnavailableReason }) {
  const t = useTranslations('sessionWorktrees');
  return (
    <p className="rounded-xl border border-border/60 bg-muted/40 p-3 text-xs text-muted-foreground">
      {reason === 'deployment' ? t('deliveryUnavailable.deployment') : t('deliveryUnavailable.remote')}
    </p>
  );
}

export function SessionWorktreesPanel({ chatId }: SessionWorktreesPanelProps) {
  const t = useTranslations('sessionWorktrees');
  const { state, reload } = useSessionWorktrees(chatId);
  const streaming = useChatStore((store) => store.loading);
  const [outcome, setOutcome] = useState<Isolation | null>(null);
  const { busy, error, run } = useWorktreeAction();

  const wasStreaming = useRef(streaming);
  useEffect(() => {
    if (wasStreaming.current && !streaming) {
      reload();
    }
    wasStreaming.current = streaming;
  }, [streaming, reload]);

  const isolate = async () => {
    const result = await run(() => isolateChat(chatId));
    if (result) {
      setOutcome(result);
      reload();
    }
  };

  const copies = state.status === 'ready' ? state.list.worktrees : [];
  const deliveryUnavailable = state.status === 'ready' ? state.list.deliveryUnavailable : null;

  return (
    <section aria-label={t('title')} className="flex h-full min-h-0 flex-col bg-background">
      <header className="flex items-center justify-between gap-2 border-b border-border/40 px-3 py-2 sm:px-4">
        <div className="min-w-0">
          <h2 className="truncate text-sm font-semibold">{t('title')}</h2>
          <p className="truncate text-xs text-muted-foreground">{t('subtitle')}</p>
        </div>
        <Button variant="ghost" size="icon" aria-label={t('refresh')} title={t('refresh')} onClick={reload}>
          <RefreshCw />
        </Button>
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 sm:p-4">
        {state.status === 'loading' ? (
          <output aria-label={t('loading')} className="flex justify-center py-8">
            <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden="true" />
          </output>
        ) : null}

        {state.status === 'failed' ? (
          <div className="flex flex-col items-center gap-3 py-8 text-center">
            <p role="alert" className="text-sm text-muted-foreground">
              {t('loadFailed')}
            </p>
            <Button variant="outline" size="sm" onClick={reload}>
              {t('retry')}
            </Button>
          </div>
        ) : null}

        {outcome ? <IsolationNotice outcome={outcome} onDismiss={() => setOutcome(null)} /> : null}

        {state.status === 'ready' && copies.length === 0 ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-border/70 px-4 py-8 text-center">
            <span className="flex size-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
              <FolderGit2 className="size-5" aria-hidden="true" />
            </span>
            <div className="space-y-1">
              <p className="text-sm font-semibold">{t('emptyTitle')}</p>
              <p className="mx-auto max-w-sm text-xs text-muted-foreground">{t('emptyHint')}</p>
            </div>
            <Button size="sm" onClick={() => void isolate()} disabled={busy || streaming}>
              {busy ? t('creating') : t('create')}
            </Button>
            {streaming ? <p className="text-xs text-muted-foreground">{t('waitForReply')}</p> : null}
            {error ? (
              <p role="alert" className="text-xs text-destructive-text">
                {error}
              </p>
            ) : null}
          </div>
        ) : null}

        {deliveryUnavailable && copies.length > 0 ? <DeliveryNote reason={deliveryUnavailable} /> : null}

        {copies.map((copy) => (
          <WorktreeCard
            key={copy.worktree.id}
            chatId={chatId}
            state={copy}
            deliveryUnavailable={deliveryUnavailable}
            onChanged={reload}
          />
        ))}

        <WorktreeSetupForm />
      </div>
    </section>
  );
}
