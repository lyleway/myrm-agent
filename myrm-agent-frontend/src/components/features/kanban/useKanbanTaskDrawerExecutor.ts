/**
 * [INPUT]
 * - @/services/kanban::updateTask (POS: 回写任务的执行者)
 *
 * [OUTPUT]
 * - useKanbanTaskDrawerExecutor: 抽屉里「谁来做」的两个动作：指派内置 Agent、把任务交给外部 Agent 或交还内置 Agent
 *
 * [POS]
 * useKanbanTaskDrawer 的执行者子 hook。内置 Agent 与外部 Agent 互斥：交给外部 Agent 会一并清掉内置的 Agent 与模型，
 * 因为外部 Agent 自带模型、自己跑回合。
 */
import { useCallback } from 'react';
import { toast } from 'sonner';
import type { KanbanTask } from '@/services/kanban';
import { updateTask } from '@/services/kanban';

interface UseKanbanTaskDrawerExecutorParams {
  task: KanbanTask | null;
  onRefresh: () => void;
  t: (key: string) => string;
}

export function useKanbanTaskDrawerExecutor({ task, onRefresh, t }: UseKanbanTaskDrawerExecutorParams) {
  const change = useCallback(
    async (fields: Parameters<typeof updateTask>[1]) => {
      if (!task) {
        return;
      }
      try {
        await updateTask(task.task_id, fields);
        onRefresh();
      } catch {
        toast.error(t('updateError'));
      }
    },
    [task, onRefresh, t],
  );

  const handleAgentChange = useCallback((agentId: string | null) => change({ agent_id: agentId }), [change]);

  const handleExecutorChange = useCallback(
    (externalAgent: string | null) =>
      change(
        externalAgent
          ? { external_agent: externalAgent, agent_id: null, model_override: null }
          : { external_agent: null },
      ),
    [change],
  );

  return { handleAgentChange, handleExecutorChange };
}
