/**
 * 表单字段的 React setter
 *
 * 表单整体是一个 state 对象，而界面逐字段读写：这里为每个字段生成与 `useState` 一致的 setter
 * （值或函数式更新，值不变时返回原对象让 React 跳过渲染），同一次事件里对多个字段的调用依次叠加、不会互相覆盖。
 */

import type { Dispatch, SetStateAction } from 'react';
import type { AgentEditorForm } from './form';

export type FormSetters = { [K in keyof AgentEditorForm]: Dispatch<SetStateAction<AgentEditorForm[K]>> };

function resolveAction<V>(action: SetStateAction<V>, current: V): V {
  return typeof action === 'function' ? (action as (prev: V) => V)(current) : action;
}

export function createFormSetters(setForm: Dispatch<SetStateAction<AgentEditorForm>>): FormSetters {
  const setter =
    <K extends keyof AgentEditorForm>(key: K): Dispatch<SetStateAction<AgentEditorForm[K]>> =>
    (action) =>
      setForm((prev) => {
        const next = resolveAction(action, prev[key]);
        return Object.is(next, prev[key]) ? prev : { ...prev, [key]: next };
      });

  return {
    name: setter('name'),
    description: setter('description'),
    systemPrompt: setter('systemPrompt'),
    selectedGradient: setter('selectedGradient'),
    selectedSkillIds: setter('selectedSkillIds'),
    skillConfigs: setter('skillConfigs'),
    selectedMcpNames: setter('selectedMcpNames'),
    mcpToolSelections: setter('mcpToolSelections'),
    autoRestoreDomains: setter('autoRestoreDomains'),
    browserSource: setter('browserSource'),
    dialogPolicy: setter('dialogPolicy'),
    sessionRecording: setter('sessionRecording'),
    enabledBuiltinTools: setter('enabledBuiltinTools'),
    modelSelection: setter('modelSelection'),
    selectedSubagentIds: setter('selectedSubagentIds'),
    securityOverrides: setter('securityOverrides'),
    defaultSecurityPreset: setter('defaultSecurityPreset'),
    maxIterations: setter('maxIterations'),
    memoryDecayProfile: setter('memoryDecayProfile'),
    memoryExtractionPreset: setter('memoryExtractionPreset'),
    workspacePolicy: setter('workspacePolicy'),
    engineParams: setter('engineParams'),
    openapiServices: setter('openapiServices'),
    notifyTargets: setter('notifyTargets'),
    sessionPolicy: setter('sessionPolicy'),
    suggestionPrompts: setter('suggestionPrompts'),
    allowDiscovery: setter('allowDiscovery'),
    cronPostRunVerify: setter('cronPostRunVerify'),
    trustedDesktopApps: setter('trustedDesktopApps'),
    busyInputMode: setter('busyInputMode'),
  };
}
