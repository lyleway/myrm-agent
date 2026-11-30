'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::getWorktreeDiff (POS: what a copy changed as before and after text)
 * - @/services/sessionWorktreeTypes::DiffScope, FileDiff, ChangeKind (type only)
 * - @/components/features/workspace/ReviewDiffRow (POS: the one-file diff row the review panel already uses)
 * - useTranslations from next-intl (namespace: 'sessionWorktrees')
 *
 * [OUTPUT]
 * - WorktreeDiffList: The changed files of one copy, since it began or only what is not committed, each expandable to its diff
 *
 * [POS]
 * Reuses the review panel's row so a change reads the same wherever it is shown. The list is read again whenever the
 * copy moves (`refreshKey`), keeping what the person has expanded; a read that fails leaves the last list on screen.
 */

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Loader2 } from 'lucide-react';
import ReviewDiffRow, { reviewRowKey, type ReviewFileDiff } from '@/components/features/workspace/ReviewDiffRow';
import { cn } from '@/lib/utils/classnameUtils';
import { getWorktreeDiff } from '@/services/sessionWorktrees';
import type { ChangeKind, DiffScope, FileDiff, WorktreeDiff } from '@/services/sessionWorktreeTypes';

const COPIED_FEEDBACK_MS = 1500;

const OPERATION: Record<ChangeKind, string> = {
  added: 'create',
  untracked: 'create',
  deleted: 'delete',
  renamed: 'rename',
  modified: 'modify',
  conflicted: 'modify',
};

function toReviewDiff(file: FileDiff): ReviewFileDiff {
  return {
    path: file.path,
    operation: OPERATION[file.kind],
    original: file.original,
    current: file.current,
    isBinary: file.binary,
    truncated: file.truncated,
    additions: file.additions,
    deletions: file.deletions,
  };
}

type Read = { status: 'loading' } | { status: 'failed' } | { status: 'ready'; diff: WorktreeDiff };

interface WorktreeDiffListProps {
  chatId: string;
  worktreeId: string;
  /** Changes when the copy does, so the list is read again. */
  refreshKey: string;
}

export function WorktreeDiffList({ chatId, worktreeId, refreshKey }: WorktreeDiffListProps) {
  const t = useTranslations('sessionWorktrees');
  const [scope, setScope] = useState<DiffScope>('since-start');
  const [read, setRead] = useState<Read>({ status: 'loading' });
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [longExpanded, setLongExpanded] = useState<ReadonlySet<string>>(new Set());
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getWorktreeDiff(chatId, worktreeId, scope)
      .then((diff) => {
        if (!cancelled) {
          setRead({ status: 'ready', diff });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setRead((previous) => (previous.status === 'ready' ? previous : { status: 'failed' }));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [chatId, worktreeId, scope, refreshKey]);

  useEffect(() => {
    if (copiedKey === null) {
      return undefined;
    }
    const timer = setTimeout(() => setCopiedKey(null), COPIED_FEEDBACK_MS);
    return () => clearTimeout(timer);
  }, [copiedKey]);

  const choose = (next: DiffScope) => {
    if (next !== scope) {
      setRead({ status: 'loading' });
      setScope(next);
    }
  };
  const toggle = (setter: typeof setExpanded) => (key: string) =>
    setter((previous) => {
      const next = new Set(previous);
      if (!next.delete(key)) {
        next.add(key);
      }
      return next;
    });
  const copy = (content: string, key: string) => {
    void navigator.clipboard?.writeText(content).then(() => setCopiedKey(key));
  };

  const scopes: Array<{ id: DiffScope; label: string }> = [
    { id: 'since-start', label: t('diff.sinceStart') },
    { id: 'uncommitted', label: t('diff.uncommitted') },
  ];

  return (
    <div className="border-t border-border/40">
      <fieldset className="m-0 flex min-w-0 items-center gap-1 border-0 px-3 py-2 sm:px-4">
        <legend className="sr-only">{t('diff.scopeLabel')}</legend>
        {scopes.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            aria-pressed={scope === id}
            onClick={() => choose(id)}
            className={cn(
              'rounded-full px-3 py-1 text-xs font-medium transition-colors',
              scope === id
                ? 'bg-primary/10 text-primary'
                : 'text-muted-foreground hover:bg-muted hover:text-foreground',
            )}
          >
            {label}
          </button>
        ))}
      </fieldset>

      {read.status === 'loading' ? (
        <output className="flex items-center gap-2 px-4 pb-3 text-xs text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
          {t('diff.loading')}
        </output>
      ) : null}
      {read.status === 'failed' ? <p className="px-4 pb-3 text-xs text-destructive-text">{t('diff.failed')}</p> : null}
      {read.status === 'ready' && read.diff.files.length === 0 ? (
        <p className="px-4 pb-3 text-xs text-muted-foreground">{t('diff.empty')}</p>
      ) : null}
      {read.status === 'ready'
        ? read.diff.files.map((file) => {
            const diff = toReviewDiff(file);
            const key = reviewRowKey(diff);
            return (
              <ReviewDiffRow
                key={key}
                diff={diff}
                rowKey={key}
                expanded={expanded.has(key)}
                longExpanded={longExpanded.has(key)}
                copied={copiedKey === key}
                onToggle={toggle(setExpanded)}
                onToggleLong={toggle(setLongExpanded)}
                onCopy={copy}
              />
            );
          })
        : null}
      {read.status === 'ready' && read.diff.more ? (
        <p className="px-4 py-2 text-xs text-muted-foreground">{t('diff.more')}</p>
      ) : null}
    </div>
  );
}
