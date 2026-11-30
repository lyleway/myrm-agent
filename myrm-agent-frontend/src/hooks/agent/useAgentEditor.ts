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

import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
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
  type AgentEditorForm,
  type ConfigChange,
} from './editor/form';
import { buildCreatePayload, buildUpdatePayload } from './editor/payload';

/** `?editType=` 深链可以直接打开的编辑对话框。 */
const DEEP_LINK_DIALOGS: readonly ConfigCardType[] = ['skills', 'mcp', 'instruction'];

/** 一次加载的结果；拉取与落地分开，落地时才判断它是否已被更新的加载取代。 */
type LoadOutcome = { data: Agent; form: AgentEditorForm } | { error: unknown };

async function fetchAgentForEditing(id: string): Promise<LoadOutcome> {
  try {
    const data = await getAgent(id);
    return { data, form: formFromAgent(data) };
  } catch (error) {
    return { error };
  }
}

/** 新建时表单以默认模型预填；表单与基线取同一份，预填不算未保存改动。 */
function createInitialForm(isNew: boolean): AgentEditorForm {
  const form = createEmptyForm();
  const defaultModel = isNew ? useProviderStore.getState().defaultModelConfig?.baseModel?.primary : null;
  return defaultModel ? { ...form, modelSelection: defaultModel } : form;
}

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
  const [saving, setSaving] = useState(false);
  const [saveVersion, setSaveVersion] = useState(0);

  const isReadonly = agent?.is_built_in === true;

  // 表单与已保存基线；基线用来判断有无未保存改动
  const [initialForm] = useState(() => createInitialForm(isNew));
  const [form, setForm] = useState(initialForm);
  const [baseline, setBaseline] = useState(initialForm);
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

  // 深链：URL 带 `?editType=` 时打开对应的编辑对话框。对话框状态在 URL 变化的同一次渲染里调整，
  // 不放进 effect，避免 URL 与界面之间多出一帧不一致的渲染。
  const [appliedSearchParams, setAppliedSearchParams] = useState<typeof searchParams | null>(null);
  if (appliedSearchParams !== searchParams) {
    setAppliedSearchParams(searchParams);
    const deepLinkDialog = DEEP_LINK_DIALOGS.find((type) => type === searchParams.get('editType'));
    if (deepLinkDialog) {
      setEditDialogType(deepLinkDialog);
      setEditDialogOpen(true);
    }
  }

  // 加载：新建或没有 id 时无对象可加载。`settledId` 是最近一次加载结束（成功或失败）的智能体，
  // 与加载目标不一致即处于加载中，目标变化的同一次渲染就进入加载态，不经过 effect。
  const loadTarget = isNew || !agentId ? null : agentId;
  const [settledId, setSettledId] = useState<string | null>(null);
  const loading = loadTarget !== null && settledId !== loadTarget;
  // 只认最近一次发起的加载：目标切换或手动重载时，较早发出的响应不得覆盖新的结果，也不得提前结束加载态。
  const latestLoad = useRef(0);

  const requestLoad = useCallback(
    (id: string): Promise<void> => {
      const seq = ++latestLoad.current;
      return fetchAgentForEditing(id).then((outcome) => {
        if (seq !== latestLoad.current) {
          return;
        }
        if ('error' in outcome) {
          console.error('Failed to load agent:', outcome.error);
          toast({ title: t('agent.loadFailed'), variant: 'destructive' });
        } else {
          setAgent(outcome.data);
          setForm(outcome.form);
          setBaseline(outcome.form);
        }
        setSettledId(id);
      });
    },
    [t],
  );

  // 手动重载（回滚、时光机恢复之后）：先清掉“已结束”标记让界面回到加载态，再取最新数据
  const reloadAgent = useCallback(async () => {
    if (loadTarget === null) {
      return;
    }
    setSettledId(null);
    await requestLoad(loadTarget);
  }, [loadTarget, requestLoad]);

  useEffect(() => {
    if (loadTarget !== null) {
      void requestLoad(loadTarget);
    }
  }, [loadTarget, requestLoad]);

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
