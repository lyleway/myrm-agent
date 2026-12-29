'use client';

import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useTranslations } from 'use-intl';
import { toast } from 'sonner';
import type { KanbanBoard, BoardSummary } from '@/services/kanban';
import { listBoards, createBoard, deleteBoard, updateBoard, getBoardSummary } from '@/services/kanban';
import { writeKanbanLastBoardId, readKanbanLastBoardId } from '@/lib/kanban/kanbanChatBoard';
import KanbanBoardView from '@/components/features/kanban/KanbanBoardView';
import { ConfirmDialog } from '@/components/features/app-shell/confirm-dialog';
import { registerSettingsSubviewBack } from '@/components/features/settings/settingsSubviewBack';
import { useProjectStore } from '@/store/useProjectStore';
import { cn } from '@/lib/utils/classnameUtils';
import { REVEAL_ON_HOVER } from '@/lib/utils/a11y';
import { workspacePathIssueMessageKey } from '@/lib/workspacePathIssue';

export default function KanbanSection() {
  const t = useTranslations('kanban');
  const tIssue = useTranslations('common.workspacePathIssue');
  const searchParams = useSearchParams();
  const activeProjectId = useProjectStore((s) => (typeof s.activeFilter === 'string' ? s.activeFilter : null));
  const sourceChatParam = searchParams.get('source_chat')?.trim() || undefined;
  const boardIdParam = searchParams.get('board_id')?.trim() || undefined;
  const statusParam = searchParams.get('status')?.trim() || undefined;
  const [boards, setBoards] = useState<KanbanBoard[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedBoard, setSelectedBoard] = useState<KanbanBoard | null>(null);
  const selectBoard = useCallback(
    (board: KanbanBoard | null) => {
      setSelectedBoard(board);
      writeKanbanLastBoardId(board?.board_id ?? null, activeProjectId);
    },
    [activeProjectId],
  );
  const [showCreate, setShowCreate] = useState(false);
  const [newBoardName, setNewBoardName] = useState('');
  const [newBoardDesc, setNewBoardDesc] = useState('');
  const [newBoardWorkdir, setNewBoardWorkdir] = useState('');
  const [editingBoard, setEditingBoard] = useState<KanbanBoard | null>(null);
  const [editName, setEditName] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editMaxConcurrent, setEditMaxConcurrent] = useState(3);
  const [editDefaultWorkdir, setEditDefaultWorkdir] = useState('');
  const [deletingBoard, setDeletingBoard] = useState<KanbanBoard | null>(null);
  const [deleteSummary, setDeleteSummary] = useState<BoardSummary | null>(null);

  const fetchBoards = useCallback(async () => {
    try {
      // A deep link (board_id / status, e.g. from a push notification) targets
      // a specific pending task regardless of the current project filter —
      // fetch every board so auto-selection can land on it. Browsing without a
      // deep link keeps the project scoping.
      const isDeepLink = Boolean(boardIdParam || statusParam);
      const result = isDeepLink ? await listBoards() : await listBoards({ projectId: activeProjectId });
      setBoards(result.items);
    } catch {
      toast.error(t('fetchBoardsError'));
    } finally {
      setLoading(false);
    }
  }, [activeProjectId, boardIdParam, statusParam, t]);

  useEffect(() => {
    fetchBoards();
  }, [fetchBoards]);

  useEffect(() => {
    if (loading || selectedBoard || boards.length === 0) {
      return;
    }

    if (boardIdParam) {
      const match = boards.find((b) => b.board_id === boardIdParam);
      if (match) {
        selectBoard(match);
        return;
      }
    }

    if (sourceChatParam) {
      if (boards.length === 1) {
        selectBoard(boards[0]);
        return;
      }
      const scopedLastId = readKanbanLastBoardId(activeProjectId);
      if (scopedLastId) {
        const match = boards.find((b) => b.board_id === scopedLastId);
        if (match) {
          selectBoard(match);
          return;
        }
      }
    }

    // A status deep link with no board_id, or whose board no longer exists,
    // lands on the board that actually holds tasks in that status instead of
    // the last-used board with an empty filtered column.
    if (statusParam) {
      const lastId = readKanbanLastBoardId(activeProjectId);
      const candidates = lastId
        ? [boards.find((b) => b.board_id === lastId), ...boards.filter((b) => b.board_id !== lastId)].filter(
            (b): b is KanbanBoard => Boolean(b),
          )
        : boards;
      let cancelled = false;
      (async () => {
        try {
          const summaries = await Promise.all(
            candidates.map(async (board) => {
              try {
                const s = await getBoardSummary(board.board_id);
                return { board, count: s.task_counts[statusParam] ?? 0 };
              } catch {
                return { board, count: 0 };
              }
            }),
          );
          if (cancelled) {
            return;
          }
          const matched = summaries.find((item) => item.count > 0)?.board;
          selectBoard(matched ?? candidates[0] ?? null);
        } catch {
          if (!cancelled && candidates[0]) {
            selectBoard(candidates[0]);
          }
        }
      })();
      return () => {
        cancelled = true;
      };
    }

    const lastId = readKanbanLastBoardId(activeProjectId);
    if (!lastId) {
      return;
    }
    const match = boards.find((b) => b.board_id === lastId);
    if (match) {
      selectBoard(match);
    } else {
      writeKanbanLastBoardId(null, activeProjectId);
    }
  }, [loading, boards, selectedBoard, boardIdParam, sourceChatParam, statusParam, selectBoard, activeProjectId]);

  useEffect(() => {
    if (!selectedBoard) {
      registerSettingsSubviewBack(null);
      return;
    }
    registerSettingsSubviewBack(() => {
      selectBoard(null);
      return true;
    });
    return () => registerSettingsSubviewBack(null);
  }, [selectedBoard, selectBoard]);

  const handleCreate = useCallback(async () => {
    if (!newBoardName.trim()) {
      return;
    }
    const createdName = newBoardName.trim();
    try {
      await createBoard({
        name: createdName,
        description: newBoardDesc.trim(),
        ...(activeProjectId ? { project_id: activeProjectId } : {}),
        ...(newBoardWorkdir.trim() ? { default_workdir: newBoardWorkdir.trim() } : {}),
      });
      setNewBoardName('');
      setNewBoardDesc('');
      setNewBoardWorkdir('');
      setShowCreate(false);
      const refreshed = await listBoards({ projectId: activeProjectId });
      const createdBoard = refreshed.items.find((b) => b.name === createdName);
      if (createdBoard) {
        writeKanbanLastBoardId(createdBoard.board_id, activeProjectId);
      }
      await fetchBoards();
      toast.success(t('boardCreated'));
    } catch (error) {
      const issueKey = workspacePathIssueMessageKey(error);
      toast.error(issueKey ? tIssue(issueKey) : t('createBoardError'));
    }
  }, [newBoardName, newBoardDesc, newBoardWorkdir, activeProjectId, fetchBoards, t, tIssue]);

  const handleDeleteConfirm = useCallback(async () => {
    if (!deletingBoard) {
      return;
    }
    try {
      await deleteBoard(deletingBoard.board_id);
      if (readKanbanLastBoardId(activeProjectId) === deletingBoard.board_id) {
        writeKanbanLastBoardId(null, activeProjectId);
      }
      await fetchBoards();
      if (selectedBoard?.board_id === deletingBoard.board_id) {
        selectBoard(null);
      }
      toast.success(t('boardDeleted'));
    } catch {
      toast.error(t('deleteBoardError'));
    }
  }, [deletingBoard, fetchBoards, selectedBoard, selectBoard, activeProjectId, t]);

  const startDelete = useCallback(async (board: KanbanBoard) => {
    setDeletingBoard(board);
    setDeleteSummary(null);
    try {
      const summary = await getBoardSummary(board.board_id);
      setDeleteSummary(summary);
    } catch {
      // Summary fetch failed; dialog still works with static text
    }
  }, []);

  const deleteDescription = useCallback(() => {
    const name = deletingBoard?.name ?? '';
    if (!deleteSummary || deleteSummary.total_tasks === 0) {
      return t('deleteBoardConfirmDesc', { name });
    }
    const running = deleteSummary.task_counts['running'] ?? 0;
    if (running > 0) {
      return t('deleteBoardConfirmDescRunning', {
        name,
        total: deleteSummary.total_tasks,
        running,
      });
    }
    return t('deleteBoardConfirmDescWithTasks', {
      name,
      total: deleteSummary.total_tasks,
    });
  }, [deletingBoard, deleteSummary, t]);

  const startEdit = useCallback((board: KanbanBoard) => {
    setEditingBoard(board);
    setEditName(board.name);
    setEditDesc(board.description);
    setEditMaxConcurrent(board.settings.max_concurrent_tasks);
    setEditDefaultWorkdir(board.settings.default_workdir ?? '');
  }, []);

  const handleUpdate = useCallback(async () => {
    if (!editingBoard || !editName.trim()) {
      return;
    }
    try {
      await updateBoard(editingBoard.board_id, {
        name: editName.trim(),
        description: editDesc.trim(),
        max_concurrent_tasks: editMaxConcurrent,
        default_workdir: editDefaultWorkdir.trim() || null,
      });
      setEditingBoard(null);
      await fetchBoards();
      toast.success(t('boardUpdated'));
    } catch (error) {
      const issueKey = workspacePathIssueMessageKey(error);
      toast.error(issueKey ? tIssue(issueKey) : t('updateBoardError'));
    }
  }, [editingBoard, editName, editDesc, editMaxConcurrent, editDefaultWorkdir, fetchBoards, t, tIssue]);

  if (selectedBoard) {
    return <KanbanBoardView key={selectedBoard.board_id} board={selectedBoard} onBack={() => selectBoard(null)} />;
  }

  return (
    <div className="space-y-5">
      <div>
        <div className="flex items-center gap-2 mb-1">
          <span className="w-5 h-5 rounded bg-primary/10 text-primary flex items-center justify-center text-xs font-bold">
            K
          </span>
          <h2 className="text-base font-semibold">{t('sectionTitle')}</h2>
        </div>
        <p className="text-sm text-muted-foreground">{t('sectionDesc')}</p>
      </div>

      {/* Board list */}
      {loading ? (
        <div className="space-y-2">
          {[1, 2].map((i) => (
            <div key={i} className="h-16 rounded-lg bg-muted/30 animate-pulse" />
          ))}
        </div>
      ) : (
        <div className="space-y-2">
          {boards.map((board) =>
            editingBoard?.board_id === board.board_id ? (
              <div key={board.board_id} className="space-y-2 p-3 rounded-lg border bg-muted/20">
                <input
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  placeholder={t('boardNamePlaceholder')}
                  className="w-full text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
                  // oxlint-disable-next-line jsx-a11y/no-autofocus -- focus follows the user action that revealed this field
                  autoFocus
                />
                <input
                  value={editDesc}
                  onChange={(e) => setEditDesc(e.target.value)}
                  placeholder={t('boardDescPlaceholder')}
                  className="w-full text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
                />
                <div className="flex items-center gap-2">
                  <label className="text-xs text-muted-foreground whitespace-nowrap">{t('maxConcurrentTasks')}</label>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={editMaxConcurrent}
                    onChange={(e) => setEditMaxConcurrent(Number(e.target.value))}
                    className="w-20 text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
                <div className="flex items-center gap-2">
                  <label className="text-xs text-muted-foreground whitespace-nowrap">{t('defaultWorkdir')}</label>
                  <input
                    value={editDefaultWorkdir}
                    onChange={(e) => setEditDefaultWorkdir(e.target.value)}
                    placeholder={t('defaultWorkdirPlaceholder')}
                    className="flex-1 text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={handleUpdate}
                    className="text-sm px-3 py-1.5 rounded bg-primary text-primary-foreground hover:bg-primary/90"
                  >
                    {t('save')}
                  </button>
                  <button onClick={() => setEditingBoard(null)} className="text-sm px-3 py-1.5 rounded hover:bg-muted">
                    {t('cancel')}
                  </button>
                </div>
              </div>
            ) : (
              <div
                key={board.board_id}
                data-testid={`kanban-board-row-${board.board_id}`}
                className="group flex items-center justify-between gap-2 rounded-lg border transition-colors hover:border-primary/30 hover:bg-primary/5"
              >
                <button
                  type="button"
                  onClick={() => selectBoard(board)}
                  className="min-w-0 flex-1 cursor-pointer rounded-lg p-3 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary"
                >
                  <span className="block text-sm font-medium">{board.name}</span>
                  {board.description && (
                    <span className="mt-0.5 block text-xs text-muted-foreground">{board.description}</span>
                  )}
                </button>
                <div className={cn('flex items-center gap-1 pr-3 transition-all', REVEAL_ON_HOVER)}>
                  <button
                    type="button"
                    onClick={() => startEdit(board)}
                    className="text-xs px-1.5 py-0.5 rounded hover:bg-primary/10 text-muted-foreground hover:text-primary transition-colors"
                  >
                    {t('edit')}
                  </button>
                  <button
                    type="button"
                    onClick={() => startDelete(board)}
                    className="text-xs px-1.5 py-0.5 rounded hover:bg-destructive/10 text-muted-foreground hover:text-destructive-text transition-colors"
                  >
                    &times;
                  </button>
                </div>
              </div>
            ),
          )}

          {boards.length === 0 && !showCreate && (
            <div className="flex flex-col items-center text-center py-6 gap-3">
              <p className="text-sm text-muted-foreground">{t('noBoards')}</p>
              <button
                type="button"
                onClick={() => setShowCreate(true)}
                className="text-sm px-3 py-1.5 rounded bg-primary text-primary-foreground hover:bg-primary/90"
              >
                + {t('createBoard')}
              </button>
            </div>
          )}
        </div>
      )}

      {/* Create board form */}
      {showCreate ? (
        <div className="space-y-2 p-3 rounded-lg border bg-muted/20">
          <input
            value={newBoardName}
            onChange={(e) => setNewBoardName(e.target.value)}
            placeholder={t('boardNamePlaceholder')}
            className="w-full text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
            // oxlint-disable-next-line jsx-a11y/no-autofocus -- focus follows the user action that revealed this field
            autoFocus
          />
          <input
            value={newBoardDesc}
            onChange={(e) => setNewBoardDesc(e.target.value)}
            placeholder={t('boardDescPlaceholder')}
            className="w-full text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
          />
          <div className="flex items-center gap-2">
            <label className="text-xs text-muted-foreground whitespace-nowrap">{t('defaultWorkdir')}</label>
            <input
              value={newBoardWorkdir}
              onChange={(e) => setNewBoardWorkdir(e.target.value)}
              placeholder={t('defaultWorkdirPlaceholder')}
              className="flex-1 text-sm px-3 py-2 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
            />
          </div>
          <div className="flex gap-2">
            <button
              onClick={handleCreate}
              className="text-sm px-3 py-1.5 rounded bg-primary text-primary-foreground hover:bg-primary/90"
            >
              {t('create')}
            </button>
            <button
              onClick={() => {
                setShowCreate(false);
                setNewBoardName('');
                setNewBoardDesc('');
                setNewBoardWorkdir('');
              }}
              className="text-sm px-3 py-1.5 rounded hover:bg-muted"
            >
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : (
        <button
          onClick={() => setShowCreate(true)}
          className="flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground transition-colors"
        >
          + {t('createBoard')}
        </button>
      )}

      <ConfirmDialog
        open={!!deletingBoard}
        onOpenChange={(open) => {
          if (!open) {
            setDeletingBoard(null);
            setDeleteSummary(null);
          }
        }}
        title={t('deleteBoardConfirmTitle')}
        description={deleteDescription()}
        confirmText={t('delete')}
        cancelText={t('cancel')}
        variant="destructive"
        onConfirm={handleDeleteConfirm}
      />
    </div>
  );
}
