/**
 * [INPUT]
 * @/store/chat/types::AgentConfig, BuiltinToolId (POS: Chat agent configuration and capability ids)
 * ./kanbanProjectScope::resolveKanbanProjectScope (POS: The project a kanban board lookup is scoped to)
 * @/lib/kanban/kanbanChatBoard::resolveKanbanDefaultBoardIdForRequest (POS: Default board id of a chat request)
 * @/lib/migrationChatHandoff::peekMigrationBoundProjectId (POS: Migration-bound project, read without consuming it)
 *
 * [OUTPUT]
 * AgentConfigRequest: the `agent_config` request field of an agent turn.
 * buildAgentConfigRequest: Assemble it from the chat's agent config and the builtin tools switched on for the chat.
 *
 * [POS]
 * One assembly of the `agent_config` field for the request of a turn and for the approval resume of a chat whose turn
 * this tab did not send. The tools a user switches on for a chat live in `currentBuiltinTools`, not in
 * `agentConfig.enabledBuiltinTools`, so a request that read the latter would build the agent without them.
 */

import type { AgentConfig, BuiltinToolId } from '@/store/chat/types';
import { resolveKanbanDefaultBoardIdForRequest } from '@/lib/kanban/kanbanChatBoard';
import { peekMigrationBoundProjectId } from '@/lib/migrationChatHandoff';
import { resolveKanbanProjectScope } from './kanbanProjectScope';

export interface AgentConfigRequest {
  skill_ids: string[];
  system_prompt?: string;
  skill_configs?: AgentConfig['skillConfigs'];
  enabled_builtin_tools: BuiltinToolId[];
  browser_source?: string;
  dialog_policy?: AgentConfig['dialogPolicy'];
  session_recording?: AgentConfig['sessionRecording'];
  auto_restore_domains: string[];
  kanban_default_board_id?: string;
}

export const buildAgentConfigRequest = (
  agentConfig: AgentConfig | null,
  currentBuiltinTools: BuiltinToolId[],
): AgentConfigRequest => {
  const kanbanDefaultBoardId = resolveKanbanDefaultBoardIdForRequest(
    currentBuiltinTools,
    resolveKanbanProjectScope(peekMigrationBoundProjectId()),
  );

  return {
    skill_ids: agentConfig?.selectedSkillIds ?? [],
    // The saved prompt is read by the server; only a rewrite made in this chat travels with the request.
    ...(agentConfig?.systemPromptEdited && { system_prompt: agentConfig.systemPrompt }),
    skill_configs: agentConfig?.skillConfigs,
    enabled_builtin_tools: currentBuiltinTools,
    browser_source: agentConfig?.browserSource,
    dialog_policy: agentConfig?.dialogPolicy,
    session_recording: agentConfig?.sessionRecording,
    auto_restore_domains: agentConfig?.autoRestoreDomains ?? [],
    ...(kanbanDefaultBoardId && { kanban_default_board_id: kanbanDefaultBoardId }),
  };
};
