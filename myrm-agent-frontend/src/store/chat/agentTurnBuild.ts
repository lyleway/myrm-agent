/**
 * [INPUT]
 * @/services/chat::StreamRequestBody (POS: Typed body of an agent-stream request)
 *
 * [OUTPUT]
 * rememberAgentTurnBuild: Keep the part of an agent turn's request that decides how its run is built.
 * recallAgentTurnBuild: That part, for the approval resume of the chat's latest turn.
 * resumeWithTurnBuild: A resume request that goes through the chat stream, with that part in place of the live chat state's.
 *
 * [POS]
 * The server keeps the run parked at an interrupt (an approval, a browser takeover) in a pooled unit (agent, executor,
 * browser session) and hands that unit to the resume of the turn, whatever build the resume request names, so a resume
 * that leaves out what the turn was sent with still finds its browser tab. The request still decides what the server
 * re-applies to a reused unit on every turn (security policy, privacy, plan confirmation), and the live chat state cannot
 * stand in for the turn's request: it moves on while the turn waits (the user changes models and settings, the chat's
 * agent gets bound). So a resume repeats the turn's own build part; a tab that remembers none (a reloaded page, another
 * tab or device) sends the live chat state's. Turns on the workflow lane are not kept, their resume belongs to the
 * workflow engine.
 */

import type { StreamRequestBody } from '@/services/chat';

/** What a request selects of the execution lane, as the server reads it. */
interface LaneSelection {
  use_workflow?: boolean;
  workflow_template_id?: string;
  agent_config?: { orchestration_mode?: string };
}

/** The remembered turns: the approval of a chat that is not among the latest ones has long been answered. */
const MAX_REMEMBERED_CHATS = 50;

/** Fields that belong to one message (its text, attachments, mentions, one-turn markers), not to how the run is built. */
const OWN_TO_THE_MESSAGE: ReadonlySet<string> = new Set([
  'query',
  'message_id',
  'timestamp',
  'resume_value',
  'mention_references',
  'mentioned_agent_ids',
  'uploaded_file_ids',
  'scoped_artifact',
  'quote',
  'archive_restore_actions',
  'turn_capability_telemetry',
  'migration_readiness_anchor',
  'sibling_group_id',
  'regenerate_instruction',
  'goal',
]);

// In memory only: the privacy routing of a request can carry the key of the local model, which must not reach storage.
const buildsByChat = new Map<string, Partial<StreamRequestBody>>();

const isStandardAgentTurn = (body: StreamRequestBody & LaneSelection): boolean =>
  body.action_mode === 'agent' &&
  !body.use_workflow &&
  !body.workflow_template_id &&
  body.agent_config?.orchestration_mode !== 'orchestrated';

export const rememberAgentTurnBuild = (body: StreamRequestBody & LaneSelection): void => {
  buildsByChat.delete(body.chat_id);
  if (!isStandardAgentTurn(body)) {
    return;
  }

  const build = Object.fromEntries(Object.entries(body).filter(([field]) => !OWN_TO_THE_MESSAGE.has(field)));
  // A copy, so that the store's arrays changing later cannot change what the interrupted turn was sent with.
  buildsByChat.set(body.chat_id, structuredClone(build) as Partial<StreamRequestBody>);

  const oldest = buildsByChat.keys().next().value;
  if (buildsByChat.size > MAX_REMEMBERED_CHATS && oldest !== undefined) {
    buildsByChat.delete(oldest);
  }
};

export const recallAgentTurnBuild = (chatId: string): Partial<StreamRequestBody> | undefined =>
  buildsByChat.get(chatId);

/** A chat without a kept build (the turn was not sent by this tab, or ran on the workflow lane) keeps its request as built. */
export const resumeWithTurnBuild = (body: StreamRequestBody): StreamRequestBody => {
  const build = buildsByChat.get(body.chat_id);
  if (!build) {
    return body;
  }

  const ownToTheResume = Object.fromEntries(Object.entries(body).filter(([field]) => OWN_TO_THE_MESSAGE.has(field)));
  return { ...structuredClone(build), ...ownToTheResume } as StreamRequestBody;
};
