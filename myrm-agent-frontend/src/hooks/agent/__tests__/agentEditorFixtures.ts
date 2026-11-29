import type { Agent, AgentCreate, AgentModelSelection, AgentUpdate } from '@/services/agent';
import { DEFAULT_ENABLED_BUILTIN_TOOLS } from '@/store/chat/types';
import type { useAgentEditor } from '../useAgentEditor';

export const MODEL: AgentModelSelection = { providerId: 'p1', model: 'm1' };

export function makeAgent(overrides: Partial<Agent> = {}): Agent {
  return {
    id: 'agent-1',
    user_id: 'u1',
    name: 'Researcher',
    description: 'Finds things',
    avatar_url: 'gradient:3',
    system_prompt: 'Be precise.',
    skill_ids: ['skill-a'],
    skill_configs: { 'skill-a': { instance_name: 'alpha' } },
    mcp_ids: ['mcp-a'],
    mcp_tool_selections: { 'mcp-a': ['tool-1'] },
    auto_restore_domains: ['example.com'],
    browser_source: 'cloud',
    dialog_policy: 'auto_dismiss',
    session_recording: 'on_failure',
    suggestion_prompts: ['Summarise this'],
    enabled_builtin_tools: ['web_search'],
    model_selection: MODEL,
    security_overrides: { allow: ['x'] },
    default_security_preset: 'accept_edits',
    subagent_ids: ['sub-1'],
    max_iterations: 25,
    workspace_policy: 'READ_ONLY_SANDBOX',
    engine_params: { temperature: 0.2 },
    openapi_services: [{ name: 'svc', enabled: true }],
    memory_decay_profile: 'fast',
    memory_extraction_preset: 'research',
    session_policy: { mode: 'daily', daily_reset_hour: 4, idle_minutes: 30 },
    notify_targets: [{ channel: 'slack', recipient_id: 'C1' }],
    allow_discovery: false,
    cron_post_run_verify: true,
    busy_input_mode: 'queue',
    snapshot_count: 2,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

/** An agent whose every optional field is absent, so the editor falls back to its defaults. */
export function makeBareAgent(overrides: Partial<Agent> = {}): Agent {
  return {
    id: 'agent-2',
    user_id: 'u1',
    name: 'Bare',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

export type Editor = ReturnType<typeof useAgentEditor>;

/** Every editable field that must flip `hasChanges`, with a value that differs from `makeAgent()`. */
export const DIRTY_CASES: Array<{ field: string; change: (e: Editor) => void; restore: (e: Editor) => void }> = [
  { field: 'name', change: (e) => e.setName('Other'), restore: (e) => e.setName('Researcher') },
  { field: 'description', change: (e) => e.setDescription('x'), restore: (e) => e.setDescription('Finds things') },
  { field: 'gradient', change: (e) => e.setSelectedGradient(5), restore: (e) => e.setSelectedGradient(3) },
  {
    field: 'systemPrompt',
    change: (e) => e.handleConfigChange({ systemPrompt: 'Other' }),
    restore: (e) => e.handleConfigChange({ systemPrompt: 'Be precise.' }),
  },
  {
    field: 'skillIds',
    change: (e) => e.handleConfigChange({ selectedSkillIds: ['skill-a', 'skill-b'] }),
    restore: (e) => e.handleConfigChange({ selectedSkillIds: ['skill-a'] }),
  },
  {
    field: 'skillConfigs',
    change: (e) => e.handleConfigChange({ skillConfigs: { 'skill-a': { instance_name: 'beta' } } }),
    restore: (e) => e.handleConfigChange({ skillConfigs: { 'skill-a': { instance_name: 'alpha' } } }),
  },
  {
    field: 'mcpNames',
    change: (e) => e.handleConfigChange({ selectedMcpNames: [] }),
    restore: (e) => e.handleConfigChange({ selectedMcpNames: ['mcp-a'] }),
  },
  {
    field: 'builtinTools',
    change: (e) => e.handleConfigChange({ enabledBuiltinTools: ['web_search', 'memory'] }),
    restore: (e) => e.handleConfigChange({ enabledBuiltinTools: ['web_search'] }),
  },
  {
    field: 'autoRestoreDomains',
    change: (e) => e.setAutoRestoreDomains([]),
    restore: (e) => e.setAutoRestoreDomains(['example.com']),
  },
  { field: 'browserSource', change: (e) => e.setBrowserSource('local'), restore: (e) => e.setBrowserSource('cloud') },
  {
    field: 'dialogPolicy',
    change: (e) => e.setDialogPolicy('smart'),
    restore: (e) => e.setDialogPolicy('auto_dismiss'),
  },
  {
    field: 'sessionRecording',
    change: (e) => e.setSessionRecording('always'),
    restore: (e) => e.setSessionRecording('on_failure'),
  },
  {
    field: 'suggestionPrompts',
    change: (e) => e.setSuggestionPrompts([]),
    restore: (e) => e.setSuggestionPrompts(['Summarise this']),
  },
  {
    field: 'modelSelection',
    change: (e) => e.setModelSelection({ ...MODEL, model: 'm2' }),
    restore: (e) => e.setModelSelection({ ...MODEL }),
  },
  {
    field: 'subagentIds',
    change: (e) => e.setSelectedSubagentIds([]),
    restore: (e) => e.setSelectedSubagentIds(['sub-1']),
  },
  {
    field: 'securityOverrides',
    change: (e) => e.setSecurityOverrides(null),
    restore: (e) => e.setSecurityOverrides({ allow: ['x'] }),
  },
  {
    field: 'securityPreset',
    change: (e) => e.setDefaultSecurityPreset('hitl'),
    restore: (e) => e.setDefaultSecurityPreset('accept_edits'),
  },
  { field: 'maxIterations', change: (e) => e.setMaxIterations(null), restore: (e) => e.setMaxIterations(25) },
  {
    field: 'workspacePolicy',
    change: (e) => e.setWorkspacePolicy('INHERIT_REQUESTER'),
    restore: (e) => e.setWorkspacePolicy('READ_ONLY_SANDBOX'),
  },
  {
    field: 'memoryDecay',
    change: (e) => e.setMemoryDecayProfile('permanent'),
    restore: (e) => e.setMemoryDecayProfile('fast'),
  },
  {
    field: 'memoryExtraction',
    change: (e) => e.setMemoryExtractionPreset('none'),
    restore: (e) => e.setMemoryExtractionPreset('research'),
  },
  {
    field: 'engineParams',
    change: (e) => e.setEngineParams({ temperature: 0.9 }),
    restore: (e) => e.setEngineParams({ temperature: 0.2 }),
  },
  {
    field: 'openapiServices',
    change: (e) => e.setOpenapiServices([]),
    restore: (e) => e.setOpenapiServices([{ name: 'svc', enabled: true }]),
  },
  {
    field: 'notifyTargets',
    change: (e) => e.setNotifyTargets([]),
    restore: (e) => e.setNotifyTargets([{ channel: 'slack', recipient_id: 'C1' }]),
  },
  {
    field: 'sessionPolicy',
    change: (e) => e.setSessionPolicy({ mode: 'idle', daily_reset_hour: 4, idle_minutes: 30 }),
    restore: (e) => e.setSessionPolicy({ mode: 'daily', daily_reset_hour: 4, idle_minutes: 30 }),
  },
  { field: 'allowDiscovery', change: (e) => e.setAllowDiscovery(true), restore: (e) => e.setAllowDiscovery(false) },
  {
    field: 'cronPostRunVerify',
    change: (e) => e.setCronPostRunVerify(false),
    restore: (e) => e.setCronPostRunVerify(true),
  },
  { field: 'busyInputMode', change: (e) => e.setBusyInputMode('steer'), restore: (e) => e.setBusyInputMode('queue') },
];

/** The update request `makeAgent()` produces when nothing but the name was touched. */
export const FULL_UPDATE_PAYLOAD: AgentUpdate = {
  name: 'Renamed',
  description: 'Finds things',
  avatar_url: 'gradient:3',
  system_prompt: 'Be precise.',
  mcp_ids: ['mcp-a'],
  mcp_tool_selections: { 'mcp-a': ['tool-1'] },
  skill_ids: ['skill-a'],
  skill_configs: { 'skill-a': { instance_name: 'alpha' } },
  enabled_builtin_tools: ['web_search'],
  auto_restore_domains: ['example.com'],
  browser_source: 'cloud',
  dialog_policy: 'auto_dismiss',
  session_recording: 'on_failure',
  suggestion_prompts: ['Summarise this'],
  model_selection: MODEL,
  security_overrides: { allow: ['x'] },
  default_security_preset: 'accept_edits',
  allow_discovery: false,
  cron_post_run_verify: true,
  trusted_desktop_apps: [],
  busy_input_mode: 'queue',
  subagent_ids: ['sub-1'],
  max_iterations: 25,
  workspace_policy: 'READ_ONLY_SANDBOX',
  memory_decay_profile: 'fast',
  memory_extraction_preset: 'research',
  session_policy: { mode: 'daily', daily_reset_hour: 4, idle_minutes: 30 },
  engine_params: { temperature: 0.2 },
  openapi_services: [{ name: 'svc', enabled: true }],
  notify_targets: [{ channel: 'slack', recipient_id: 'C1' }],
};

/** The update request `makeBareAgent()` produces: every collection empty, every optional field at its default. */
export const BARE_UPDATE_PAYLOAD: AgentUpdate = {
  name: 'Bare 2',
  description: undefined,
  avatar_url: 'gradient:0',
  system_prompt: undefined,
  mcp_ids: [],
  mcp_tool_selections: undefined,
  skill_ids: [],
  skill_configs: {},
  enabled_builtin_tools: [...DEFAULT_ENABLED_BUILTIN_TOOLS],
  auto_restore_domains: [],
  browser_source: null,
  dialog_policy: null,
  session_recording: null,
  suggestion_prompts: null,
  model_selection: null,
  security_overrides: null,
  default_security_preset: null,
  allow_discovery: true,
  cron_post_run_verify: false,
  trusted_desktop_apps: [],
  busy_input_mode: 'redirect',
  subagent_ids: [],
  max_iterations: null,
  workspace_policy: 'INHERIT_REQUESTER',
  memory_decay_profile: 'normal',
  memory_extraction_preset: 'auto',
  session_policy: null,
  engine_params: null,
  openapi_services: [],
  notify_targets: null,
};

/** The create request of an untouched new-agent form. */
export const FRESH_CREATE_PAYLOAD: AgentCreate = {
  name: 'Fresh',
  description: undefined,
  avatar_url: 'gradient:0',
  system_prompt: undefined,
  mcp_ids: [],
  mcp_tool_selections: undefined,
  skill_ids: [],
  skill_configs: {},
  enabled_builtin_tools: [...DEFAULT_ENABLED_BUILTIN_TOOLS],
  auto_restore_domains: [],
  browser_source: null,
  dialog_policy: null,
  session_recording: null,
  suggestion_prompts: null,
  model_selection: null,
  security_overrides: null,
  default_security_preset: null,
  allow_discovery: true,
  cron_post_run_verify: false,
  trusted_desktop_apps: [],
  busy_input_mode: 'redirect',
  subagent_ids: undefined,
  max_iterations: null,
  workspace_policy: 'INHERIT_REQUESTER',
  memory_decay_profile: 'normal',
  memory_extraction_preset: 'auto',
  session_policy: null,
  engine_params: null,
  openapi_services: undefined,
  notify_targets: undefined,
};
