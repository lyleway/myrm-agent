/**
 * Agent 编辑表单的数据模型
 *
 * 表单的全部可编辑字段收敛成一个对象：从服务端 Agent 载入、与已保存基线比较未保存改动、保存后重置基线、
 * 应用弹窗配置变更，都是这个对象上的纯函数，不依赖 React。
 */

import { DEFAULT_ENABLED_BUILTIN_TOOLS, type BuiltinToolId } from '@/store/chat/types';
import type {
  Agent,
  AgentModelSelection,
  AgentSessionPolicy,
  NotifyTarget,
  OpenAPIServiceConfig,
  TrustedDesktopAppEntry,
  WorkspacePolicy,
} from '@/services/agent';
import { areSkillConfigsEqual } from '@/lib/utils/agent-config';
import type { AgentSkillConfigMap } from '@/types/agentSkillConfig';

export type DialogPolicy = 'smart' | 'auto_accept' | 'auto_dismiss' | 'wait_for_agent';
export type SessionRecording = 'off' | 'on_failure' | 'always';
export type SecurityPreset = 'hitl' | 'accept_edits' | 'explore';
export type MemoryDecayProfile = 'permanent' | 'normal' | 'fast';
export type MemoryExtractionPreset = 'none' | 'auto' | 'persona' | 'work_assistant' | 'research';
export type BusyInputMode = 'redirect' | 'steer' | 'queue';

export interface AgentEditorForm {
  name: string;
  description: string;
  systemPrompt: string;
  selectedGradient: number;
  selectedSkillIds: string[];
  skillConfigs: AgentSkillConfigMap;
  selectedMcpNames: string[];
  mcpToolSelections: Record<string, string[]>;
  autoRestoreDomains: string[];
  browserSource: string | undefined;
  dialogPolicy: DialogPolicy | undefined;
  sessionRecording: SessionRecording | undefined;
  enabledBuiltinTools: BuiltinToolId[];
  modelSelection: AgentModelSelection | null;
  selectedSubagentIds: string[];
  securityOverrides: Record<string, unknown> | null;
  defaultSecurityPreset: SecurityPreset | null;
  maxIterations: number | null;
  memoryDecayProfile: MemoryDecayProfile;
  memoryExtractionPreset: MemoryExtractionPreset;
  workspacePolicy: WorkspacePolicy;
  engineParams: Record<string, unknown> | null;
  openapiServices: OpenAPIServiceConfig[];
  notifyTargets: NotifyTarget[];
  sessionPolicy: AgentSessionPolicy | null;
  suggestionPrompts: string[];
  allowDiscovery: boolean;
  cronPostRunVerify: boolean;
  trustedDesktopApps: TrustedDesktopAppEntry[];
  busyInputMode: BusyInputMode;
}

/** 弹窗一次提交的配置：只含用户在弹窗里改过的键；`useGlobalInstruction` 只是界面开关，不属于表单。 */
export interface ConfigChange {
  selectedSkillIds?: string[];
  skillConfigs?: AgentSkillConfigMap;
  selectedMcpNames?: string[];
  mcpToolSelections?: Record<string, string[]>;
  systemPrompt?: string;
  useGlobalInstruction?: boolean;
  enabledBuiltinTools?: BuiltinToolId[];
  autoRestoreDomains?: string[];
  browserSource?: string;
  dialogPolicy?: DialogPolicy;
  sessionRecording?: SessionRecording;
}

// 共享的空对象保持引用稳定，依赖它的 memo / effect 不会因默认值被反复重算
const EMPTY_SKILL_CONFIGS: AgentSkillConfigMap = {};

