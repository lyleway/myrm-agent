'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktreeTypes::Isolation, SkippedRoot (type only)
 * - ./folderName (POS: the name a repository is known by)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - IsolationNotice: What giving the chat copies left for the person to know, or nothing when it was uneventful
 *
 * [POS]
 * Says the three things isolating does not do silently: a folder that got no copy (the agent keeps working in it itself),
 * uncommitted files of the person's own folder that a copy, which starts from the last commit, does not have, and a setup
 * command that failed in a new copy (the copy is kept; the end of its output says why).
 */

import { useTranslations } from 'next-intl';
import { X } from 'lucide-react';
import type { Isolation } from '@/services/sessionWorktreeTypes';
import { folderName } from './folderName';

interface IsolationNoticeProps {
  outcome: Isolation;
  onDismiss: () => void;
}

export function IsolationNotice({ outcome, onDismiss }: IsolationNoticeProps) {
  const t = useTranslations('sessionWorktrees');
  // Keyed by what each line is about, since two repositories in different places can share a folder name.
  const lines: { key: string; text: string }[] = [];

  for (const skipped of outcome.skipped) {
    const name = folderName(skipped.root);
    const key = `skipped:${skipped.root}`;
    if (skipped.reason === 'not-a-repository') {
      lines.push({ key, text: t('notice.skippedNotRepository', { name }) });
    } else if (skipped.reason === 'no-commits') {
      lines.push({ key, text: t('notice.skippedNoCommits', { name }) });
    } else {
      lines.push({ key, text: t('notice.skippedFailed', { name }) });
    }
  }
  for (const [root, count] of Object.entries(outcome.uncommittedInSource)) {
    if (count > 0) {
      lines.push({ key: `uncommitted:${root}`, text: t('notice.uncommittedLeft', { name: folderName(root), count }) });
    }
  }
  const failedSetups = Object.entries(outcome.setup).filter(([, result]) => result.commandOk === false);
  for (const [id] of failedSetups) {
    const worktree = outcome.worktrees.find((candidate) => candidate.id === id);
    lines.push({
      key: `setup:${id}`,
      text: t('notice.setupFailed', { name: worktree ? folderName(worktree.sourceRoot) : id }),
    });
  }

  if (lines.length === 0) {
    return null;
  }
  return (
    <section
      aria-label={t('notice.label')}
      className="flex items-start gap-2 rounded-xl border border-border/60 bg-muted/40 p-3 text-xs text-muted-foreground"
    >
      <ul className="min-w-0 flex-1 space-y-1.5">
        {lines.map((line) => (
          <li key={line.key}>{line.text}</li>
        ))}
        {failedSetups.map(([id, result]) =>
          result.outputTail ? (
            <li key={id}>
              <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-background p-2 font-mono text-[11px] text-foreground">
                {result.outputTail}
              </pre>
            </li>
          ) : null,
        )}
      </ul>
      <button
        type="button"
        onClick={onDismiss}
        aria-label={t('notice.dismiss')}
        className="rounded-full p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
      >
        <X className="size-3.5" aria-hidden="true" />
      </button>
    </section>
  );
}
