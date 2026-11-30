'use client';

/**
 * KanbanTaskExecutorRow — the task drawer's "runs on" row: switch a task between the built-in worker and one of the
 * user's external agents.
 *
 * [INPUT]
 * - ./KanbanExecutorSelect (POS: the shared executor dropdown)
 * - ./useRunnableExternalAgents (POS: the external agents this connection may give a task to)
 *
 * [OUTPUT]
 * - KanbanTaskExecutorRow: the row, or nothing while there is no external agent to choose and none is set
 *
 * [POS]
 * Fully controlled: the drawer hook saves the change. A goal-mode task runs the built-in worker's own turn loop, so its
 * choice is locked; so is the choice of a connection that may not direct external agents (it can still see what runs
 * the task, and is told why it can't change it). Once an external agent is set the row says it brings its own model, and,
 * when the person gave it Full Autonomy at creation, that it acts without asking (shown only, never changed here).
 */

import type { KanbanTask } from '@/services/kanban';
import KanbanExecutorSelect from './KanbanExecutorSelect';
import { executorChoices, useRunnableExternalAgents } from './useRunnableExternalAgents';

interface KanbanTaskExecutorRowProps {
  task: KanbanTask;
  /** `null` hands the task back to the built-in worker. */
  onChange: (externalAgent: string | null) => void;
  t: (key: string) => string;
}

export function KanbanTaskExecutorRow({ task, onChange, t }: KanbanTaskExecutorRowProps) {
  const chosen = task.external_agent ?? '';
  const { allowed, agents } = useRunnableExternalAgents();
  const choices = executorChoices(agents, chosen);
  if (choices.length === 0) {
    return null;
  }
  const lockedByGoalMode = Boolean(task.goal_mode);
  return (
    <div className="mt-1.5 space-y-0.5">
      <div className="flex items-center gap-2">
        <span className="text-[10px] text-muted-foreground font-medium shrink-0">{t('executorLabel')}:</span>
        <KanbanExecutorSelect
          choices={choices}
          value={chosen}
          emptyLabel={t('executorBuiltIn')}
          ariaLabel={t('executorLabel')}
          onChange={(value) => onChange(value || null)}
          disabled={lockedByGoalMode || !allowed}
          title={lockedByGoalMode ? t('executorGoalModeHint') : undefined}
          className="text-[10px] px-1.5 py-0.5 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary max-w-[160px]"
          testId="kanban-task-executor-select"
        />
      </div>
      {chosen && (
        <p className="text-[10px] text-muted-foreground">
          {t(allowed ? 'executorExternalHint' : 'executorRemoteHint')}
        </p>
      )}
      {chosen && task.external_permission_mode === 'allow_all' && (
        <p className="text-[10px] text-warning" data-testid="kanban-task-external-autonomous">
          {t('executorExternalAutonomous')}
        </p>
      )}
    </div>
  );
}
