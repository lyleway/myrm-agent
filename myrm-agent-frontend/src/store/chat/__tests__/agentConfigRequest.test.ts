import { beforeEach, describe, expect, it, vi } from 'vitest';
import { KANBAN_LAST_BOARD_ID_KEY } from '@/lib/kanban/kanbanChatBoard';
import type { AgentConfig } from '@/store/chat/types';
import { buildAgentConfigRequest } from '../agentConfigRequest';

vi.mock('@/lib/migrationChatHandoff', () => ({ peekMigrationBoundProjectId: () => null }));
vi.mock('../kanbanProjectScope', () => ({ resolveKanbanProjectScope: () => null }));

const buildAgentConfig = (overrides: Partial<AgentConfig> = {}): AgentConfig => ({
  selectedSkillIds: [],
  selectedMcpNames: [],
  systemPrompt: '',
  useGlobalInstruction: false,
  ...overrides,
});

describe('buildAgentConfigRequest', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('lists the builtin tools switched on for the chat, whatever the saved agent lists', () => {
    const request = buildAgentConfigRequest(buildAgentConfig({ enabledBuiltinTools: ['web_search'] }), ['browser']);

    expect(request.enabled_builtin_tools).toEqual(['browser']);
  });

  it('carries the skills and the browser settings of the chat', () => {
    const request = buildAgentConfigRequest(
      buildAgentConfig({
        selectedSkillIds: ['skill-1'],
        skillConfigs: { 'skill-1': { is_core: true } },
        browserSource: 'connect',
        dialogPolicy: 'auto_dismiss',
        sessionRecording: 'on_failure',
        autoRestoreDomains: ['example.com'],
      }),
      ['browser'],
    );

    expect(request).toMatchObject({
      skill_ids: ['skill-1'],
      skill_configs: { 'skill-1': { is_core: true } },
      browser_source: 'connect',
      dialog_policy: 'auto_dismiss',
      session_recording: 'on_failure',
      auto_restore_domains: ['example.com'],
    });
  });

  it('keeps empty skill and domain lists when no agent is bound to the chat', () => {
    const request = buildAgentConfigRequest(null, ['browser']);

    expect(request).toEqual({ skill_ids: [], enabled_builtin_tools: ['browser'], auto_restore_domains: [] });
  });

  it('sends the system prompt only when the chat rewrote it', () => {
    const saved = buildAgentConfigRequest(buildAgentConfig({ systemPrompt: 'saved' }), []);
    const rewritten = buildAgentConfigRequest(
      buildAgentConfig({ systemPrompt: 'rewritten', systemPromptEdited: true }),
      [],
    );

    expect(saved).not.toHaveProperty('system_prompt');
    expect(rewritten).toHaveProperty('system_prompt', 'rewritten');
  });

  it('names the last used kanban board only while the kanban tool is on', () => {
    localStorage.setItem(KANBAN_LAST_BOARD_ID_KEY, 'board-1');

    expect(buildAgentConfigRequest(null, ['kanban'])).toHaveProperty('kanban_default_board_id', 'board-1');
    expect(buildAgentConfigRequest(null, ['browser'])).not.toHaveProperty('kanban_default_board_id');
  });
});
