'use client';

/**
 * KanbanInlineAddForm — Two variants of the create-task form embedded in a
 * column footer: a lightweight TRIAGE one (title-only) and a full READY one
 * (title + body + deps + criteria + agent + attachments).
 *
 * [INPUT]
 * - @/services/agent::AgentListItem (POS: Agent list for the assignment dropdown.)
 * - ./KanbanExecutorFields (POS: who runs the task: the built-in worker or an external agent.)
 * - ./KanbanRepoFields (POS: where the task works: working folder, branch and further repositories.)
 * - ./KanbanAttachmentField, ./useKanbanAttachmentUpload (POS: attaching files by picking or pasting them.)
 *
 * [OUTPUT]
 * - Default export <KanbanInlineAddForm /> — controlled inline form.
 *
 * [POS]
 * Shared inline add form for the TRIAGE and READY columns. Single source of
 * truth for create-task UX so both columns stay in visual lockstep.
 */

import { useCallback } from 'react';
import { useTranslations } from 'next-intl';
import type { ExternalPermissionMode, KanbanTask } from '@/services/kanban';
import type { AgentListItem } from '@/services/agent';
import { TIMEOUT_PRESETS } from './kanban-styles';
import KanbanAttachmentField from './KanbanAttachmentField';
import KanbanExecutorFields, { type KanbanModelOption } from './KanbanExecutorFields';
import KanbanRepoFields, { type KanbanRepoFieldsProps } from './KanbanRepoFields';
import { KanbanSkillPicker } from './KanbanSkillPicker';
import { useKanbanAttachmentUpload, type KanbanAttachment } from './useKanbanAttachmentUpload';

type Variant = 'triage' | 'ready';

interface KanbanInlineAddFormProps {
  variant: Variant;
  title: string;
  description: string;
  selectedDeps: string[];
  showDepPicker: boolean;
  showCriteria: boolean;
  criteria: string;
  agentId: string;
  modelOverride: string;
  skills: string;
  maxRuntimeSeconds: number | null;
  repoFields: KanbanRepoFieldsProps;
  goalMode: boolean;
  goalMaxTurns: number | null;
  externalAgent: string;
  externalMode: ExternalPermissionMode;
  requireApproval: boolean;
  agents: AgentListItem[];
  enabledModels: KanbanModelOption[];
  allTasks: KanbanTask[];
  attachments: KanbanAttachment[];
  onAttachmentsChange: (attachments: KanbanAttachment[]) => void;
  onTitleChange: (value: string) => void;
  onDescriptionChange: (value: string) => void;
  onSelectedDepsToggle: (taskId: string) => void;
  onShowDepPickerToggle: () => void;
  onShowCriteriaToggle: () => void;
  onCriteriaChange: (value: string) => void;
  onAgentIdChange: (value: string) => void;
  onModelOverrideChange: (value: string) => void;
  onSkillsChange: (value: string) => void;
  onMaxRuntimeChange: (value: number | null) => void;
  onGoalModeChange: (value: boolean) => void;
  onGoalMaxTurnsChange: (value: number | null) => void;
  onExternalAgentChange: (value: string) => void;
  onExternalModeChange: (mode: ExternalPermissionMode) => void;
  onRequireApprovalChange: (value: boolean) => void;
  onSubmit: () => void;
  onCancel: () => void;
}

