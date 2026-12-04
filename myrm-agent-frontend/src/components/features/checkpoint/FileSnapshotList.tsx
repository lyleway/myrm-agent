'use client';

import React, { useEffect, useState, useCallback, useRef, useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { RefreshCw, Trash, Filter, Plus } from 'lucide-react';
import FileSnapshotCard from './FileSnapshotCard';
import FileDiffViewer from './FileDiffViewer';
import {
  listFileSnapshots,
  createFileSnapshot,
  restoreFileSnapshot,
  deleteFileSnapshot,
  cleanupFileSnapshots,
  getFileSnapshotDiff,
  fileSnapshotRefusal,
  FileSnapshotInfo,
  FileChange,
  FileSnapshotRefusal,
} from '@/services/checkpoint';
import { cn } from '@/lib/utils/classnameUtils';
import { toast } from '@/hooks/shared/useToast';
import { useAgentNameMap } from '@/hooks/agent/useAgentName';

interface FileSnapshotListProps {
  workingDir: string;
  onRestoreSuccess?: (snapshotId: string, filesRestored: number) => void;
}

const SSE_REFRESH_DEBOUNCE_MS = 500;

const REFUSAL_MESSAGE_KEYS = {
  workspace_missing: 'createRefused.workspaceMissing',
  workspace_root_or_home: 'createRefused.workspaceRootOrHome',
  workspace_too_many_files: 'createRefused.workspaceTooManyFiles',
} as const satisfies Record<FileSnapshotRefusal, string>;

const FileSnapshotList: React.FC<FileSnapshotListProps> = ({ workingDir, onRestoreSuccess }) => {
  const t = useTranslations('fileSnapshot');
  const [snapshots, setSnapshots] = useState<FileSnapshotInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cleaningUp, setCleaningUp] = useState(false);
  const [showConfirmCleanup, setShowConfirmCleanup] = useState(false);
  const [creating, setCreating] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [createDescription, setCreateDescription] = useState('');
  const [diffSnapshotId, setDiffSnapshotId] = useState<string | null>(null);
  const [diffChanges, setDiffChanges] = useState<FileChange[]>([]);
  const [loadingDiff, setLoadingDiff] = useState(false);
  const [filterAgentId, setFilterAgentId] = useState<string | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const agentIds = useMemo(() => snapshots.map((s) => s.agentId), [snapshots]);
  const agentNameMap = useAgentNameMap(agentIds);

  const uniqueAgents = useMemo(() => {
    const seen = new Map<string, string>();
    for (const s of snapshots) {
      if (s.agentId && !seen.has(s.agentId)) {
        seen.set(s.agentId, agentNameMap.get(s.agentId) ?? s.agentId);
      }
    }
    return seen;
  }, [snapshots, agentNameMap]);

  const filteredSnapshots = useMemo(
    () => (filterAgentId ? snapshots.filter((s) => s.agentId === filterAgentId) : snapshots),
    [snapshots, filterAgentId],
  );

  const loadSnapshots = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await listFileSnapshots(workingDir);
      setSnapshots(response.snapshots);
    } catch (err) {
      console.error('Failed to load file snapshots:', err);
      setError(t('loadError'));
    } finally {
      setLoading(false);
    }
  }, [workingDir, t]);

  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect -- the effect starts the list request; the loading and error flags only mirror that in-flight fetch
    loadSnapshots();
  }, [loadSnapshots]);

  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (detail?.meta_data?.type === 'snapshot_created') {
        if (debounceRef.current) {
          clearTimeout(debounceRef.current);
        }
        debounceRef.current = setTimeout(() => void loadSnapshots(), SSE_REFRESH_DEBOUNCE_MS);
      }
    };
    window.addEventListener('system-notification', handler);
    return () => {
      window.removeEventListener('system-notification', handler);
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
      }
    };
  }, [loadSnapshots]);

  const handleRestore = async (snapshotId: string) => {
    setLoading(true);
    try {
      const response = await restoreFileSnapshot(snapshotId);
      if (response.success) {
        toast.success(t('restoreSuccess', { count: response.filesRestored }));
        onRestoreSuccess?.(snapshotId, response.filesRestored);
        await loadSnapshots();
      } else {
        setError(response.error || t('restoreError'));
      }
    } catch (err) {
      console.error('Failed to restore file snapshot:', err);
      setError(t('restoreError'));
    } finally {
      setLoading(false);
    }
  };

  const handleViewDiff = async (snapshotId: string) => {
    if (diffSnapshotId === snapshotId) {
      setDiffSnapshotId(null);
      setDiffChanges([]);
      return;
    }

    setLoadingDiff(true);
    try {
      const response = await getFileSnapshotDiff(snapshotId);
      setDiffSnapshotId(snapshotId);
      setDiffChanges(response.changes);
    } catch (err) {
      console.error('Failed to get file diff:', err);
      setError(t('diffError'));
    } finally {
      setLoadingDiff(false);
    }
  };

  const handleDelete = async (snapshotId: string) => {
    try {
      await deleteFileSnapshot(snapshotId);
      setSnapshots((prev) => prev.filter((s) => s.snapshotId !== snapshotId));
      if (diffSnapshotId === snapshotId) {
        setDiffSnapshotId(null);
        setDiffChanges([]);
      }
    } catch (err) {
      console.error('Failed to delete file snapshot:', err);
      setError(t('deleteError'));
    }
  };

  const handleCleanup = async () => {
    setCleaningUp(true);
    setShowConfirmCleanup(false);
    try {
      const response = await cleanupFileSnapshots(workingDir, 20);
      await loadSnapshots();
      toast.success(t('cleanupSuccess', { deleted: response.deleted }));
    } catch (err) {
      console.error('Failed to cleanup file snapshots:', err);
      setError(t('cleanupError'));
    } finally {
      setCleaningUp(false);
    }
  };

  const handleCreate = async () => {
    setIsCreating(true);
    try {
      const response = await createFileSnapshot(workingDir, createDescription.trim());
      if (response.success) {
        setCreating(false);
        setCreateDescription('');
        await loadSnapshots();
        toast.success(t('createSuccess'));
      } else {
        setError(t('createError'));
      }
    } catch (err) {
      console.error('Failed to create file snapshot:', err);
      const refusal = fileSnapshotRefusal(err);
      setError(t(refusal ? REFUSAL_MESSAGE_KEYS[refusal] : 'createError'));
    } finally {
      setIsCreating(false);
    }
  };

  return (
    <div className="w-full max-w-4xl mx-auto p-4">
      <div className="flex items-center justify-between gap-2 mb-4 flex-wrap">
        <h2 className="text-lg font-semibold text-foreground">{t('title')}</h2>
        <div className="flex items-center gap-2 flex-wrap justify-end">
          <button
            onClick={() => {
              setCreating((prev) => !prev);
              setCreateDescription('');
            }}
            disabled={isCreating}
            className="flex items-center gap-1 px-3 py-1.5 text-sm rounded-full transition-colors bg-primary hover:bg-primary/90 text-primary-foreground disabled:opacity-50"
          >
            <Plus className="w-4 h-4" />
            {t('createVersion')}
          </button>
          <button
            onClick={loadSnapshots}
            disabled={loading}
            className="flex items-center gap-1 px-3 py-1.5 text-sm rounded-full transition-colors bg-secondary hover:bg-secondary/80 text-secondary-foreground disabled:opacity-50"
          >
            <RefreshCw className={cn('w-4 h-4', loading && 'animate-spin')} />
            {t('refresh')}
          </button>
          {showConfirmCleanup ? (
            <div className="flex items-center gap-1">
              <button
                onClick={handleCleanup}
                disabled={cleaningUp}
                className="px-3 py-1.5 text-sm rounded-full bg-destructive hover:bg-destructive/90 text-destructive-foreground disabled:opacity-50"
              >
                {cleaningUp ? t('cleaning') : t('confirmYes')}
              </button>
              <button
                onClick={() => setShowConfirmCleanup(false)}
                className="px-3 py-1.5 text-sm rounded-full bg-secondary hover:bg-secondary/80 text-secondary-foreground"
              >
                {t('confirmNo')}
              </button>
            </div>
          ) : (
            <button
              onClick={() => setShowConfirmCleanup(true)}
              disabled={cleaningUp || loading}
              className="flex items-center gap-1 px-3 py-1.5 text-sm rounded-full transition-colors bg-orange-500 hover:bg-orange-600 text-white disabled:opacity-50"
            >
              <Trash className="w-4 h-4" />
              {t('cleanup')}
            </button>
          )}
        </div>
      </div>

      {creating && (
        <div className="mb-4 flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
          <input
            type="text"
            value={createDescription}
            onChange={(e) => setCreateDescription(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && createDescription.trim() && !isCreating) {
                void handleCreate();
              }
            }}
            placeholder={t('createPlaceholder')}
            maxLength={80}
            // oxlint-disable-next-line jsx-a11y/no-autofocus -- focus follows the user action that revealed this field
            autoFocus
            className="flex-1 px-3 py-1.5 text-sm rounded-lg bg-muted border border-border focus:outline-none focus:ring-2 focus:ring-primary/40 text-foreground placeholder:text-muted-foreground"
          />
          <button
            onClick={() => void handleCreate()}
            disabled={isCreating || !createDescription.trim()}
            className="px-3 py-1.5 text-sm rounded-full bg-primary hover:bg-primary/90 text-primary-foreground disabled:opacity-50"
          >
            {isCreating ? t('creating') : t('confirmCreate')}
          </button>
          <button
            onClick={() => {
              setCreating(false);
              setCreateDescription('');
            }}
            disabled={isCreating}
            className="px-3 py-1.5 text-sm rounded-full bg-secondary hover:bg-secondary/80 text-secondary-foreground disabled:opacity-50"
          >
            {t('confirmNo')}
          </button>
        </div>
      )}

      {uniqueAgents.size > 1 && (
        <div className="flex items-center gap-2 mb-3 flex-wrap">
          <Filter className="w-3.5 h-3.5 text-muted-foreground" />
          <button
            onClick={() => setFilterAgentId(null)}
            className={cn(
              'px-2 py-0.5 text-xs rounded-full transition-colors',
              !filterAgentId
                ? 'bg-primary text-primary-foreground'
                : 'bg-secondary text-secondary-foreground hover:bg-secondary/80',
            )}
          >
            {t('allAgents')}
          </button>
          {Array.from(uniqueAgents.entries()).map(([id, name]) => (
            <button
              key={id}
              onClick={() => setFilterAgentId(filterAgentId === id ? null : id)}
              className={cn(
                'px-2 py-0.5 text-xs rounded-full transition-colors truncate max-w-[140px]',
                filterAgentId === id
                  ? 'bg-blue-500 text-white'
                  : 'bg-blue-500/15 text-blue-600 dark:text-blue-400 hover:bg-blue-500/25',
              )}
            >
              {name}
            </button>
          ))}
        </div>
      )}

      {error && <div className="mb-4 p-3 bg-destructive/10 text-destructive-text rounded-lg text-sm">{error}</div>}

      {loading && snapshots.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">{t('loading')}</div>
      ) : snapshots.length === 0 ? (
        <div className="text-center py-8 text-muted-foreground">{t('noSnapshots')}</div>
      ) : (
        <div className="space-y-3">
          {diffSnapshotId && (
            <FileDiffViewer
              snapshotId={diffSnapshotId}
              changes={diffChanges}
              onClose={() => {
                setDiffSnapshotId(null);
                setDiffChanges([]);
              }}
              onRestoreSuccess={(id, count) => {
                onRestoreSuccess?.(id, count);
                loadSnapshots();
              }}
            />
          )}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {filteredSnapshots.map((snapshot) => (
              <FileSnapshotCard
                key={snapshot.snapshotId}
                snapshot={snapshot}
                agentName={snapshot.agentId ? agentNameMap.get(snapshot.agentId) : undefined}
                onRestore={handleRestore}
                onViewDiff={handleViewDiff}
                onDelete={handleDelete}
                isLoading={loading || loadingDiff}
              />
            ))}
          </div>
        </div>
      )}

      <div className="mt-4 text-xs text-muted-foreground text-center">
        {t('total', { count: filteredSnapshots.length })}
        {filterAgentId && ` / ${snapshots.length}`}
      </div>
    </div>
  );
};

export default FileSnapshotList;
