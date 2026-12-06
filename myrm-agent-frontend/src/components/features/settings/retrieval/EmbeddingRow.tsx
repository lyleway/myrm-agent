'use client';

import { memo } from 'react';
import { useTranslations } from 'next-intl';
import { IconLoader, IconSearch } from '@/components/features/icons/PremiumIcons';
import { Button } from '@/components/primitives/button';
import type { ApplyStatus } from '@/store/retrieval/types';
import ApplyOutcome from './ApplyOutcome';

interface EmbeddingRowProps {
  applied: boolean;
  status: ApplyStatus;
  message?: string;
  /** Model that enabling applies; omitted once semantic search is enabled. */
  presetModel: string;
  onEnable: () => void;
}

/** Semantic search: the store cannot switch an applied embedding model off, so it offers "Enable" only. */
const EmbeddingRow = memo<EmbeddingRowProps>(({ applied, status, message, presetModel, onEnable }) => {
  const t = useTranslations('settings.retrieval');
  const applying = status === 'applying';

  return (
    <div className="space-y-3 rounded-xl border border-border/50 bg-background/50 p-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <div className="shrink-0 rounded-lg bg-blue-500/10 p-2">
            <IconSearch className="h-4 w-4 text-blue-500" />
          </div>
          <div className="min-w-0">
            <p className="text-sm font-medium text-foreground">{t('embedding.title')}</p>
            <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{t('embedding.description')}</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-3">
          <span
            className={`inline-flex items-center rounded-full px-2.5 py-1 text-xs font-medium ${
              applied ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' : 'bg-muted text-muted-foreground'
            }`}
          >
            {applied ? t('embedding.enabled') : t('embedding.notEnabled')}
          </span>
          {!applied && (
            <Button type="button" size="sm" onClick={onEnable} disabled={applying}>
              {applying && <IconLoader className="mr-2 h-3 w-3 animate-spin" />}
              {t('embedding.enable')}
            </Button>
          )}
        </div>
      </div>
      {!applied && (
        <p className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
          <span>{t('modelName')}</span>
          <span className="font-mono text-foreground/80">{presetModel}</span>
        </p>
      )}
      <ApplyOutcome status={status} message={message} />
    </div>
  );
});

EmbeddingRow.displayName = 'EmbeddingRow';

export default EmbeddingRow;
