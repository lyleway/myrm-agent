/**
 * [INPUT]
 * - @/services/kanban::createTask (POS: 看板 API 层)
 * - @/services/riskHeldToast::isRiskHeldError (POS: 被风控规则拦下的文字已有统一提示，失败提示据此跳过)
 * - @/lib/kanban/kanbanRepos::parseRepoLines, repoIssueMessageKey (POS: 一行一个文件夹的文本拆成列表；读回服务端对文件夹的拒绝)
 * - @/lib/workspacePathIssue::workspacePathIssueMessageKey (POS: 服务端拒绝过宽或受保护文件夹的统一提示)
 * - next-intl::useTranslations (POS: 国际化翻译)
 *
 * [OUTPUT]
 * - useKanbanAddTask: 看板任务内联创建表单状态管理 hook
 *
 * [POS]
 * 看板新增任务表单逻辑层。管理标题/描述/依赖/技能/超时/工作目录/其余仓库等表单状态，封装提交和重置操作。
 * 交给外部 Agent 的任务由它自带的模型与回合运行，所以提交时不带 Agent、模型、目标模式与额外技能。
 * 该 Agent 无人询问地做事（完全自主）只在创建时随任务提交一次，且只对用户选定的那个 Agent 有效：换一个 Agent 就回到先询问。
 * 服务端拒绝某个文件夹时，提示直接说明原因（过宽、受保护、不存在、重复、太多、缺工作目录），表单内容保留。
 */
'use client';

import { useCallback, useState } from 'react';
import { toast } from 'sonner';
import { useTranslations } from 'next-intl';
import type { ExternalPermissionMode, TaskStatus } from '@/services/kanban';
import { createTask } from '@/services/kanban';
import { isRiskHeldError } from '@/services/riskHeldToast';
import { parseRepoLines, repoIssueMessageKey } from '@/lib/kanban/kanbanRepos';
import { workspacePathIssueMessageKey } from '@/lib/workspacePathIssue';
import type { KanbanAttachment } from './useKanbanAttachmentUpload';
import { useExternalAgentAskProof } from './useExternalAgentAutonomy';

interface UseKanbanAddTaskOptions {
  boardId: string;
  onCreated: () => Promise<void>;
}

export function useKanbanAddTask({ boardId, onCreated }: UseKanbanAddTaskOptions) {
  const t = useTranslations('kanban');
  const tFolderIssue = useTranslations('common.workspacePathIssue');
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
  const [newTaskWorkspacePath, setNewTaskWorkspacePath] = useState('');
  const [newTaskBranch, setNewTaskBranch] = useState('');
  const [newTaskRepos, setNewTaskRepos] = useState('');
  const [newTaskGoalMode, setNewTaskGoalMode] = useState(false);
  const [newTaskGoalMaxTurns, setNewTaskGoalMaxTurns] = useState<number | null>(null);
  const [newTaskExternalAgent, setExternalAgent] = useState('');
  const [newTaskExternalMode, setNewTaskExternalMode] = useState<ExternalPermissionMode>('safe');
  const externalAsks = useExternalAgentAskProof(newTaskExternalAgent);
  const [newTaskRequireApproval, setNewTaskRequireApproval] = useState(false);
  const [newTaskAttachments, setNewTaskAttachments] = useState<KanbanAttachment[]>([]);

  // Full Autonomy was agreed to for one particular agent, so choosing another one starts over at asking first.
  const setNewTaskExternalAgent = useCallback((name: string) => {
    setExternalAgent(name);
    setNewTaskExternalMode('safe');
  }, []);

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
    setNewTaskWorkspacePath('');
    setNewTaskBranch('');
    setNewTaskRepos('');
    setNewTaskGoalMode(false);
    setNewTaskGoalMaxTurns(null);
    setExternalAgent('');
    setNewTaskExternalMode('safe');
    setNewTaskRequireApproval(false);
    setNewTaskAttachments([]);
  }, []);

  const handleAddTask = useCallback(async () => {
    if (!newTaskTitle.trim()) {
      return;
    }
    const isTriageColumn = addingColumn === 'triage';
    const onExternalAgent = Boolean(newTaskExternalAgent);
    if (onExternalAgent && externalAsks === false && newTaskExternalMode === 'safe') {
      toast.error(t('externalModeNoAsk'));
      return;
    }
    try {
      const parsedSkills = onExternalAgent
        ? []
        : newTaskSkills
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean);
      const attachmentIds = newTaskAttachments.map((a) => a.file_id);
      const extraRepos = parseRepoLines(newTaskRepos);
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
        external_permission_mode: onExternalAgent && newTaskExternalMode === 'allow_all' ? 'allow_all' : undefined,
        max_runtime_seconds: newTaskMaxRuntime ?? undefined,
        goal_mode: onExternalAgent ? undefined : newTaskGoalMode || undefined,
        goal_max_turns: onExternalAgent ? undefined : (newTaskGoalMaxTurns ?? undefined),
        require_approval: newTaskRequireApproval || undefined,
        workspace_path: newTaskWorkspacePath.trim() || undefined,
        branch: newTaskBranch.trim() || undefined,
        extra_repos: extraRepos.length > 0 ? extraRepos : undefined,
        initial_status: isTriageColumn ? 'triage' : undefined,
      });
      resetAddForm();
      await onCreated();
      toast.success(t('taskAdded'));
    } catch (error) {
      // `apiRequest` has already shown the notice for a held title, description or criteria; the form keeps the text.
      if (!isRiskHeldError(error)) {
        const folderIssue = workspacePathIssueMessageKey(error);
        const repoIssue = repoIssueMessageKey(error);
        let message = t('addError');
        if (folderIssue) {
          message = tFolderIssue(folderIssue);
        } else if (repoIssue) {
          message = t(`repoIssue.${repoIssue}`);
        }
        toast.error(message);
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
    newTaskWorkspacePath,
    newTaskBranch,
    newTaskRepos,
    newTaskGoalMode,
    newTaskGoalMaxTurns,
    newTaskExternalAgent,
    newTaskExternalMode,
    externalAsks,
    newTaskRequireApproval,
    newTaskAttachments,
    selectedDeps,
    addingColumn,
    resetAddForm,
    onCreated,
    t,
    tFolderIssue,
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
    newTaskWorkspacePath,
    setNewTaskWorkspacePath,
    newTaskBranch,
    setNewTaskBranch,
    newTaskRepos,
    setNewTaskRepos,
    newTaskGoalMode,
    setNewTaskGoalMode,
    newTaskGoalMaxTurns,
    setNewTaskGoalMaxTurns,
    newTaskExternalAgent,
    setNewTaskExternalAgent,
    newTaskExternalMode,
    setNewTaskExternalMode,
    newTaskRequireApproval,
    setNewTaskRequireApproval,
    newTaskAttachments,
    setNewTaskAttachments,
    toggleDep,
    resetAddForm,
    handleAddTask,
  };
}
