
/**
 * [INPUT]
 * @/services/memory/commandCenter::MemoryCommandCenterResponse (POS: Frontend Personal Brain Command Center client)
 * @/services/memory/consolidationUndo::ConsolidationUndoSummary (POS: 记忆自动整理撤销客户端)
 * ./memoryDoctorModel::DoctorExecutableAction (POS: Memory Doctor 面板可派发的医生动作)
 * ./memoryCommandCenterFormat::translateRecordStatus (POS: 个人大脑指挥中心面板共用的枚举守卫与文案格式化)
 *
 * [OUTPUT]
 * GovernanceRow: 待审批记忆行与批准 / 拒绝动作。
 * MigrationPanel: 迁移覆盖、适配器就绪度与 missing 状态的迁移向导入口。
 * ConsolidationUndoCard: 最近一次记忆自动整理的摘要与一键撤销。
 *
 * [POS]
 * 个人大脑指挥中心的治理动作行、迁移覆盖与适配器状态面板，以及自动整理撤销卡片。
 */

import { cn } from '@/lib/utils/classnameUtils';
import type { MemoryCommandCenterResponse, MemoryCommandGovernanceItem } from '@/services/memory/commandCenter';
import type { ConsolidationUndoSummary } from '@/services/memory/consolidationUndo';
import type { DoctorExecutableAction } from './memoryDoctorModel';
import {
  isCoverageStatus,
  translateMemoryType,
  translateRecordStatus,
  type MemoryTranslation,
} from './memoryCommandCenterFormat';

export const GovernanceRow = ({
  item,
  t,
  actionId,
  onAction,
}: {
  item: MemoryCommandGovernanceItem;
  t: MemoryTranslation;
  actionId: string | null;
  onAction: (item: MemoryCommandGovernanceItem, action: 'approve' | 'reject') => void;
}) => (
  <div className="rounded-lg border border-border/50 bg-accent/20 p-3">
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <div className="truncate text-sm font-medium text-foreground">{translateMemoryType(item.title, t)}</div>
        <div className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">{item.description}</div>
      </div>
      <span className="rounded-full border border-amber-500/20 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-700 dark:text-amber-300">
        {translateRecordStatus(item.status, t)}
      </span>
    </div>
    <div className="mt-3 flex flex-wrap gap-2">
      {(['approve', 'reject'] as const).map((action) =>
        item.available_actions.includes(action) ? (
          <button
            key={action}
            type="button"
            disabled={actionId === `${item.target_kind}:${item.id}:${action}`}
            onClick={() => onAction(item, action)}
            className="rounded-full border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-accent disabled:opacity-60"
          >
            {t(`commandCenter.actions.${action}`)}
          </button>
        ) : null,
      )}
    </div>
  </div>
);

