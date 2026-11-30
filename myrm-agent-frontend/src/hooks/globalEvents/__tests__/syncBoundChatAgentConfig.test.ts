import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  getAgentMock: vi.fn(),
  updateAgentConfigMock: vi.fn(),
  agentConfig: {
    agentId: 'agent-a',
    selectedSkillIds: ['old-skill'],
  } as { agentId?: string; selectedSkillIds: string[] } | null,
}));

vi.mock('@/services/agent', () => ({
  getAgent: mocks.getAgentMock,
}));

vi.mock('@/store/useChatStore', () => ({
  default: {
    getState: () => ({
      agentConfig: mocks.agentConfig,
      updateAgentConfig: mocks.updateAgentConfigMock,
    }),
  },
}));

import { syncBoundChatAgentConfig } from '../syncBoundChatAgentConfig';

describe('syncBoundChatAgentConfig', () => {
  beforeEach(() => {
    mocks.getAgentMock.mockReset();
    mocks.updateAgentConfigMock.mockReset();
    mocks.agentConfig = { agentId: 'agent-a', selectedSkillIds: ['old-skill'] };
  });

  it('refreshes selectedSkillIds when chat session is bound to the same agent', async () => {
    mocks.getAgentMock.mockResolvedValue({ skill_ids: ['old-skill', 'new-skill'] });

    await syncBoundChatAgentConfig('agent-a');

    expect(mocks.getAgentMock).toHaveBeenCalledWith('agent-a', false);
    expect(mocks.updateAgentConfigMock).toHaveBeenCalledWith({
      selectedSkillIds: ['old-skill', 'new-skill'],
    });
  });

  it('hands the saved Busy Input Behavior to the bound chat and clears it when the agent no longer saves one', async () => {
    mocks.getAgentMock.mockResolvedValue({ skill_ids: [], busy_input_mode: 'queue' });
    await syncBoundChatAgentConfig('agent-a');
    expect(mocks.updateAgentConfigMock).toHaveBeenLastCalledWith({ selectedSkillIds: [], busyInputMode: 'queue' });

    // A cleared mode must reach the store as an explicit undefined: a missing key would leave the old mode in place.
    mocks.getAgentMock.mockResolvedValue({ skill_ids: [], busy_input_mode: null });
    await syncBoundChatAgentConfig('agent-a');
    expect(mocks.updateAgentConfigMock.mock.lastCall?.[0]).toStrictEqual({
      selectedSkillIds: [],
      busyInputMode: undefined,
    });
  });

  it('skips when the chat moved to another agent while the profile was loading', async () => {
    mocks.getAgentMock.mockImplementation(async () => {
      mocks.agentConfig = { agentId: 'other-agent', selectedSkillIds: [] };
      return { skill_ids: ['new-skill'], busy_input_mode: 'queue' };
    });

    await syncBoundChatAgentConfig('agent-a');

    expect(mocks.updateAgentConfigMock).not.toHaveBeenCalled();
  });

  it('skips when no chat agent is bound', async () => {
    mocks.agentConfig = null;

    await syncBoundChatAgentConfig('agent-a');

    expect(mocks.getAgentMock).not.toHaveBeenCalled();
    expect(mocks.updateAgentConfigMock).not.toHaveBeenCalled();
  });

  it('skips when bound agent differs from updated profile', async () => {
    mocks.agentConfig = { agentId: 'other-agent', selectedSkillIds: [] };

    await syncBoundChatAgentConfig('agent-a');

    expect(mocks.getAgentMock).not.toHaveBeenCalled();
  });
});
