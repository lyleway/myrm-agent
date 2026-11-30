import { getAgent } from '@/services/agent';
import useChatStore from '@/store/useChatStore';

/**
 * When the server updates an agent profile (a Save in the agent editor, a discovery adopt append), refresh what the
 * chat bound to that agent takes from the saved profile: the skill allowlist and the Busy Input Behavior. The rest of the
 * in-chat config stays as the user left it.
 */
export async function syncBoundChatAgentConfig(agentId: string): Promise<void> {
  const trimmed = agentId.trim();
  if (!trimmed || boundAgentId() !== trimmed) {
    return;
  }

  const agent = await getAgent(trimmed, false);
  // The chat may have moved to another agent while the profile was loading.
  if (!agent || boundAgentId() !== trimmed) {
    return;
  }

  useChatStore.getState().updateAgentConfig({
    selectedSkillIds: agent.skill_ids ?? [],
    busyInputMode: agent.busy_input_mode ?? undefined,
  });
}

function boundAgentId(): string | undefined {
  return useChatStore.getState().agentConfig?.agentId?.trim();
}
