'use client';

import React, { useState } from 'react';
import { useTranslations } from 'use-intl';
import { RotateCcw, Eye, Trash, AlertTriangle } from 'lucide-react';
import { FileSnapshotInfo } from '@/services/checkpoint';
import { cn } from '@/lib/utils/classnameUtils';
import { formatExternalEffects } from './externalEffectLabels';

interface FileSnapshotCardProps {
  snapshot: FileSnapshotInfo;
  agentName?: string;
  onRestore: (snapshotId: string) => void;
  onViewDiff: (snapshotId: string) => void;
  onDelete: (snapshotId: string) => void;
  isLoading: boolean;
}

const FileSnapshotCard: React.FC<FileSnapshotCardProps> = ({
  snapshot,
  agentName,
  onRestore,
  onViewDiff,
  onDelete,
  isLoading,
}) => {
  const t = useTranslations('fileSnapshot');
  const [showConfirmRestore, setShowConfirmRestore] = useState(false);
  const [showConfirmDelete, setShowConfirmDelete] = useState(false);
  const date = new Date(snapshot.createdAt * 1000);
  const timeStr = date.toLocaleString();
  const triggerLabel = t.has(`trigger.${snapshot.trigger}`) ? t(`trigger.${snapshot.trigger}`) : snapshot.trigger;

  return (
    <div className="border border-border rounded-lg p-4 bg-card">
      <div className="flex items-start justify-between mb-2">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 mb-1">
            <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-primary/10 text-primary">
              {triggerLabel}
            </span>
            {agentName && (
              <span className="inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium bg-blue-500/15 text-blue-600 dark:text-blue-400 truncate max-w-[120px]">
                {agentName}
              </span>
            )}
            {snapshot.externalEffects?.length > 0 && (
              <span
                className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-xs font-medium bg-amber-500/15 text-amber-600 dark:text-amber-400"
                title={t('externalEffectsTooltip', {
                  effects: formatExternalEffects(snapshot.externalEffects, t),
                })}
              >
                <AlertTriangle className="w-3 h-3" />
                {t('externalEffects')}
              </span>
            )}
            <span className="text-xs text-muted-foreground">{t('filesCount', { count: snapshot.fileCount })}</span>
          </div>
          {snapshot.description && <p className="text-sm text-foreground truncate">{snapshot.description}</p>}
        </div>
      </div>

      <div className="text-xs text-muted-foreground mb-3">{timeStr}</div>

      <div className="flex items-center gap-2">
        {showConfirmRestore ? (
          <div className="flex flex-col gap-1.5">
            {snapshot.externalEffects?.length > 0 && (
              <p className="text-xs text-amber-600 dark:text-amber-400">
                {t('restoreExternalWarning', {
                  effects: formatExternalEffects(snapshot.externalEffects, t),
                })}
              </p>
            )}
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  onRestore(snapshot.snapshotId);
                  setShowConfirmRestore(false);
                }}
                disabled={isLoading}
                className={cn(
                  'flex items-center gap-1 px-2.5 py-1 text-xs rounded-full transition-colors',
                  'bg-green-500 hover:bg-green-600 text-white disabled:opacity-50',
                )}
              >
                {t('confirmYes')}
              </button>
              <button
                onClick={() => setShowConfirmRestore(false)}
                className="px-2.5 py-1 text-xs rounded-full bg-secondary hover:bg-secondary/80 text-secondary-foreground"
              >
                {t('confirmNo')}
              </button>
            </div>
          </div>
        ) : (
          <button
            onClick={() => {
              setShowConfirmRestore(true);
              setShowConfirmDelete(false);
            }}
            disabled={isLoading}
            className={cn(
              'flex items-center gap-1 px-2.5 py-1 text-xs rounded-full transition-colors',
              'bg-green-500 hover:bg-green-600 text-white disabled:opacity-50',
            )}
          >
            <RotateCcw className="w-3 h-3" />
            {t('restore')}
          </button>
        )}
        <button
          onClick={() => onViewDiff(snapshot.snapshotId)}
          disabled={isLoading}
          className={cn(
            'flex items-center gap-1 px-2.5 py-1 text-xs rounded-full transition-colors',
            'bg-secondary hover:bg-secondary/80 text-secondary-foreground disabled:opacity-50',
          )}
        >
          <Eye className="w-3 h-3" />
          {t('diff')}
        </button>
        {showConfirmDelete ? (
          <div className="flex flex-col gap-1.5">
            <p className="text-xs text-destructive-text">{t('deleteConfirm')}</p>
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  onDelete(snapshot.snapshotId);
                  setShowConfirmDelete(false);
                }}
                disabled={isLoading}
                className={cn(
                  'flex items-center gap-1 px-2.5 py-1 text-xs rounded-full transition-colors',
                  'bg-destructive hover:bg-destructive/90 text-destructive-foreground disabled:opacity-50',
                )}
              >
                {t('confirmYes')}
              </button>
              <button
                onClick={() => setShowConfirmDelete(false)}
                className="px-2.5 py-1 text-xs rounded-full bg-secondary hover:bg-secondary/80 text-secondary-foreground"
              >
                {t('confirmNo')}
              </button>
            </div>
          </div>
        ) : (
          <button
            onClick={() => {
              setShowConfirmDelete(true);
              setShowConfirmRestore(false);
            }}
            disabled={isLoading}
            aria-label={t('delete')}
            className={cn(
              'flex items-center gap-1 px-2.5 py-1 text-xs rounded-full transition-colors',
              'bg-destructive/10 hover:bg-destructive/20 text-destructive-text disabled:opacity-50',
            )}
          >
            <Trash className="w-3 h-3" />
          </button>
        )}
      </div>
    </div>
  );
};

export default FileSnapshotCard;
