'use client';

/**
 * KanbanExecutorFields — the "who runs this task" part of the create-task form: pick the built-in worker (an agent, a
 * model, goal mode) or one of the user's external agents.
 *
 * [INPUT]
 * - ./useRunnableExternalAgents (POS: the external agents this connection may give a task to)
 * - ./KanbanExecutorSelect (POS: the shared executor dropdown)
 * - ./KanbanExternalModeField (POS: whether the chosen external agent asks before it acts or works on its own)
 * - @/services/agent::AgentListItem (POS: agents for the assignment dropdown)
 *
 * [OUTPUT]
 * - Default export <KanbanExecutorFields /> — controlled fields.
 * - KanbanModelOption: a model a task can be pointed at.
 *
 * [POS]
 * An external agent brings its own model and runs its own turns, so once one is chosen the worker's agent, model and goal
 * mode no longer apply and are not shown; what the agent may do without asking is offered in their place. The executor
 * choice appears only where there is an external agent to choose.
 */

import { useTranslations } from 'next-intl';
import type { AgentListItem } from '@/services/agent';
import type { ExternalPermissionMode } from '@/services/kanban';
import KanbanExecutorSelect from './KanbanExecutorSelect';
import KanbanExternalModeField from './KanbanExternalModeField';
import { COMPACT_FIELD_CLASS } from './kanban-styles';
import { executorChoices, useRunnableExternalAgents } from './useRunnableExternalAgents';

export interface KanbanModelOption {
  providerId: string;
  providerName: string;
  model: string;
}

interface KanbanExecutorFieldsProps {
  agents: AgentListItem[];
  enabledModels: KanbanModelOption[];
  agentId: string;
  modelOverride: string;
  goalMode: boolean;
  goalMaxTurns: number | null;
  externalAgent: string;
  externalMode: ExternalPermissionMode;
  onAgentIdChange: (value: string) => void;
  onModelOverrideChange: (value: string) => void;
  onGoalModeChange: (value: boolean) => void;
  onGoalMaxTurnsChange: (value: number | null) => void;
  onExternalAgentChange: (value: string) => void;
  onExternalModeChange: (mode: ExternalPermissionMode) => void;
}

export default function KanbanExecutorFields({
  agents,
  enabledModels,
  agentId,
  modelOverride,
  goalMode,
  goalMaxTurns,
  externalAgent,
  externalMode,
  onAgentIdChange,
  onModelOverrideChange,
  onGoalModeChange,
  onGoalMaxTurnsChange,
  onExternalAgentChange,
  onExternalModeChange,
}: KanbanExecutorFieldsProps) {
  const t = useTranslations('kanban');
  const choices = executorChoices(useRunnableExternalAgents().agents, externalAgent);

  return (
    <>
      {choices.length > 0 && (
        <KanbanExecutorSelect
          choices={choices}
          value={externalAgent}
          emptyLabel={t('executorBuiltIn')}
          ariaLabel={t('executorLabel')}
          onChange={onExternalAgentChange}
          testId="kanban-create-executor-select"
        />
      )}

      {externalAgent ? (
        <>
          <p className="text-[10px] text-muted-foreground">{t('executorExternalHint')}</p>
          <KanbanExternalModeField agent={externalAgent} value={externalMode} onChange={onExternalModeChange} />
        </>
      ) : (
        <>
          {agents.length > 0 && (
            <select value={agentId} onChange={(e) => onAgentIdChange(e.target.value)} className={COMPACT_FIELD_CLASS}>
              <option value="">{t('selectAgent')}</option>
              {agents.map((ag) => (
                <option key={ag.id} value={ag.id}>
                  {ag.name}
                </option>
              ))}
            </select>
          )}

          {enabledModels.length > 0 && (
            <select
              value={modelOverride}
              onChange={(e) => onModelOverrideChange(e.target.value)}
              title={t('modelEditHint')}
              data-testid="kanban-create-model-select"
              className={COMPACT_FIELD_CLASS}
            >
              <option value="">{t('inheritAgentModel')}</option>
              {enabledModels.map((m) => (
                <option key={`${m.providerId}/${m.model}`} value={`${m.providerId}/${m.model}`}>
                  {m.providerName} / {m.model}
                </option>
              ))}
            </select>
          )}

          <label className="flex items-center gap-2 text-[10px]">
            <input
              type="checkbox"
              checked={goalMode}
              onChange={(e) => onGoalModeChange(e.target.checked)}
              className="rounded border-muted-foreground/30"
            />
            <span className="text-primary/70">{t('goalMode')}</span>
          </label>
          {goalMode && (
            <select
              value={goalMaxTurns === null ? '' : String(goalMaxTurns)}
              onChange={(e) => onGoalMaxTurnsChange(e.target.value ? Number(e.target.value) : null)}
              className={COMPACT_FIELD_CLASS}
            >
              <option value="">{t('goalMaxTurnsDefault')}</option>
              {[3, 5, 10, 20, 50].map((n) => (
                <option key={n} value={n}>
                  {t('goalMaxTurnsOption', { turns: n })}
                </option>
              ))}
            </select>
          )}
        </>
      )}
    </>
  );
}
