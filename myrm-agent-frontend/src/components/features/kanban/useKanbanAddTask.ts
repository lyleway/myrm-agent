/**
 * [INPUT]
 * - @/services/kanban::createTask (POS: 看板 API 层)
 * - @/services/riskHeldToast::isRiskHeldError (POS: 被风控规则拦下的文字已有统一提示，失败提示据此跳过)
 * - next-intl::useTranslations (POS: 国际化翻译)
 *
 * [OUTPUT]
 * - useKanbanAddTask: 看板任务内联创建表单状态管理 hook
 *
 * [POS]
 * 看板新增任务表单逻辑层。管理标题/描述/依赖/技能/超时等表单状态，封装提交和重置操作。
 * 交给外部 Agent 的任务由它自带的模型与回合运行，所以提交时不带 Agent、模型、目标模式与额外技能。
 */
'use client';

import { useCallback, useState } from 'react';
import { toast } from 'sonner';
import { useTranslations } from 'next-intl';
import type { TaskStatus } from '@/services/kanban';
import { createTask } from '@/services/kanban';
import { isRiskHeldError } from '@/services/riskHeldToast';
import type { KanbanAttachment } from './KanbanInlineAddForm';

interface UseKanbanAddTaskOptions {
  boardId: string;
  onCreated: () => Promise<void>;
}

export function useKanbanAddTask({ boardId, onCreated }: UseKanbanAddTaskOptions) {
  const t = useTranslations('kanban');
  const [addingColumn, setAddingColumn] = useState<TaskStatus | null>(null);
  const [newTaskTitle, setNewTaskTitle] = useState('');
  const [newTaskDesc, setNewTaskDesc] = useState('');
  const [selectedDeps, setSelectedDeps] = useState<string[]>([]);
  const [showDepPicker, setShowDepPicker] = useState(false);
  const [showCriteria, setShowCriteria] = useState(false);
  const [newTaskCriteria, setNewTaskCriteria] = useState('');
  const [newTaskAgentId, setNewTaskAgentId] = useState<string>('');
  const [newTaskModelOverride, setNewTaskModelOverride] = useState<string>('');
  const [newTaskSkills, setNewTaskSkills] = useState('');
  const [newTaskMaxRuntime, setNewTaskMaxRuntime] = useState<number | null>(null);
  const [newTaskBranch, setNewTaskBranch] = useState('');
  const [newTaskGoalMode, setNewTaskGoalMode] = useState(false);
  const [newTaskGoalMaxTurns, setNewTaskGoalMaxTurns] = useState<number | null>(null);
  const [newTaskExternalAgent, setNewTaskExternalAgent] = useState('');
  const [newTaskRequireApproval, setNewTaskRequireApproval] = useState(false);
  const [newTaskAttachments, setNewTaskAttachments] = useState<KanbanAttachment[]>([]);

  const toggleDep = (taskId: string) => {
    setSelectedDeps((prev) => (prev.includes(taskId) ? prev.filter((id) => id !== taskId) : [...prev, taskId]));
  };

  const resetAddForm = useCallback(() => {
    setAddingColumn(null);
    setNewTaskTitle('');
    setNewTaskDesc('');
    setSelectedDeps([]);
    setShowDepPicker(false);
    setShowCriteria(false);
    setNewTaskCriteria('');
    setNewTaskAgentId('');
    setNewTaskModelOverride('');
    setNewTaskSkills('');
    setNewTaskMaxRuntime(null);
    setNewTaskBranch('');
    setNewTaskGoalMode(false);
    setNewTaskGoalMaxTurns(null);
    setNewTaskExternalAgent('');
    setNewTaskRequireApproval(false);
    setNewTaskAttachments([]);
  }, []);

  const handleAddTask = useCallback(async () => {
    if (!newTaskTitle.trim()) {
      return;
    }
    const isTriageColumn = addingColumn === 'triage';
    const onExternalAgent = Boolean(newTaskExternalAgent);
    try {
      const parsedSkills = onExternalAgent
        ? []
        : newTaskSkills
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean);
      const attachmentIds = newTaskAttachments.map((a) => a.file_id);
      await createTask(boardId, {
        title: newTaskTitle.trim(),
        description: newTaskDesc.trim() || undefined,
        priority: 'normal',
        depends_on: selectedDeps.length > 0 ? selectedDeps : undefined,
        extra_skill_ids: parsedSkills.length > 0 ? parsedSkills : undefined,
        attachment_ids: attachmentIds.length > 0 ? attachmentIds : undefined,
        completion_criteria: newTaskCriteria.trim() || undefined,
        agent_id: onExternalAgent ? undefined : newTaskAgentId || undefined,
        model_override: onExternalAgent ? undefined : newTaskModelOverride || undefined,
        external_agent: newTaskExternalAgent || undefined,
        max_runtime_seconds: newTaskMaxRuntime ?? undefined,
        goal_mode: onExternalAgent ? undefined : newTaskGoalMode || undefined,
        goal_max_turns: onExternalAgent ? undefined : (newTaskGoalMaxTurns ?? undefined),
        require_approval: newTaskRequireApproval || undefined,
        branch: newTaskBranch.trim() || undefined,
        initial_status: isTriageColumn ? 'triage' : undefined,
      });
      resetAddForm();
      await onCreated();
      toast.success(t('taskAdded'));
    } catch (error) {
      // `apiRequest` has already shown the notice for a held title, description or criteria; the form keeps the text.
      if (!isRiskHeldError(error)) {
        toast.error(t('addError'));
      }
    }
  }, [
    boardId,
    newTaskTitle,
    newTaskDesc,
    newTaskCriteria,
    newTaskAgentId,
    newTaskModelOverride,
    newTaskSkills,
    newTaskMaxRuntime,
    newTaskBranch,
    newTaskGoalMode,
    newTaskGoalMaxTurns,
    newTaskExternalAgent,
    newTaskRequireApproval,
    newTaskAttachments,
    selectedDeps,
    addingColumn,
    resetAddForm,
    onCreated,
    t,
  ]);

  return {
    addingColumn,
    setAddingColumn,
    newTaskTitle,
    setNewTaskTitle,
    newTaskDesc,
    setNewTaskDesc,
    selectedDeps,
    showDepPicker,
    setShowDepPicker,
    showCriteria,
    setShowCriteria,
    newTaskCriteria,
    setNewTaskCriteria,
    newTaskAgentId,
    setNewTaskAgentId,
    newTaskModelOverride,
    setNewTaskModelOverride,
    newTaskSkills,
    setNewTaskSkills,
    newTaskMaxRuntime,
    setNewTaskMaxRuntime,
    newTaskBranch,
    setNewTaskBranch,
    newTaskGoalMode,
    setNewTaskGoalMode,
    newTaskGoalMaxTurns,
    setNewTaskGoalMaxTurns,
    newTaskExternalAgent,
    setNewTaskExternalAgent,
    newTaskRequireApproval,
    setNewTaskRequireApproval,
    newTaskAttachments,
    setNewTaskAttachments,
    toggleDep,
    resetAddForm,
    handleAddTask,
  };
}
