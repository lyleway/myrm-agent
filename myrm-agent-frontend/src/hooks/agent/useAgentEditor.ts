/**
 * [INPUT]
 * @/services/agent (POS: Agent API 客户端与 Agent DTO 类型)
 * @/hooks/agent/useAgentResources (POS: Agent 资源选择解析 Hook)
 * ./editor (POS: 编辑表单数据模型、请求体构造与字段 setter)
 *
 * [OUTPUT]
 * useAgentEditor: Agent 创建/编辑页状态机。
 *
 * [POS]
 * Agent 编辑业务 Hook。集中管理基础信息、能力、安全、人格风格、Subagent 绑定和保存流程。
 */

import { useState, useEffect, useCallback, useMemo } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import useAuthStore from '@/store/useAuthStore';
import useProviderStore from '@/store/useProviderStore';
import { toast } from '@/hooks/shared/useToast';
import { Agent, getAgent, HIDDEN_SYSTEM_PROMPT, updateAgent, createAgent } from '@/services/agent';
import { invalidateAgentReadiness } from '@/services/agentReadiness';
import { isRiskHeldError } from '@/services/riskHeldToast';
import { type ConfigCardType } from '@/components/features/chat-window/agent-config-panel/AgentConfigCards';
import { useAgentResources } from './useAgentResources';
import { createFormSetters } from './editor/fieldSetters';
import {
  applyConfigChange,
  arraysEqual,
  baselineOf,
  createEmptyForm,
  formFromAgent,
  hasFormChanges,
  type ConfigChange,
} from './editor/form';
import { buildCreatePayload, buildUpdatePayload } from './editor/payload';

/**
 * 智能体编辑器Hook
 *
 * 管理智能体创建/编辑的所有状态和业务逻辑，包括：
 * - 基本信息（名称、描述、头像）
 * - 能力配置（技能、MCP）
 * - 系统提示词
 * - 表单验证和保存
 *
 * @param agentId 智能体ID（新建时为null）
 * @param isNew 是否是新建模式
 * @param t 翻译函数
 * @returns 智能体数据、表单状态和操作方法
 *
 * @example
 * ```tsx
 * const editor = useAgentEditor(agentId, false, t);
 *
 * // 保存智能体
 * await editor.handleSave();
 *
 * // 开始对话
 * await editor.handleStartChat();
 *
 * // 更新配置
 * editor.handleConfigChange({ selectedSkillIds: ['skill1'] });
 * ```
 */
