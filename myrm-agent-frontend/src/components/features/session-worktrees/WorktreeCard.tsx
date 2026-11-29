'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktreeTypes::WorktreeState, UnavailableReason (type only)
 * - ./WorktreeDiffList (POS: what the copy changed, file by file)
 * - ./CommitDialog, ./PushDialog, ./PullRequestDialog, ./RemoveDialog (POS: the steps that change the copy or deliver it)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - WorktreeCard: One copy of a repository: where it stands, what can be done with it next, and what it changed
 *
 * [POS]
 * The unit of the copies panel. It offers only the step the copy is ready for (commit once there is something to commit,
 * push once there is a commit the remote does not have, a pull request once it is pushed), and none of the delivery
 * steps when the connection may not use the user's git account: the server refuses them with a 403, which a remote
 * gateway would read as a session that ended.
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import {
  ChevronDown,
  ChevronRight,
  FolderGit2,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  Trash2,
  Upload,
} from 'lucide-react';
import { Button } from '@/components/primitives/button';
import type { UnavailableReason, WorktreeState } from '@/services/sessionWorktreeTypes';
import { CommitDialog } from './CommitDialog';
import { PullRequestDialog } from './PullRequestDialog';
import { PushDialog } from './PushDialog';
import { RemoveDialog } from './RemoveDialog';
import { WorktreeDiffList } from './WorktreeDiffList';
import { folderName } from './folderName';

type Step = 'commit' | 'push' | 'pullRequest' | 'remove';

interface WorktreeCardProps {
  chatId: string;
  state: WorktreeState;
  deliveryUnavailable: UnavailableReason | null;
  /** The copy changed (committed, pushed, removed): the list has to be read again. */
  onChanged: () => void;
}

export function WorktreeCard({ chatId, state, deliveryUnavailable, onChanged }: WorktreeCardProps) {
  const t = useTranslations('sessionWorktrees');
  const [step, setStep] = useState<Step | null>(null);
  const [showChanges, setShowChanges] = useState(false);

  const { worktree } = state;
  const usable = state.present && state.readable;
  const commits = state.commits ?? 0;
  const uncommitted = state.files.length;
  const uncommittedText = () => {
    if (uncommitted === 0) {
      return t('card.clean');
    }
    // A list cut short at the server's limit counts "at least".
    return state.filesTruncated
      ? t('card.uncommittedMore', { count: uncommitted })
      : t('card.uncommitted', { count: uncommitted });
  };
  const pushed = state.upstream !== null && state.ahead === 0;
  const mayDeliver = usable && deliveryUnavailable === null;
  const close = () => setStep(null);
  const done = () => {
    setStep(null);
    onChanged();
  };

  return (
    <article className="rounded-xl border border-border/60 bg-card" aria-label={folderName(worktree.sourceRoot)}>
      <div className="flex flex-col gap-3 p-3 sm:p-4">
        <div className="flex items-start gap-3">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <FolderGit2 className="size-4" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold" title={worktree.sourceRoot}>
              {folderName(worktree.sourceRoot)}
            </p>
            <p className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
              <span className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-full bg-muted px-2 py-0.5 font-mono text-[11px]">
                <GitBranch className="size-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{worktree.branch}</span>
              </span>
              {worktree.baseBranch ? <span>{t('card.from', { branch: worktree.baseBranch })}</span> : null}
            </p>
          </div>
        </div>

        {usable ? (
          <p className="text-xs text-muted-foreground">
            {commits > 0 ? `${t('card.commits', { count: commits })}${pushed ? ` (${t('card.pushed')})` : ''} · ` : ''}
            {uncommittedText()}
          </p>
        ) : (
          <p className="text-xs text-destructive-text">{state.present ? t('card.unreadable') : t('card.missing')}</p>
        )}

        <div className="flex flex-wrap items-center gap-2">
          {usable ? (
            <Button size="sm" variant="outline" disabled={uncommitted === 0} onClick={() => setStep('commit')}>
              <GitCommitHorizontal />
              {t('card.commit')}
            </Button>
          ) : null}
          {mayDeliver && commits > 0 ? (
            pushed ? (
              <Button size="sm" variant="outline" onClick={() => setStep('pullRequest')}>
                <GitPullRequest />
                {t('card.pullRequest')}
              </Button>
            ) : (
              <Button size="sm" variant="outline" onClick={() => setStep('push')}>
                <Upload />
                {t('card.push')}
              </Button>
            )
          ) : null}
          <Button size="sm" variant="ghost" className="ml-auto text-muted-foreground" onClick={() => setStep('remove')}>
            <Trash2 />
            {t('card.remove')}
          </Button>
        </div>

        {usable ? (
          <button
            type="button"
            onClick={() => setShowChanges((shown) => !shown)}
            aria-expanded={showChanges}
            className="flex items-center gap-1.5 self-start text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            {showChanges ? (
              <ChevronDown className="size-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="size-3.5" aria-hidden="true" />
            )}
            {t('card.changes')}
          </button>
        ) : null}
      </div>

      {usable && showChanges ? (
        <WorktreeDiffList
          chatId={chatId}
          worktreeId={worktree.id}
          refreshKey={`${state.head}:${uncommitted}:${commits}`}
        />
      ) : null}

      <CommitDialog open={step === 'commit'} chatId={chatId} state={state} onClose={close} onDone={done} />
      <PushDialog open={step === 'push'} chatId={chatId} state={state} onClose={close} onDone={done} />
      <PullRequestDialog open={step === 'pullRequest'} chatId={chatId} state={state} onClose={close} />
      <RemoveDialog open={step === 'remove'} chatId={chatId} state={state} onClose={close} onDone={done} />
    </article>
  );
}
