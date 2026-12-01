import { describe, expect, it } from 'vitest';
import { recallAgentTurnBuild, rememberAgentTurnBuild, resumeWithTurnBuild } from '../agentTurnBuild';

type TurnBody = Parameters<typeof rememberAgentTurnBuild>[0];

const buildTurn = (chatId: string, extra: Record<string, unknown> = {}): TurnBody =>
  Object.assign(
    {
      query: 'Remove Beta',
      message_id: 'message-1',
      chat_id: chatId,
      action_mode: 'agent' as const,
      timezone: 'Asia/Shanghai',
      agent_id: 'builtin-general',
      locale: 'en',
      enable_memory: true,
      mcp_cfg: [{ name: 'files' }],
      agent_config: { skill_ids: [], enabled_builtin_tools: ['browser'] },
    },
    extra,
  );

describe('agentTurnBuild', () => {
  it('keeps what the run of the turn is built from', () => {
    rememberAgentTurnBuild(buildTurn('chat-kept', { security_preset: 'hitl', incognito_mode: false }));

    expect(recallAgentTurnBuild('chat-kept')).toEqual({
      chat_id: 'chat-kept',
      action_mode: 'agent',
      timezone: 'Asia/Shanghai',
      agent_id: 'builtin-general',
      locale: 'en',
      enable_memory: true,
      mcp_cfg: [{ name: 'files' }],
      agent_config: { skill_ids: [], enabled_builtin_tools: ['browser'] },
      security_preset: 'hitl',
      incognito_mode: false,
    });
  });

  it('leaves out every field that belongs to the message alone', () => {
    const ownToTheMessage = {
      timestamp: 1,
      resume_value: { decision: 'approve' },
      mention_references: [{ type: 'file' }],
      mentioned_agent_ids: ['agent-2'],
      uploaded_file_ids: ['file-1'],
      scoped_artifact: { id: 'artifact-1' },
      quote: { source_message_id: 'message-0', quoted_text: 'earlier' },
      archive_restore_actions: [{ id: 'restore-1' }],
      turn_capability_telemetry: { source: 'turn' },
      migration_readiness_anchor: { id: 'anchor-1' },
      sibling_group_id: 'group-1',
      regenerate_instruction: 'shorter',
      goal: { max_turns: 3 },
    };
    rememberAgentTurnBuild(buildTurn('chat-message', ownToTheMessage));

    const recalled = recallAgentTurnBuild('chat-message');

    for (const field of ['query', 'message_id', ...Object.keys(ownToTheMessage)]) {
      expect(recalled).not.toHaveProperty(field);
    }
    expect(recalled).toHaveProperty('agent_id', 'builtin-general');
  });

  it('follows the latest turn of a chat and keeps the chats apart', () => {
    rememberAgentTurnBuild(buildTurn('chat-first', { agent_id: 'agent-1' }));
    rememberAgentTurnBuild(buildTurn('chat-other', { agent_id: 'agent-other' }));
    rememberAgentTurnBuild(buildTurn('chat-first', { agent_id: 'agent-2' }));

    expect(recallAgentTurnBuild('chat-first')).toHaveProperty('agent_id', 'agent-2');
    expect(recallAgentTurnBuild('chat-other')).toHaveProperty('agent_id', 'agent-other');
  });

  it('keeps a copy, so that a list changed afterwards does not change the turn', () => {
    const tools = ['browser'];
    rememberAgentTurnBuild(buildTurn('chat-copy', { agent_config: { skill_ids: [], enabled_builtin_tools: tools } }));
    tools.length = 0;

    expect(recallAgentTurnBuild('chat-copy')?.agent_config?.enabled_builtin_tools).toEqual(['browser']);
  });

  it.each([
    ['fast mode', { action_mode: 'fast' }],
    ['the workflow switch', { use_workflow: true }],
    ['a workflow template', { workflow_template_id: 'template-1' }],
    [
      'an orchestrated agent',
      { agent_config: { skill_ids: [], enabled_builtin_tools: [], orchestration_mode: 'orchestrated' } },
    ],
  ])('forgets the chat when its latest turn is %s', (_lane, extra) => {
    const chatId = `chat-lane-${_lane}`;
    rememberAgentTurnBuild(buildTurn(chatId));
    expect(recallAgentTurnBuild(chatId)).toBeDefined();

    rememberAgentTurnBuild(buildTurn(chatId, extra));

    expect(recallAgentTurnBuild(chatId)).toBeUndefined();
  });

  it('knows no build for a chat this tab sent no turn for', () => {
    expect(recallAgentTurnBuild('chat-never-sent')).toBeUndefined();
  });

  describe('a resume that goes through the chat stream', () => {
    const liveResume = (chatId: string, extra: Record<string, unknown> = {}): TurnBody =>
      buildTurn(chatId, {
        query: '',
        timestamp: 2,
        resume_value: { action: 'completed', message: '' },
        agent_id: 'agent-bound-after-the-turn',
        enable_memory: false,
        mcp_cfg: [],
        agent_config: { skill_ids: [], enabled_builtin_tools: ['web_search'] },
        ...extra,
      });

    it('is sent with the build of the interrupted turn and the fields of the resume itself', () => {
      rememberAgentTurnBuild(buildTurn('chat-resume'));

      expect(resumeWithTurnBuild(liveResume('chat-resume'))).toEqual({
        query: '',
        message_id: 'message-1',
        timestamp: 2,
        resume_value: { action: 'completed', message: '' },
        chat_id: 'chat-resume',
        action_mode: 'agent',
        timezone: 'Asia/Shanghai',
        agent_id: 'builtin-general',
        locale: 'en',
        enable_memory: true,
        mcp_cfg: [{ name: 'files' }],
        agent_config: { skill_ids: [], enabled_builtin_tools: ['browser'] },
      });
    });

    it('carries no build field that the interrupted turn was not sent with', () => {
      rememberAgentTurnBuild(buildTurn('chat-resume-extra'));

      const resumed = resumeWithTurnBuild(liveResume('chat-resume-extra', { security_preset: 'yolo' }));

      expect(resumed).not.toHaveProperty('security_preset');
    });

    it('keeps the request of a chat without a kept build as it was built', () => {
      const live = liveResume('chat-resume-unknown');

      expect(resumeWithTurnBuild(live)).toBe(live);
    });

    it('hands over a copy, so that the request changing later cannot change the kept build', () => {
      rememberAgentTurnBuild(buildTurn('chat-resume-copy'));

      resumeWithTurnBuild(liveResume('chat-resume-copy')).agent_config?.enabled_builtin_tools.push('web_search');

      expect(recallAgentTurnBuild('chat-resume-copy')?.agent_config?.enabled_builtin_tools).toEqual(['browser']);
    });
  });

  it('lets the chats that have not sent a turn for long go, and keeps the active ones', () => {
    rememberAgentTurnBuild(buildTurn('chat-hot'));
    for (let index = 0; index < 200; index += 1) {
      rememberAgentTurnBuild(buildTurn(`chat-cold-${index}`));
      if (index % 10 === 0) {
        rememberAgentTurnBuild(buildTurn('chat-hot'));
      }
    }

    expect(recallAgentTurnBuild('chat-cold-0')).toBeUndefined();
    expect(recallAgentTurnBuild('chat-cold-199')).toBeDefined();
    expect(recallAgentTurnBuild('chat-hot')).toBeDefined();
  });
});