export function arraysEqual(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

const jsonDiffers = (a: unknown, b: unknown): boolean => JSON.stringify(a) !== JSON.stringify(b);

/** 新建智能体的初始表单；每次返回独立的数组，多个编辑器实例互不共享可变默认值。 */
export function createEmptyForm(): AgentEditorForm {
  return {
    name: '',
    description: '',
    systemPrompt: '',
    selectedGradient: 0,
    selectedSkillIds: [],
    skillConfigs: EMPTY_SKILL_CONFIGS,
    selectedMcpNames: [],
    mcpToolSelections: {},
    autoRestoreDomains: [],
    browserSource: undefined,
    dialogPolicy: undefined,
    sessionRecording: undefined,
    enabledBuiltinTools: [...DEFAULT_ENABLED_BUILTIN_TOOLS],
    modelSelection: null,
    selectedSubagentIds: [],
    securityOverrides: null,
    defaultSecurityPreset: null,
    maxIterations: null,
    memoryDecayProfile: 'normal',
    memoryExtractionPreset: 'auto',
    workspacePolicy: 'INHERIT_REQUESTER',
    engineParams: null,
    openapiServices: [],
    notifyTargets: [],
    sessionPolicy: null,
    suggestionPrompts: [],
    allowDiscovery: true,
    cronPostRunVerify: false,
    trustedDesktopApps: [],
    busyInputMode: 'redirect',
  };
}

/** 服务端 Agent → 表单；缺省字段落到编辑器默认值。 */
export function formFromAgent(data: Agent): AgentEditorForm {
  const gradientMatch = data.avatar_url?.match(/gradient:(\d+)/);
  return {
    name: data.name,
    description: data.description || '',
    systemPrompt: data.system_prompt || '',
    selectedGradient: gradientMatch ? parseInt(gradientMatch[1], 10) : 0,
    selectedSkillIds: data.skill_ids || [],
    skillConfigs: data.skill_configs || EMPTY_SKILL_CONFIGS,
    selectedMcpNames: data.mcp_ids || [],
    mcpToolSelections: data.mcp_tool_selections || {},
    autoRestoreDomains: data.auto_restore_domains || [],
    browserSource: data.browser_source ?? undefined,
    dialogPolicy: (data.dialog_policy ?? undefined) as DialogPolicy | undefined,
    sessionRecording: (data.session_recording ?? undefined) as SessionRecording | undefined,
    enabledBuiltinTools: (data.enabled_builtin_tools ?? [...DEFAULT_ENABLED_BUILTIN_TOOLS]) as BuiltinToolId[],
    modelSelection: data.model_selection ?? null,
    selectedSubagentIds: data.subagent_ids || [],
    securityOverrides: data.security_overrides ?? null,
    defaultSecurityPreset: data.default_security_preset ?? null,
    maxIterations: data.max_iterations ?? null,
    memoryDecayProfile: data.memory_decay_profile || 'normal',
    memoryExtractionPreset: data.memory_extraction_preset || 'auto',
    workspacePolicy: data.workspace_policy || 'INHERIT_REQUESTER',
    engineParams: data.engine_params ?? null,
    openapiServices: data.openapi_services || [],
    notifyTargets: data.notify_targets || [],
    sessionPolicy: data.session_policy ?? null,
    suggestionPrompts: data.suggestion_prompts || [],
    allowDiscovery: data.allow_discovery ?? true,
    cronPostRunVerify: data.cron_post_run_verify ?? false,
    trustedDesktopApps: data.trusted_desktop_apps ?? [],
    busyInputMode: data.busy_input_mode || 'redirect',
  };
}

/** 保存成功后的新基线：文本按提交时的 trim 结果记录，集合拷贝一份，之后对表单的原地改动不会污染基线。 */
export function baselineOf(form: AgentEditorForm): AgentEditorForm {
  return {
    ...form,
    name: form.name.trim(),
    description: form.description.trim(),
    systemPrompt: form.systemPrompt.trim(),
    selectedSkillIds: [...form.selectedSkillIds],
    skillConfigs: { ...form.skillConfigs },
    selectedMcpNames: [...form.selectedMcpNames],
    autoRestoreDomains: [...form.autoRestoreDomains],
    enabledBuiltinTools: [...form.enabledBuiltinTools],
    selectedSubagentIds: [...form.selectedSubagentIds],
    openapiServices: [...form.openapiServices],
    suggestionPrompts: [...form.suggestionPrompts],
    notifyTargets: [...form.notifyTargets],
    trustedDesktopApps: [...form.trustedDesktopApps],
  };
}

function modelDiffers(a: AgentModelSelection | null, b: AgentModelSelection | null): boolean {
  return a?.providerId !== b?.providerId || a?.model !== b?.model || jsonDiffers(a?.modelKwargs, b?.modelKwargs);
}

/** 表单相对已保存基线是否有未保存改动。MCP 工具勾选（`mcpToolSelections`）不参与比较。 */
export function hasFormChanges(form: AgentEditorForm, base: AgentEditorForm): boolean {
  return (
    form.name !== base.name ||
    form.description !== base.description ||
    form.systemPrompt !== base.systemPrompt ||
    form.selectedGradient !== base.selectedGradient ||
    !arraysEqual(form.selectedSkillIds, base.selectedSkillIds) ||
    !areSkillConfigsEqual(form.skillConfigs, base.skillConfigs) ||
    !arraysEqual(form.selectedMcpNames, base.selectedMcpNames) ||
    !arraysEqual(form.autoRestoreDomains, base.autoRestoreDomains) ||
    form.browserSource !== base.browserSource ||
    form.dialogPolicy !== base.dialogPolicy ||
    form.sessionRecording !== base.sessionRecording ||
    !arraysEqual(form.enabledBuiltinTools, base.enabledBuiltinTools) ||
    !arraysEqual(form.selectedSubagentIds, base.selectedSubagentIds) ||
    modelDiffers(form.modelSelection, base.modelSelection) ||
    jsonDiffers(form.securityOverrides, base.securityOverrides) ||
    form.defaultSecurityPreset !== base.defaultSecurityPreset ||
    jsonDiffers(form.engineParams, base.engineParams) ||
    jsonDiffers(form.openapiServices, base.openapiServices) ||
    form.memoryDecayProfile !== base.memoryDecayProfile ||
    form.memoryExtractionPreset !== base.memoryExtractionPreset ||
    form.workspacePolicy !== base.workspacePolicy ||
    jsonDiffers(form.sessionPolicy, base.sessionPolicy) ||
    jsonDiffers(form.notifyTargets, base.notifyTargets) ||
    form.allowDiscovery !== base.allowDiscovery ||
    form.cronPostRunVerify !== base.cronPostRunVerify ||
    jsonDiffers(form.trustedDesktopApps, base.trustedDesktopApps) ||
    form.busyInputMode !== base.busyInputMode ||
    form.maxIterations !== base.maxIterations ||
    !arraysEqual(form.suggestionPrompts, base.suggestionPrompts)
  );
}

/** 把弹窗提交的配置并入表单：没提交的键保持原值，空的浏览器来源视为清除。 */
export function applyConfigChange(form: AgentEditorForm, change: ConfigChange): AgentEditorForm {
  return {
    ...form,
    selectedSkillIds: change.selectedSkillIds ?? form.selectedSkillIds,
    skillConfigs: change.skillConfigs ?? form.skillConfigs,
    selectedMcpNames: change.selectedMcpNames ?? form.selectedMcpNames,
    mcpToolSelections: change.mcpToolSelections ?? form.mcpToolSelections,
    systemPrompt: change.systemPrompt ?? form.systemPrompt,
    enabledBuiltinTools: change.enabledBuiltinTools ?? form.enabledBuiltinTools,
    autoRestoreDomains: change.autoRestoreDomains ?? form.autoRestoreDomains,
    browserSource: change.browserSource === undefined ? form.browserSource : change.browserSource || undefined,
    dialogPolicy: change.dialogPolicy ?? form.dialogPolicy,
    sessionRecording: change.sessionRecording ?? form.sessionRecording,
  };
}