export function useAgentEditor(agentId: string | null, isNew: boolean, t: (key: string) => string) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, isInitialized } = useAuthStore();

  // Agent数据
  const [agent, setAgent] = useState<Agent | null>(null);
  const [loading, setLoading] = useState(!isNew);
  const [saving, setSaving] = useState(false);
  const [saveVersion, setSaveVersion] = useState(0);

  const isReadonly = agent?.is_built_in === true;

  // 表单与已保存基线；基线用来判断有无未保存改动
  const [form, setForm] = useState(createEmptyForm);
  const [baseline, setBaseline] = useState(createEmptyForm);
  const set = useMemo(() => createFormSetters(setForm), []);
  // 指令是否沿用全局指令：只影响弹窗展示，不随智能体保存
  const [useGlobalInstruction, setUseGlobalInstruction] = useState(true);

  // 子智能体绑定：保存后继续提示需要重新绑定，直到用户关闭
  const [subagentRebindPersist, setSubagentRebindPersist] = useState(false);

  // 对话框状态
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [editDialogType, setEditDialogType] = useState<ConfigCardType>('skills');

  // System Prompt显示状态：服务端把读者无权看的提示词换成占位文本，读到真实文本后自然不再是占位
  const isSystemPromptHidden = agent?.system_prompt === HIDDEN_SYSTEM_PROMPT;
  const [loadingSystemPrompt, setLoadingSystemPrompt] = useState(false);

  const { enabledSkills, selectedSkillDetails, selectedMcpDetails, enabledMcps } = useAgentResources(
    form.selectedSkillIds,
    form.selectedMcpNames,
  );

  const hasChanges = useMemo(() => hasFormChanges(form, baseline), [form, baseline]);

  // 从URL恢复对话框
  useEffect(() => {
    const editType = searchParams.get('editType') as ConfigCardType | null;
    if (editType && ['skills', 'mcp', 'instruction'].includes(editType)) {
      setEditDialogType(editType);
      setEditDialogOpen(true);
    }
  }, [searchParams]);

  // 新建时预填默认模型
  useEffect(() => {
    if (!isNew) {
      return;
    }
    const { defaultModelConfig } = useProviderStore.getState();
    const sel = defaultModelConfig?.baseModel?.primary;
    if (sel) {
      set.modelSelection(sel);
      setBaseline((prev) => ({ ...prev, modelSelection: sel }));
    }
  }, [isNew, set]);

  // 加载智能体数据
  const reloadAgent = useCallback(async () => {
    if (isNew || !agentId) {
      setLoading(false);
      return;
    }

    try {
      setLoading(true);
      const data = await getAgent(agentId);
      const loaded = formFromAgent(data);
      setAgent(data);
      setForm(loaded);
      setBaseline(loaded);
    } catch (error) {
      console.error('Failed to load agent:', error);
      toast({ title: t('agent.loadFailed'), variant: 'destructive' });
    } finally {
      setLoading(false);
    }
  }, [agentId, isNew, t]);

  useEffect(() => {
    void reloadAgent();
  }, [reloadAgent]);

  const handleShowSystemPrompt = useCallback(async () => {
    if (!agentId || !agent) {
      return;
    }

    setLoadingSystemPrompt(true);
    try {
      const data = await getAgent(agentId, true);
      const realPrompt = data.system_prompt || '';
      set.systemPrompt(realPrompt);
      setAgent((prev) => (prev ? { ...prev, system_prompt: realPrompt } : null));
      toast({ title: t('agent.systemPromptLoaded') });
    } catch (error: unknown) {
      const err = error as { response?: { status?: number } };
      if (err?.response?.status === 403) {
        toast({
          title: t('error'),
          description: t('agent.onlyOwnerCanViewPrompt'),
          variant: 'destructive',
        });
      } else {
        toast({
          title: t('error'),
          description: t('agent.failedToLoadPrompt'),
          variant: 'destructive',
        });
      }
    } finally {
      setLoadingSystemPrompt(false);
    }
  }, [agentId, agent, set, t]);

  const handleSave = useCallback(async () => {
    if (isReadonly) {
      return;
    }
    if (!form.name.trim()) {
      toast({ title: t('agent.nameRequired'), variant: 'destructive' });
      return;
    }

    try {
      setSaving(true);

      if (isNew) {
        const createdAgent = await createAgent(buildCreatePayload(form));
        toast({ title: t('agent.createSuccess') });
        router.replace(`/settings/agents?agentId=${createdAgent.id}`);
        return;
      }

      if (agent) {
        const subagentIdsChanged = !arraysEqual(form.selectedSubagentIds, baseline.selectedSubagentIds);
        const saved = await updateAgent(agent.id, buildUpdatePayload(form));
        if (saved.snapshot_saved === false) {
          toast({
            title: t('agent.snapshotSaveFailed'),
            description: t('agent.snapshotSaveFailedDesc'),
            variant: 'destructive',
          });
        }

        const refreshed = await getAgent(agent.id);
        setAgent(refreshed);
        setBaseline(baselineOf(form));
        if (subagentIdsChanged) {
          setSubagentRebindPersist(true);
        }
        toast({ title: t('agent.updateSuccess') });
      }

      setSaveVersion((v) => v + 1);

      if (agent?.id) {
        invalidateAgentReadiness(agent.id).catch(() => {});
      }
    } catch (error) {
      if (!isRiskHeldError(error)) {
        toast({
          title: t('agent.operationFailed'),
          description: error instanceof Error ? error.message : undefined,
          variant: 'destructive',
        });
      }
      throw error;
    } finally {
      setSaving(false);
    }
  }, [agent, baseline, form, isNew, isReadonly, router, t]);

  const handleStartChat = useCallback(async () => {
    if (!form.name.trim()) {
      toast({ title: t('agent.nameRequired'), variant: 'destructive' });
      return;
    }

    if (isNew && !agent) {
      try {
        await handleSave();
      } catch {
        return;
      }
    } else if (agent && hasChanges) {
      try {
        await handleSave();
      } catch {
        return;
      }
    }

    if (agent) {
      router.push(`/?agent_id=${agent.id}`);
    }
  }, [agent, hasChanges, form.name, isNew, handleSave, router, t]);

  const handleConfigChange = useCallback((change: ConfigChange) => {
    if (change.useGlobalInstruction !== undefined) {
      setUseGlobalInstruction(change.useGlobalInstruction);
    }
    setForm((prev) => applyConfigChange(prev, change));
  }, []);

  return {
    // 状态
    agent,
    loading,
    saving,
    hasChanges,
    isReadonly,
    user,
    isInitialized,
    // 表单
    ...form,
    useGlobalInstruction,
    setName: set.name,
    setDescription: set.description,
    setSelectedGradient: set.selectedGradient,
    setAutoRestoreDomains: set.autoRestoreDomains,
    setBrowserSource: set.browserSource,
    setDialogPolicy: set.dialogPolicy,
    setSessionRecording: set.sessionRecording,
    setSuggestionPrompts: set.suggestionPrompts,
    setModelSelection: set.modelSelection,
    // 子智能体
    setSelectedSubagentIds: set.selectedSubagentIds,
    subagentRebindHint: !arraysEqual(form.selectedSubagentIds, baseline.selectedSubagentIds) || subagentRebindPersist,
    dismissSubagentRebindHint: () => setSubagentRebindPersist(false),
    // 安全策略
    setSecurityOverrides: set.securityOverrides,
    setDefaultSecurityPreset: set.defaultSecurityPreset,
    saveVersion,
    // 可发现性与运行
    setAllowDiscovery: set.allowDiscovery,
    setCronPostRunVerify: set.cronPostRunVerify,
    setTrustedDesktopApps: set.trustedDesktopApps,
    setBusyInputMode: set.busyInputMode,
    setMaxIterations: set.maxIterations,
    setWorkspacePolicy: set.workspacePolicy,
    // 记忆
    setMemoryDecayProfile: set.memoryDecayProfile,
    setMemoryExtractionPreset: set.memoryExtractionPreset,
    // 高级引擎、OpenAPI、通知、会话策略
    setEngineParams: set.engineParams,
    setOpenapiServices: set.openapiServices,
    setNotifyTargets: set.notifyTargets,
    setSessionPolicy: set.sessionPolicy,
    // 数据
    selectedSkillDetails,
    selectedMcpDetails,
    enabledSkills,
    enabledMcps,
    // 对话框
    editDialogOpen,
    setEditDialogOpen,
    editDialogType,
    setEditDialogType,
    // 操作
    handleSave,
    handleStartChat,
    handleConfigChange,
    // System Prompt控制
    isSystemPromptHidden,
    loadingSystemPrompt,
    handleShowSystemPrompt,
    reloadAgent,
    snapshotCount: agent?.snapshot_count ?? 0,
  };
}
