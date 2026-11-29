/**
 * Agent 编辑表单 → 创建 / 更新请求体
 *
 * 两个请求体共用同一组字段；只有三个集合字段的「空」语义不同：创建时空集合省略，
 * 更新时空集合必须显式发送，服务端才会清空已有值。
 */

import type { AgentCreate, AgentUpdate } from '@/services/agent';
import type { AgentEditorForm } from './form';

function sharedFields(form: AgentEditorForm): AgentCreate {
  return {
    name: form.name.trim(),
    description: form.description.trim() || undefined,
    avatar_url: `gradient:${form.selectedGradient}`,
    system_prompt: form.systemPrompt.trim() || undefined,
    mcp_ids: form.selectedMcpNames,
    mcp_tool_selections: Object.keys(form.mcpToolSelections).length > 0 ? form.mcpToolSelections : undefined,
    skill_ids: form.selectedSkillIds,
    skill_configs: form.skillConfigs,
    enabled_builtin_tools: form.enabledBuiltinTools,
    auto_restore_domains: form.autoRestoreDomains,
    browser_source: form.browserSource || null,
    dialog_policy: form.dialogPolicy || null,
    session_recording: form.sessionRecording || null,
    suggestion_prompts: form.suggestionPrompts.length > 0 ? form.suggestionPrompts : null,
    model_selection: form.modelSelection,
    security_overrides: form.securityOverrides,
    default_security_preset: form.defaultSecurityPreset,
    allow_discovery: form.allowDiscovery,
    cron_post_run_verify: form.cronPostRunVerify,
    trusted_desktop_apps: form.trustedDesktopApps,
    busy_input_mode: form.busyInputMode,
    max_iterations: form.maxIterations,
    workspace_policy: form.workspacePolicy,
    memory_decay_profile: form.memoryDecayProfile,
    memory_extraction_preset: form.memoryExtractionPreset,
    session_policy: form.sessionPolicy,
    engine_params: form.engineParams,
  };
}

export function buildCreatePayload(form: AgentEditorForm): AgentCreate {
  return {
    ...sharedFields(form),
    subagent_ids: form.selectedSubagentIds.length > 0 ? form.selectedSubagentIds : undefined,
    openapi_services: form.openapiServices.length > 0 ? form.openapiServices : undefined,
    notify_targets: form.notifyTargets.length > 0 ? form.notifyTargets : undefined,
  };
}

export function buildUpdatePayload(form: AgentEditorForm): AgentUpdate {
  return {
    ...sharedFields(form),
    subagent_ids: form.selectedSubagentIds.length > 0 ? form.selectedSubagentIds : [],
    openapi_services: form.openapiServices,
    notify_targets: form.notifyTargets.length > 0 ? form.notifyTargets : null,
  };
}
