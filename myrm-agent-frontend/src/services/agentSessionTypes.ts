/**
 * [INPUT]
 * - (none: plain data shapes)
 *
 * [OUTPUT]
 * - SessionAgent, SessionAgentCatalog, SavedSession, SavedSessionPage, ImportedSession: what the server answers about the
 *   conversations external agents saved on this machine, in camelCase
 * - SessionUnavailable: why this connection may not bring them in
 * - SESSION_FAILURES, SessionFailure: the reasons a request is refused or fails, one value per reason the server tells apart
 * - SessionAgentCatalogBody, SavedSessionPageBody, ImportedSessionBody: the answers as the server writes them
 * - toCatalog, toSavedSessionPage, toImportedSession: the readings of the answers the client service converts
 *
 * [POS]
 * Data contracts of the saved-session client. The server writes snake_case; every screen reads camelCase, converted once here.
 */

/** Why this connection may not bring in saved sessions: a hosted deployment, or a connection that is not the machine's own. */
export type SessionUnavailable = 'deployment' | 'remote';

export interface SessionAgent {
  name: string;
  /** The kind of agent it is: a known agent's name (`claude`, `codex`), else the transport it was set up with. */
  backend: string;
  /** The agent lists its conversations one folder at a time, so a request names the folder. */
  needsFolder: boolean;
}

export interface SessionAgentCatalog {
  /** False when this connection may not bring in saved sessions; the list of agents is empty then. */
  available: boolean;
  reason: SessionUnavailable | null;
  agents: SessionAgent[];
}

export interface SavedSession {
  sessionId: string;
  title: string;
  /** The folder the conversation ran in; null when the agent does not say. */
  cwd: string | null;
  /** Epoch seconds; null when the agent does not say. */
  createdAt: number | null;
  updatedAt: number | null;
  /** The chat that already holds the conversation: opening it beats importing it again. */
  chatId: string | null;
  /** The kanban task that continues the conversation; it cannot be brought into a chat. */
  taskId: string | null;
}

export interface SavedSessionPage {
  sessions: SavedSession[];
  /** Where the next page starts; null after the last. */
  nextCursor: string | null;
}

export interface ImportedSession {
  chatId: string;
  /** False when the conversation was in Myrm already and its chat is returned. */
  created: boolean;
  /** The agent can carry on the conversation from the chat; false when the chat keeps the history only. */
  continues: boolean;
}

export const SESSION_FAILURES = [
  'deployment',
  'remote',
  'agent_not_found',
  'session_not_found',
  'folder_required',
  'invalid_folder',
  'invalid_cursor',
  'unsupported',
  'in_use_by_task',
  'empty',
  'too_large',
  'source_unavailable',
] as const;

/** Why a request was refused or failed, in the words of the server's own enums; `failed` is anything it did not name. */
export type SessionFailure = (typeof SESSION_FAILURES)[number] | 'failed';

interface SessionAgentBody {
  name: string;
  backend: string;
  needs_folder: boolean;
}

export interface SessionAgentCatalogBody {
  available: boolean;
  reason: SessionUnavailable | null;
  agents: SessionAgentBody[];
}

interface SavedSessionBody {
  session_id: string;
  title: string;
  cwd: string | null;
  created_at: number | null;
  updated_at: number | null;
  chat_id: string | null;
  task_id: string | null;
}

export interface SavedSessionPageBody {
  sessions: SavedSessionBody[];
  next_cursor: string | null;
}

export interface ImportedSessionBody {
  chat_id: string;
  created: boolean;
  continues: boolean;
}

export function toCatalog(body: SessionAgentCatalogBody): SessionAgentCatalog {
  return {
    available: body.available,
    reason: body.reason,
    agents: body.agents.map((agent) => ({ name: agent.name, backend: agent.backend, needsFolder: agent.needs_folder })),
  };
}

export function toSavedSessionPage(body: SavedSessionPageBody): SavedSessionPage {
  return {
    sessions: body.sessions.map((session) => ({
      sessionId: session.session_id,
      title: session.title,
      cwd: session.cwd,
      createdAt: session.created_at,
      updatedAt: session.updated_at,
      chatId: session.chat_id,
      taskId: session.task_id,
    })),
    nextCursor: body.next_cursor,
  };
}

export function toImportedSession(body: ImportedSessionBody): ImportedSession {
  return { chatId: body.chat_id, created: body.created, continues: body.continues };
}
