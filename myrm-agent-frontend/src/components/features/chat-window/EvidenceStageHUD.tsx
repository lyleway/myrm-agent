'use client';

/**
 * [INPUT]
 * - @/store/chat/types::ProgressItem (POS: Progress step with tool execution metadata)
 * - @/components/features/icons/PremiumIcons (POS: Premium status icons)
 * - next-intl::useTranslations (POS: i18n support)
 * - message-box/progress-steps/utils::getDisplayStatus, getStatusLabelKey (POS: How a step's outcome is named and toned)
 *
 * [OUTPUT]
 * - EvidenceStageHUD: Visual four-state stage progression bar (Prepared -> Executing -> Observed -> Verified)
 *   with interactive evidence snapshot drawer.
 *
 * [POS]
 * Renders the deterministic "Evidence Before Claims" execution HUD for chat runs.
 * Decouples model claims from verified runtime evidence.
 */

import React, { memo, useState, useMemo, useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';
import { getDisplayStatus, getStatusLabelKey } from '@/components/features/message-box/progress-steps/utils';
import type { ProgressItem } from '@/store/chat/types/progress';
import {
  IconBrain,
  IconCheckCircle,
  IconChevronDown,
  IconChevronUp,
  IconClock,
  IconLoader,
  IconPlay,
  IconShieldAlert,
  IconWrench,
  IconXCircle,
} from '@/components/features/icons/PremiumIcons';

export type EvidenceStageKey = 'prepared' | 'executing' | 'observed' | 'verified';
export type StageStatus = 'pending' | 'running' | 'success' | 'warning' | 'error' | 'unverified';

interface EvidenceStageSummary {
  key: EvidenceStageKey;
  status: StageStatus;
  label: string;
  detail: string;
  itemCount: number;
  durationMs: number;
}

interface EvidenceStageHUDProps {
  steps?: ProgressItem[];
  loading?: boolean;
  className?: string;
  defaultExpanded?: boolean;
}

const VERIFY_TOOL_REGEX = /(test|pytest|check|verify|lint|typecheck|eval|audit|assertion)/i;

/**
 * Whether the run ended on its own. A stopped run leaves the steps it interrupted without a status as well, so
 * only a run that is neither streaming nor cancelled can tell a step with no status from one that went well.
 */
const hasSettled = (steps: ProgressItem[], loading: boolean): boolean =>
  !loading && !steps.some((s) => s.status === 'cancelled');

/**
 * Whether a step ended without failing. The stream gives a step a status only when it fails or when the last
 * `tool_end` closes it, so in a settled run a step with none is a step that went well (the drawer says "done").
 */
const isStepDone = (step: ProgressItem, settled: boolean): boolean =>
  step.status === 'success' || (settled && !step.status && !step.error);

/** A step whose outcome is on record: it ended without failing, or it left output or a duration behind. */
const isStepObserved = (step: ProgressItem, settled: boolean): boolean =>
  isStepDone(step, settled) || Boolean(step.stdout) || (step.duration_ms ?? 0) > 0;

const OUTCOME_TONES = {
  success: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
  error: 'bg-rose-500/10 text-rose-600 dark:text-rose-400',
  warning: 'bg-amber-500/10 text-amber-600 dark:text-amber-400',
} as const;

/**
 * How an evidence step ended, in the words and tone the step list uses (a refused call is a warning, not a crash).
 * A step with no status is running while the turn streams, done once the run settled, and cut short by a stop.
 */
const StepOutcome = memo<{ step: ProgressItem; loading: boolean; settled: boolean }>(({ step, loading, settled }) => {
  const tSteps = useTranslations('progressSteps');
  const status = getDisplayStatus(step);
  const silentLabelKey = loading ? 'statusLabels.running' : settled ? 'statusLabels.done' : 'statusLabels.cancelled';
  const labelKey = getStatusLabelKey(step) ?? silentLabelKey;
  const tone = status === 'success' || status === 'error' || status === 'warning' ? OUTCOME_TONES[status] : null;
  return (
    <span className={cn('px-1.5 py-0.2 rounded font-medium', tone ?? 'bg-muted text-muted-foreground')}>
      {tSteps(labelKey)}
    </span>
  );
});
StepOutcome.displayName = 'StepOutcome';

export const EvidenceStageHUD = memo<EvidenceStageHUDProps>(
  ({ steps = [], loading = false, className = '', defaultExpanded = false }) => {
    const t = useTranslations('evidenceStageHUD');
    const tSteps = useTranslations('progressSteps');
    const [expanded, setExpanded] = useState(defaultExpanded);
    const [selectedStage, setSelectedStage] = useState<EvidenceStageKey | null>(null);

    const toggleExpand = useCallback(() => {
      setExpanded((prev) => !prev);
    }, []);

    const handleStageClick = useCallback((stageKey: EvidenceStageKey) => {
      setExpanded(true);
      setSelectedStage((prev) => (prev === stageKey ? null : stageKey));
    }, []);

    const derivedStages = useMemo(() => {
      if (!steps || steps.length === 0) {
        return null;
      }

      const settled = hasSettled(steps, loading);
      const toolSteps = steps.filter((s) => s.tool_name);
      const verifySteps = toolSteps.filter((s) => s.tool_name && VERIFY_TOOL_REGEX.test(s.tool_name));

      const totalDuration = steps.reduce((sum, s) => sum + (s.duration_ms || s.elapsed_ms || 0), 0);
      const hasError = steps.some((s) => {
        const status = getDisplayStatus(s);
        return status === 'error' || (Boolean(s.error) && status !== 'warning');
      });
      const hasWarning = steps.some((s) => getDisplayStatus(s) === 'warning' || s.fault_side);

      // 1. Prepared Stage: any step means the run is under way; the stage has no evidence rows of its own.
      const prepSummary: EvidenceStageSummary = {
        key: 'prepared',
        status: 'success',
        label: t('stages.prepared.label'),
        detail: t('stages.prepared.ready'),
        itemCount: 0,
        durationMs: 0,
      };

      // 2. Executing Stage
      let execStatus: StageStatus = 'pending';
      if (loading) {
        execStatus = 'running';
      } else if (toolSteps.length > 0) {
        execStatus = hasError ? 'error' : hasWarning ? 'warning' : 'success';
      } else if (steps.length > 0) {
        execStatus = 'success';
      }
      const execSummary: EvidenceStageSummary = {
        key: 'executing',
        status: execStatus,
        label: t('stages.executing.label'),
        detail: loading ? t('stages.executing.running') : t('stages.executing.completed', { count: toolSteps.length }),
        itemCount: toolSteps.length,
        durationMs: totalDuration,
      };

      // 3. Observed Stage
      let obsStatus: StageStatus = 'pending';
      const finishedTools = toolSteps.filter((s) => isStepObserved(s, settled));
      if (finishedTools.length > 0) {
        obsStatus = 'success';
      } else if (toolSteps.length > 0 && !loading) {
        obsStatus = hasError ? 'error' : 'warning';
      }
      const obsSummary: EvidenceStageSummary = {
        key: 'observed',
        status: obsStatus,
        label: t('stages.observed.label'),
        detail:
          finishedTools.length > 0
            ? t('stages.observed.evidenceCaptured', { count: finishedTools.length })
            : t('stages.observed.pending'),
        itemCount: finishedTools.length,
        durationMs: totalDuration,
      };

      // 4. Verified Stage
      let verStatus: StageStatus = 'unverified';
      if (verifySteps.length > 0) {
        const allVerifyPassed = verifySteps.every((s) => isStepDone(s, settled) && !s.error);
        if (loading) {
          verStatus = 'running';
        } else {
          verStatus = allVerifyPassed ? 'success' : 'error';
        }
      }
      const verSummary: EvidenceStageSummary = {
        key: 'verified',
        status: verStatus,
        label: t('stages.verified.label'),
        detail:
          verifySteps.length > 0
            ? verStatus === 'success'
              ? t('stages.verified.passed', { count: verifySteps.length })
              : t('stages.verified.failed')
            : t('stages.verified.unverified'),
        itemCount: verifySteps.length,
        durationMs: verifySteps.reduce((sum, s) => sum + (s.duration_ms || s.elapsed_ms || 0), 0),
      };

      return {
        stages: [prepSummary, execSummary, obsSummary, verSummary],
        toolSteps,
        totalDuration,
        settled,
      };
    }, [steps, loading, t]);

    if (!derivedStages) {
      return null;
    }

    const renderStatusBadge = (status: StageStatus) => {
      switch (status) {
        case 'running':
          return <IconLoader className="w-3 h-3 text-blue-500 animate-spin shrink-0" />;
        case 'success':
          return <IconCheckCircle className="w-3 h-3 text-emerald-500 dark:text-emerald-400 shrink-0" />;
        case 'warning':
          return <IconShieldAlert className="w-3 h-3 text-amber-500 dark:text-amber-400 shrink-0" />;
        case 'error':
          return <IconXCircle className="w-3 h-3 text-rose-500 dark:text-rose-400 shrink-0" />;
        case 'unverified':
          return <span className="w-1.5 h-1.5 rounded-full bg-muted-foreground/40 shrink-0" />;
        default:
          return <span className="w-1.5 h-1.5 rounded-full bg-muted-foreground/30 shrink-0" />;
      }
    };

    const getStagePillClass = (stage: EvidenceStageSummary) => {
      const isSelected = selectedStage === stage.key;
      const base =
        'flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-all cursor-pointer border';

      if (isSelected) {
        return cn(base, 'ring-2 ring-primary/40 border-primary bg-primary/10 text-foreground shadow-sm');
      }

      switch (stage.status) {
        case 'running':
          return cn(base, 'bg-blue-500/10 text-blue-600 dark:text-blue-400 border-blue-500/30 animate-pulse');
        case 'success':
          return cn(
            base,
            'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/20 hover:bg-emerald-500/20',
          );
        case 'warning':
          return cn(
            base,
            'bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/20 hover:bg-amber-500/20',
          );
        case 'error':
          return cn(base, 'bg-rose-500/10 text-rose-700 dark:text-rose-400 border-rose-500/20 hover:bg-rose-500/20');
        case 'unverified':
          return cn(base, 'bg-muted/40 text-muted-foreground border-border/40 hover:bg-muted/60');
        default:
          return cn(base, 'bg-background/60 text-muted-foreground border-border/40 hover:bg-muted/30');
      }
    };

    const filteredEvidenceSteps = selectedStage
      ? derivedStages.toolSteps.filter((s) => {
          if (selectedStage === 'verified') {
            return VERIFY_TOOL_REGEX.test(s.tool_name || '');
          }
          if (selectedStage === 'observed') {
            return isStepObserved(s, derivedStages.settled);
          }
          return selectedStage === 'executing';
        })
      : derivedStages.toolSteps;

    return (
      <div
        data-testid="evidence-stage-hud"
        className={cn(
          'rounded-xl border border-border/50 bg-background/80 dark:bg-muted/10 p-2.5 transition-all text-xs space-y-2 mb-2',
          className,
        )}
      >
        {/* 顶部胶囊条 */}
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-1.5 flex-wrap">
            {derivedStages.stages.map((stage) => (
              <button
                key={stage.key}
                type="button"
                data-testid={`evidence-stage-${stage.key}`}
                onClick={() => handleStageClick(stage.key)}
                className={getStagePillClass(stage)}
                title={`${stage.label}: ${stage.detail}`}
              >
                {renderStatusBadge(stage.status)}
                <span>{stage.label}</span>
                {stage.itemCount > 0 && <span className="text-[10px] opacity-70 ml-0.5">({stage.itemCount})</span>}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2 text-muted-foreground ml-auto">
            {derivedStages.totalDuration > 0 && (
              <span className="flex items-center gap-1 text-[11px]">
                <IconClock className="w-3 h-3 text-muted-foreground/70" />
                <span>
                  {derivedStages.totalDuration >= 1000
                    ? `${(derivedStages.totalDuration / 1000).toFixed(1)}s`
                    : `${derivedStages.totalDuration}ms`}
                </span>
              </span>
            )}

            <button
              type="button"
              data-testid="evidence-hud-toggle"
              onClick={toggleExpand}
              className="p-1 rounded-md hover:bg-muted text-muted-foreground hover:text-foreground transition-colors"
              title={expanded ? t('collapse') : t('expand')}
            >
              {expanded ? <IconChevronUp className="w-3.5 h-3.5" /> : <IconChevronDown className="w-3.5 h-3.5" />}
            </button>
          </div>
        </div>

        {/* 证据快照抽屉 (Evidence Snapshot Drawer) */}
        {expanded && (
          <div
            data-testid="evidence-snapshot-drawer"
            className="mt-2 pt-2 border-t border-border/40 space-y-2 animate-in fade-in slide-in-from-top-1 duration-150"
          >
            <div className="flex items-center justify-between text-[11px] text-muted-foreground px-1">
              <span className="font-medium text-foreground">
                {selectedStage
                  ? t(`drawer.title_${selectedStage}` as 'drawer.title_observed')
                  : t('drawer.allEvidence')}
              </span>
              <span>{t('drawer.itemCount', { count: filteredEvidenceSteps.length })}</span>
            </div>

            <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
              {filteredEvidenceSteps.length === 0 ? (
                <div className="py-3 text-center text-muted-foreground text-[11px]">{t('drawer.empty')}</div>
              ) : (
                filteredEvidenceSteps.map((step, idx) => (
                  <div
                    key={`${step.tool_call_id || step.step_key || idx}`}
                    data-testid="evidence-step-card"
                    className="rounded-lg border border-border/40 bg-muted/20 p-2 text-[11px] space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 font-medium text-foreground truncate">
                        <IconWrench className="w-3 h-3 text-primary/70 shrink-0" />
                        <span className="truncate">{step.tool_name || step.step_key}</span>
                        {step.fault_side && step.fault_side !== 'unknown' && (
                          <span className="text-[9px] px-1.5 py-0.2 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400">
                            {tSteps(`faultSides.${step.fault_side}`)}
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-2 shrink-0 text-muted-foreground text-[10px]">
                        {(step.duration_ms ?? step.elapsed_ms ?? 0) > 0 && (
                          <span>{step.duration_ms ?? step.elapsed_ms}ms</span>
                        )}
                        <StepOutcome step={step} loading={loading} settled={derivedStages.settled} />
                      </div>
                    </div>

                    {step.reason && (
                      <p className="text-muted-foreground text-[10px] leading-relaxed line-clamp-2">{step.reason}</p>
                    )}

                    {step.stdout && (
                      <div className="mt-1 font-mono text-[10px] bg-background/80 dark:bg-black/40 border border-border/30 rounded p-1.5 text-foreground/80 overflow-x-auto max-h-20 whitespace-pre-wrap">
                        {step.stdout.slice(0, 300)}
                        {step.stdout.length > 300 && '...'}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    );
  },
);

EvidenceStageHUD.displayName = 'EvidenceStageHUD';
export default EvidenceStageHUD;