export default function KanbanInlineAddForm({
  variant,
  title,
  description,
  selectedDeps,
  showDepPicker,
  showCriteria,
  criteria,
  agentId,
  modelOverride,
  skills,
  maxRuntimeSeconds,
  repoFields,
  goalMode,
  goalMaxTurns,
  externalAgent,
  externalMode,
  requireApproval,
  agents,
  enabledModels,
  allTasks,
  attachments,
  onAttachmentsChange,
  onTitleChange,
  onDescriptionChange,
  onSelectedDepsToggle,
  onShowDepPickerToggle,
  onShowCriteriaToggle,
  onCriteriaChange,
  onAgentIdChange,
  onModelOverrideChange,
  onSkillsChange,
  onMaxRuntimeChange,
  onGoalModeChange,
  onGoalMaxTurnsChange,
  onExternalAgentChange,
  onExternalModeChange,
  onRequireApprovalChange,
  onSubmit,
  onCancel,
}: KanbanInlineAddFormProps) {
  const t = useTranslations('kanban');

  const handleSubmit = useCallback(() => {
    if (!title.trim()) {
      return;
    }
    onSubmit();
  }, [title, onSubmit]);

  const { formRef, handleFileUpload, removeAttachment } = useKanbanAttachmentUpload({
    attachments,
    onAttachmentsChange,
  });

  if (variant === 'triage') {
    return (
      <div className="flex flex-col gap-1.5">
        <input
          value={title}
          onChange={(e) => onTitleChange(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
          placeholder={t('triageIdeaPlaceholder')}
          className="text-sm px-2 py-1.5 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-purple-500"
          // oxlint-disable-next-line jsx-a11y/no-autofocus -- focus follows the user action that revealed this field
          autoFocus
        />
        <p className="text-[10px] text-muted-foreground italic">{t('triageHelpHint')}</p>
        <div className="flex gap-1">
          <button
            onClick={handleSubmit}
            className="text-xs px-2 py-1 rounded bg-purple-500 text-white hover:bg-purple-600 transition-colors"
          >
            {t('add')}
          </button>
          <button onClick={onCancel} className="text-xs px-2 py-1 rounded hover:bg-muted">
            {t('cancel')}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div ref={formRef} className="flex flex-col gap-1.5">
      <input
        value={title}
        onChange={(e) => onTitleChange(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
        placeholder={t('taskTitlePlaceholder')}
        className="text-sm px-2 py-1.5 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
        // oxlint-disable-next-line jsx-a11y/no-autofocus -- focus follows the user action that revealed this field
        autoFocus
      />
      <input
        value={description}
        onChange={(e) => onDescriptionChange(e.target.value)}
        placeholder={t('taskDescPlaceholder')}
        className="text-xs px-2 py-1 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
      />

      <div>
        <button
          onClick={onShowDepPickerToggle}
          className="text-[10px] text-primary/70 hover:text-primary transition-colors"
        >
          {showDepPicker ? t('hideDeps') : `+ ${t('addDep')}`}
          {selectedDeps.length > 0 && (
            <span className="ml-1 px-1 py-0.5 rounded bg-primary/10 text-primary">{selectedDeps.length}</span>
          )}
        </button>
        {showDepPicker && (
          <div className="mt-1 max-h-20 overflow-y-auto rounded border bg-muted/20 p-1">
            {allTasks.length === 0 ? (
              <p className="text-[10px] text-muted-foreground p-1">{t('noAvailableDeps')}</p>
            ) : (
              allTasks.map((tk) => (
                <label
                  key={tk.task_id}
                  className="flex items-center gap-1.5 text-[10px] px-1.5 py-0.5 rounded hover:bg-primary/10 cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={selectedDeps.includes(tk.task_id)}
                    onChange={() => onSelectedDepsToggle(tk.task_id)}
                    className="rounded border-muted-foreground/30"
                  />
                  <span className="truncate">{tk.title}</span>
                </label>
              ))
            )}
          </div>
        )}
      </div>

      <div>
        <button
          onClick={onShowCriteriaToggle}
          className="text-[10px] text-primary/70 hover:text-primary transition-colors"
        >
          {showCriteria ? t('hideCriteria') : `+ ${t('showCriteria')}`}
          {criteria.trim() && !showCriteria && (
            <span className="ml-1 px-1 py-0.5 rounded bg-primary/10 text-primary">1</span>
          )}
        </button>
        {showCriteria && (
          <textarea
            value={criteria}
            onChange={(e) => onCriteriaChange(e.target.value)}
            placeholder={t('criteriaPlaceholder')}
            className="mt-1 w-full text-xs px-2 py-1.5 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary resize-none"
            rows={2}
          />
        )}
      </div>

      {!externalAgent && (
        <KanbanSkillPicker value={skills} onChange={onSkillsChange} placeholder={t('skillsPlaceholder')} />
      )}

      <KanbanRepoFields {...repoFields} />

      <select
        value={maxRuntimeSeconds === null ? '' : String(maxRuntimeSeconds)}
        onChange={(e) => onMaxRuntimeChange(e.target.value ? Number(e.target.value) : null)}
        className="text-xs px-2 py-1 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary"
      >
        <option value="">{t('timeoutDefault')}</option>
        {TIMEOUT_PRESETS.map((p) => (
          <option key={p.value} value={p.value}>
            {t(p.labelKey)}
          </option>
        ))}
      </select>

      <KanbanExecutorFields
        agents={agents}
        enabledModels={enabledModels}
        agentId={agentId}
        modelOverride={modelOverride}
        goalMode={goalMode}
        goalMaxTurns={goalMaxTurns}
        externalAgent={externalAgent}
        externalMode={externalMode}
        onAgentIdChange={onAgentIdChange}
        onModelOverrideChange={onModelOverrideChange}
        onGoalModeChange={onGoalModeChange}
        onGoalMaxTurnsChange={onGoalMaxTurnsChange}
        onExternalAgentChange={onExternalAgentChange}
        onExternalModeChange={onExternalModeChange}
      />

      {/* Human approval gate */}
      <label className="flex items-center gap-2 text-[10px]">
        <input
          type="checkbox"
          checked={requireApproval}
          onChange={(e) => onRequireApprovalChange(e.target.checked)}
          className="rounded border-muted-foreground/30"
          data-testid="kanban-create-require-approval"
        />
        <span className="text-primary/70">{t('requireApproval')}</span>
      </label>

      <KanbanAttachmentField attachments={attachments} onFileChange={handleFileUpload} onRemove={removeAttachment} />

      <div className="flex gap-1">
        <button
          onClick={handleSubmit}
          data-testid="kanban-create-submit"
          className="text-xs px-2 py-1 rounded bg-primary text-primary-foreground hover:bg-primary/90"
        >
          {t('add')}
        </button>
        <button onClick={onCancel} className="text-xs px-2 py-1 rounded hover:bg-muted">
          {t('cancel')}
        </button>
      </div>
    </div>
  );
}
