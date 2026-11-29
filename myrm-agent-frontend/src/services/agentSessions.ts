/**
 * [INPUT]
 * - @/services/api::apiClient (POS: centralized frontend API client adapter)
 * - @/lib/api::ApiError (POS: the failure a request raises; `details` carries the machine-readable reason)
 * - @/services/agentSessionTypes (POS: the data contracts and their conversion from the server's snake_case)
 *
 * [OUTPUT]
 * - classifySessionError: why a request failed, in a form a screen can word
 * - getSessionAgents, listAgentSessions, importAgentSession
 *
 * [POS]
 * Client service layer for the conversations external agents (Claude Code, Codex, ...) saved on this machine: which agents
 * keep some, a page of them, and bringing one into a chat. Requests are silent: the panel words a failure in the user's
 * language from its reason, so the global toast never repeats the server's English message. The server refuses a
 * connection that may not read them with a 409 (a 403 would log the user out), and `getSessionAgents` says first whether
 * it may, so a screen never calls the other two when it is not.
 */

import { ApiError } from '@/lib/api';
import { apiClient } from './api';
import {
  SESSION_FAILURES,
  toCatalog,
  toImportedSession,
  toSavedSessionPage,
  type ImportedSession,
  type ImportedSessionBody,
  type SavedSessionPage,
  type SavedSessionPageBody,
  type SessionAgentCatalog,
  type SessionAgentCatalogBody,
  type SessionFailure,
} from './agentSessionTypes';

const KNOWN_FAILURES: ReadonlySet<string> = new Set(SESSION_FAILURES);

/** A little above the longest the server waits on an agent's own program (90 s), so its own answer arrives first. */
const AGENT_TIMEOUT_MS = 100_000;

const BASE = '/external-agents/sessions';

/** Names why a request failed, so a screen can say it in the user's language; anything unrecognised is `failed`. */
export function classifySessionError(error: unknown): SessionFailure {
  if (!(error instanceof ApiError)) {
    return 'failed';
  }
  const reason = error.details.find((detail) => detail.field === 'reason')?.issue;
  return reason !== undefined && KNOWN_FAILURES.has(reason) ? (reason as SessionFailure) : 'failed';
}

/** The agents that keep conversations to bring in, or why this connection may not ask. */
export async function getSessionAgents(): Promise<SessionAgentCatalog> {
  return toCatalog(await apiClient.get<SessionAgentCatalogBody>(`${BASE}/agents`, { silent: true }));
}

export interface ListSessionsRequest {
  agent: string;
  /** Required for an agent that lists one folder at a time. */
  folder?: string;
  /** The `nextCursor` of the page before. */
  cursor?: string;
}

/** A page of the conversations `agent` saved, most recently used first. */
export async function listAgentSessions({ agent, folder, cursor }: ListSessionsRequest): Promise<SavedSessionPage> {
  return toSavedSessionPage(
    await apiClient.get<SavedSessionPageBody>(BASE, {
      params: { agent, folder, cursor },
      silent: true,
      timeout: AGENT_TIMEOUT_MS,
    }),
  );
}

export interface ImportSessionRequest {
  agent: string;
  sessionId: string;
  /** The folder the list was asked about; required for an agent that lists one folder at a time. */
  folder?: string;
}

/** Brings one saved conversation into a chat, or answers with the chat that holds it already. */
export async function importAgentSession({ agent, sessionId, folder }: ImportSessionRequest): Promise<ImportedSession> {
  return toImportedSession(
    await apiClient.post<ImportedSessionBody>(
      `${BASE}/import`,
      { agent, session_id: sessionId, folder: folder ?? null },
      { silent: true, timeout: AGENT_TIMEOUT_MS },
    ),
  );
}