export const MigrationPanel = ({
  snapshot,
  t,
  actionId,
  onDoctorAction,
  onRollbackImport,
  onOpenMigrationWizard,
}: {
  snapshot: MemoryCommandCenterResponse;
  t: MemoryTranslation;
  actionId: string | null;
  onDoctorAction: (action: DoctorExecutableAction) => void;
  onRollbackImport: (importBatchId: string) => void;
  onOpenMigrationWizard: (source: string) => void;
}) => {
  const status = isCoverageStatus(snapshot.migration.coverage_status)
    ? snapshot.migration.coverage_status
    : 'not_tracked';
  const importBatchId = snapshot.migration.last_import_batch_id;
  const rollbackActionId = importBatchId ? `migration:rollback:${importBatchId}` : '';
  const rollbackPreviewActionId = importBatchId ? `migration:rollback-preview:${importBatchId}` : '';
  const rollbackBusy = actionId === rollbackActionId || actionId === rollbackPreviewActionId;
  const manifestSources = snapshot.migration.source_manifest ?? [];
  return (
    <div className="rounded-lg border border-border/50 bg-accent/20 p-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="text-sm font-medium text-foreground">{t(`commandCenter.coverageStatus.${status}`)}</div>
        <button
          type="button"
          onClick={() => onOpenMigrationWizard('')}
          className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-accent"
        >
          {t('commandCenter.migrationOpenWizard')}
        </button>
      </div>
      <div className="mt-2 grid gap-2 text-xs text-muted-foreground sm:grid-cols-2">
        <span>{t('commandCenter.trackedImports', { count: snapshot.migration.tracked_imports })}</span>
        <span>{t('commandCenter.unmappedItems', { count: snapshot.migration.unmapped_items })}</span>
        <span>{t('commandCenter.importCleanupPending', { count: snapshot.migration.cleanup_pending_sessions })}</span>
        <span>
          {t('commandCenter.importCleanupRetained', {
            count:
              snapshot.migration.cleanup_confirmed_sessions +
              snapshot.migration.cleanup_expired_sessions +
              snapshot.migration.cleanup_rolled_back_sessions,
            days: snapshot.migration.cleanup_retention_days,
          })}
        </span>
      </div>
      <div className="mt-3 space-y-1.5">
        <div className="text-xs font-medium text-foreground">{t('commandCenter.migrationSourcesTitle')}</div>
        <div className="flex flex-wrap gap-1.5">
          {manifestSources.map((entry) => (
            <button
              key={entry.id}
              type="button"
              onClick={() => onOpenMigrationWizard(entry.id)}
              className="rounded-full border border-border bg-background px-2 py-0.5 text-[11px] text-foreground transition-colors hover:bg-accent"
            >
              {entry.display_name}
            </button>
          ))}
        </div>
      </div>
      {(snapshot.migration.verification_recommended || importBatchId) && (
        <div className="mt-3 rounded-lg border border-border/60 bg-background/70 p-3">
          <div className="text-xs font-medium text-foreground">{t('commandCenter.importPostVerifyTitle')}</div>
          <div className="mt-1 text-xs leading-5 text-muted-foreground">{t('commandCenter.importPostVerifyDesc')}</div>
          {importBatchId && (
            <>
              <div className="mt-2 truncate text-[11px] text-muted-foreground">
                {t('commandCenter.lastImportBatch', { batch: importBatchId })}
              </div>
              {snapshot.migration.last_import_diagnostic_status && (
                <div className="mt-1 truncate text-[11px] text-muted-foreground">
                  {t('commandCenter.lastImportDiagnostic', {
                    status: snapshot.migration.last_import_diagnostic_status,
                  })}
                </div>
              )}
              {snapshot.migration.last_import_readiness_status && (
                <div className="mt-1 truncate text-[11px] text-muted-foreground">
                  {t('commandCenter.lastImportReadiness', {
                    status: t(`commandCenter.readinessStatus.${snapshot.migration.last_import_readiness_status}`),
                  })}
                </div>
              )}
              {snapshot.migration.last_import_first_turn_outcome && (
                <div className="mt-1 truncate text-[11px] text-muted-foreground">
                  {t('commandCenter.lastImportFirstTurn', {
                    outcome: t(`commandCenter.firstTurnOutcome.${snapshot.migration.last_import_first_turn_outcome}`),
                  })}
                </div>
              )}
            </>
          )}
          <div className="mt-3 flex flex-col gap-2 sm:flex-row">
            <button
              type="button"
              onClick={() => onDoctorAction('run_diagnostics')}
              disabled={actionId === 'diagnostics:run_diagnostics'}
              className="rounded-lg border border-border bg-background px-3 py-2 text-xs font-medium text-foreground transition-colors hover:bg-accent disabled:opacity-60"
            >
              {actionId === 'diagnostics:run_diagnostics'
                ? t('commandCenter.verifyingImport')
                : t('commandCenter.verifyImport')}
            </button>
            {importBatchId && (
              <button
                type="button"
                onClick={() => onRollbackImport(importBatchId)}
                disabled={rollbackBusy}
                className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs font-medium text-destructive-text transition-colors hover:bg-destructive/10 disabled:opacity-60"
              >
                {rollbackBusy ? t('commandCenter.rollingBackImport') : t('commandCenter.rollbackImport')}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

export const ConsolidationUndoCard = ({
  summary,
  t,
  loading,
  onUndo,
}: {
  summary: ConsolidationUndoSummary;
  t: MemoryTranslation;
  loading: boolean;
  onUndo: () => void;
}) => {
  const timeLabel = new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(summary.recorded_at));
  // An undo leaves alone what the user changed since, so there is nothing to do once that is all of it.
  const canUndo = summary.conflict_count < summary.change_count;

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-border/50 bg-accent/20 p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-medium text-foreground">{t('commandCenter.consolidationLastRun')}</span>
          <span className="text-[11px] text-muted-foreground">{timeLabel}</span>
        </div>
        <p className="mt-1 text-xs leading-5 text-muted-foreground">
          {t('commandCenter.consolidationBreakdown', {
            merged: summary.merged,
            corrected: summary.corrected,
            updated: summary.updated,
          })}
        </p>
        <div className="mt-2 flex items-center gap-2 text-[11px] text-muted-foreground">
          <span>{t('commandCenter.consolidationAffected', { count: summary.change_count })}</span>
          {summary.conflict_count > 0 && (
            <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-amber-600 dark:text-amber-400">
              {t('commandCenter.consolidationConflict', { count: summary.conflict_count })}
            </span>
          )}
        </div>
      </div>
      <button
        type="button"
        onClick={onUndo}
        disabled={loading || !canUndo}
        className={cn(
          'w-full rounded-lg border px-3 py-2 text-xs font-medium transition-colors disabled:opacity-60',
          canUndo
            ? 'border-amber-500/30 bg-amber-500/10 text-amber-700 hover:bg-amber-500/20 dark:text-amber-400'
            : 'border-border bg-background text-muted-foreground',
        )}
      >
        {loading
          ? t('commandCenter.consolidationUndoing')
          : canUndo
            ? t('commandCenter.consolidationUndoBtn')
            : t('commandCenter.consolidationUndoUnavailable')}
      </button>
    </div>
  );
};
