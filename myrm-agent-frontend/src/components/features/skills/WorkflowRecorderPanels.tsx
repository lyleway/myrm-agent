'use client';

/**
 * [INPUT]
 * next-intl::useTranslations (POS: i18n, 文案取自 `skills.workflowRecorder`)
 * @/services/skill/recorder::WorkflowIntentPlan,WorkflowPlanStep (POS: 桌面录制意图计划 DTO)
 *
 * [OUTPUT]
 * RecordingStatusPanel: 录制中视图（采集状态、已采事件数、权限/不支持提示、轨迹截断提示）。
 * PlanReviewPanel: 计划审阅视图（步骤标题与描述可改，可增删步骤）。
 *
 * [POS]
 * WorkflowRecorderModal 的展示分片；状态与网络请求留在弹窗里，这里只渲染并回调。
 */

import React from 'react';
import { useTranslations } from 'next-intl';
import { AlertTriangle, ListChecks, Plus, Trash2, Video } from 'lucide-react';
import type { WorkflowIntentPlan, WorkflowPlanStep } from '@/services/skill/recorder';

interface RecordingStatusPanelProps {
  captureActive: boolean;
  captureIssue: 'permission' | 'unsupported' | null;
  eventCount: number;
  eventsDropped: number;
}

export const RecordingStatusPanel: React.FC<RecordingStatusPanelProps> = ({
  captureActive,
  captureIssue,
  eventCount,
  eventsDropped,
}) => {
  const t = useTranslations('skills.workflowRecorder');
  return (
    <div className="space-y-4 py-4">
      <div className="text-center">
        <div className="inline-flex p-4 rounded-full bg-primary/10 text-primary">
          <Video className="h-8 w-8" />
        </div>
        <h4 className="font-medium text-foreground mt-3">
          {captureActive ? t('recordingActive') : t('captureUnavailableTitle')}
        </h4>
        {captureActive && (
          <p className="text-xs text-muted-foreground mt-1">{t('captureEventsCaptured', { count: eventCount })}</p>
        )}
        {captureActive && captureIssue === null && (
          <p className="text-xs text-muted-foreground/80 mt-1">{t('captureHint')}</p>
        )}
      </div>

      {/* An issue is shown whenever capture reports one, so a paused-but-waiting capture
          still tells the user that access must be granted. */}
      {captureIssue !== null && (
        <div className="flex items-start gap-2 p-3 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-900 dark:text-amber-200 text-xs leading-relaxed">
          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
          <span>{captureIssue === 'permission' ? t('capturePermissionNotice') : t('captureUnsupportedNotice')}</span>
        </div>
      )}

      {/* A clipped trace must be stated explicitly: the resulting skill would silently
          be missing its opening steps, which is impossible to notice after publishing. */}
      {eventsDropped > 0 && (
        <div className="flex items-start gap-2 p-3 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-900 dark:text-amber-200 text-xs leading-relaxed">
          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
          <span>{t('captureTraceTruncatedNotice', { count: eventsDropped })}</span>
        </div>
      )}
    </div>
  );
};

interface PlanReviewPanelProps {
  plan: WorkflowIntentPlan;
  onChange: (plan: WorkflowIntentPlan) => void;
}

export const PlanReviewPanel: React.FC<PlanReviewPanelProps> = ({ plan, onChange }) => {
  const t = useTranslations('skills.workflowRecorder');

  const updateStep = (idx: number, patch: Partial<WorkflowPlanStep>) => {
    const steps = [...plan.steps];
    steps[idx] = { ...steps[idx], ...patch };
    onChange({ ...plan, steps });
  };

  const deleteStep = (idx: number) => {
    onChange({ ...plan, steps: plan.steps.filter((_, i) => i !== idx) });
  };

  const addStep = () => {
    const newStep: WorkflowPlanStep = {
      step_id: `step-${plan.steps.length + 1}`,
      title: 'New Custom Action',
      description: 'Execute intermediate validation or transformation',
      tool_hint: 'shell_execute',
    };
    onChange({ ...plan, steps: [...plan.steps, newStep] });
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h4 className="text-sm font-semibold text-foreground flex items-center gap-2">
          <ListChecks className="h-4 w-4 text-primary" />
          {t('reviewStepsTitle')}
        </h4>
        <button
          type="button"
          onClick={addStep}
          className="inline-flex items-center gap-1 text-xs px-2.5 py-1 rounded-lg bg-primary/10 text-primary hover:bg-primary/20 transition"
        >
          <Plus className="h-3.5 w-3.5" />
          {t('addStep')}
        </button>
      </div>

      <div className="space-y-3">
        {plan.steps.map((s, idx) => (
          <div key={s.step_id} className="p-3 rounded-lg border border-border bg-muted/20 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-mono font-bold text-muted-foreground">#{idx + 1}</span>
              <input
                type="text"
                value={s.title}
                onChange={(e) => updateStep(idx, { title: e.target.value })}
                className="flex-1 rounded border border-border bg-background px-2.5 py-1 text-xs font-medium focus:outline-none focus:ring-1 focus:ring-primary"
              />
              <button
                type="button"
                onClick={() => deleteStep(idx)}
                className="text-muted-foreground hover:text-destructive-text p-1 rounded transition"
                aria-label={t('deleteStep')}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
            <textarea
              value={s.description}
              onChange={(e) => updateStep(idx, { description: e.target.value })}
              rows={2}
              className="w-full rounded border border-border bg-background px-2.5 py-1 text-xs text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary resize-none"
            />
          </div>
        ))}
      </div>
    </div>
  );
};
