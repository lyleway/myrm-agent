/**
 * [INPUT]
 * - @/services/api::apiClient (POS: centralized frontend API client adapter)
 * - @/lib/api::ApiError (POS: the failure a terminal request raises; `code` is the HTTP status)
 * - @/lib/api-url::getWsUrl (POS: ws(s) address of the backend)
 * - @/lib/guest::getAuthToken (POS: the session's API token, null when nobody is signed in)
 * - @/lib/deploy-mode::isRemoteGatewayActive, isTauriRuntime (POS: the desktop shell, whose server is on this machine unless it talks to a remote gateway)
 *
 * [OUTPUT]
 * - TerminalAvailability, TerminalUnavailableReason, TerminalKind, TerminalSession, TerminalSize, OpenTerminalRequest
 * - TERMINAL_CLOSE, TerminalExitFrame, parseTerminalTextFrame, encodeResizeFrame
 * - TerminalRequestFailure, classifyTerminalError
 * - getTerminalAvailability, openTerminalSession, listTerminalSessions, endTerminalSession, terminalStreamUrl
 * - isBrowserRemoteFromServer: Whether the person at the browser is on another machine than the one running the terminal
 *
 * [POS]
 * Client service layer for the interactive terminal: whether this connection is offered one, opening a shell in a
 * chat's workspace or the login of an agent's CLI, listing and ending them, and the stream a terminal emulator is
 * attached to. Requests are silent: the panels explain a failure in the user's language instead of the global toast
 * repeating the server's message.
 */

import { ApiError } from '@/lib/api';
import { getWsUrl } from '@/lib/api-url';
import { isRemoteGatewayActive, isTauriRuntime } from '@/lib/deploy-mode';
import { getAuthToken } from '@/lib/guest';
import { apiClient } from './api';

/** Why no terminal is offered: the deployment gives no shell, the connection is not a trusted one, or the machine cannot host one. */
export type TerminalUnavailableReason = 'deployment' | 'remote' | 'host';

export interface TerminalAvailability {
  available: boolean;
  reason: TerminalUnavailableReason | null;
}

export type TerminalKind = 'shell' | 'login';

export interface TerminalSession {
  id: string;
  kind: TerminalKind;
  /** The program the terminal runs (the shell, or the CLI of an agent). */
  program: string;
  chatId: string | null;
  backend: string | null;
  account: string | null;
  columns: number;
  rows: number;
  createdAt: number;
  /** Null while the process runs. */
  exitCode: number | null;
}

/** The size of a terminal window, in character cells. */
export interface TerminalSize {
  columns: number;
  rows: number;
}

export interface OpenTerminalRequest extends TerminalSize {
  kind: TerminalKind;
  /** The chat whose workspace a shell starts in; without one it starts in the user's home. */
  chatId?: string;
  /** The agent whose CLI login a login terminal runs. */
  backend?: string;
  /** The named account to log in to; absent: the login in the CLI's own home. */
  account?: string;
  /** The browser that signs in is on another machine than the server, so the CLI is asked for a login that works from there. */
  remote?: boolean;
}

interface TerminalAvailabilityBody {
  available: boolean;
  reason: TerminalUnavailableReason | null;
}

interface TerminalSessionBody {
  id: string;
  kind: TerminalKind;
  program: string;
  chat_id: string | null;
  backend: string | null;
  account: string | null;
  columns: number;
  rows: number;
  created_at: number;
  exit_code: number | null;
}

/** The codes the stream closes with; what a client does next depends on which one it is. */
export const TERMINAL_CLOSE = {
  normal: 1000,
  invalidFrame: 1007,
  /** The client did not read as fast as the terminal writes: attach again. */
  tryAgain: 1013,
  /** This connection is offered no terminal. */
  notAvailable: 4403,
  /** The terminal is gone (ended and forgotten, or the server restarted). */
  notFound: 4404,
} as const;

export interface TerminalExitFrame {
  type: 'exit';
  exitCode: number | null;
}

/** The report of the end of the process, the one text frame the server sends; anything else is not understood. */
export function parseTerminalTextFrame(text: string): TerminalExitFrame | null {
  try {
    const frame: unknown = JSON.parse(text);
    if (typeof frame !== 'object' || frame === null || (frame as { type?: unknown }).type !== 'exit') {
      return null;
    }
    const exitCode = (frame as { exit_code?: unknown }).exit_code;
    return { type: 'exit', exitCode: typeof exitCode === 'number' ? exitCode : null };
  } catch {
    return null;
  }
}

/** The control frame that tells the server the size of the window. */
export function encodeResizeFrame(columns: number, rows: number): string {
  return JSON.stringify({ type: 'resize', columns, rows });
}

export type TerminalRequestFailure = 'unavailable' | 'workspaceMissing' | 'limit' | 'notInstalled' | 'failed';

/** Names why a terminal request failed, so a panel can say it in the user's language. */
export function classifyTerminalError(error: unknown): TerminalRequestFailure {
  if (!(error instanceof ApiError)) {
    return 'failed';
  }
  switch (error.code) {
    case 403:
    case 503:
      return 'unavailable';
    case 404:
      return 'workspaceMissing';
    case 409:
      return 'notInstalled';
    case 429:
      return 'limit';
    default:
      return 'failed';
  }
}

function toSession(body: TerminalSessionBody): TerminalSession {
  return {
    id: body.id,
    kind: body.kind,
    program: body.program,
    chatId: body.chat_id,
    backend: body.backend,
    account: body.account,
    columns: body.columns,
    rows: body.rows,
    createdAt: body.created_at,
    exitCode: body.exit_code,
  };
}

export async function getTerminalAvailability(): Promise<TerminalAvailability> {
  const body = await apiClient.get<TerminalAvailabilityBody>('/terminal/availability', { silent: true });
  return { available: body.available, reason: body.reason };
}

export async function openTerminalSession(request: OpenTerminalRequest): Promise<TerminalSession> {
  const body = await apiClient.post<TerminalSessionBody>(
    '/terminal/sessions',
    {
      kind: request.kind,
      chat_id: request.chatId ?? null,
      backend: request.backend ?? null,
      account: request.account ?? null,
      remote: request.remote ?? false,
      columns: request.columns,
      rows: request.rows,
    },
    { silent: true },
  );
  return toSession(body);
}

/** The terminals of the user, oldest first; with a chat, those opened for that chat. */
export async function listTerminalSessions(chatId?: string): Promise<TerminalSession[]> {
  const bodies = await apiClient.get<TerminalSessionBody[]>('/terminal/sessions', {
    params: { chat_id: chatId },
    silent: true,
  });
  return bodies.map(toSession);
}

/** Ends the terminal and everything it started, and forgets it. */
export async function endTerminalSession(sessionId: string): Promise<void> {
  await apiClient.delete<void>(`/terminal/sessions/${encodeURIComponent(sessionId)}`, { silent: true });
}

/** The stream of a terminal. The browser cannot set headers on a socket, so the session's token travels in the query. */
export function terminalStreamUrl(sessionId: string): string {
  const url = getWsUrl(`/terminal/sessions/${encodeURIComponent(sessionId)}/stream`);
  const token = getAuthToken();
  return token ? `${url}?${new URLSearchParams({ token }).toString()}` : url;
}

const LOOPBACK_HOSTS: ReadonlySet<string> = new Set(['localhost', '127.0.0.1', '[::1]']);

/**
 * True when the page is not served from this machine, so a program the server runs that opens a browser or listens for a
 * redirect would do it where the person is not: a page on another host, or the desktop shell talking to a remote gateway.
 * The login asks the CLI for a flow that works from elsewhere then.
 */
export function isBrowserRemoteFromServer(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  if (isRemoteGatewayActive()) {
    return true;
  }
  return !(isTauriRuntime() || LOOPBACK_HOSTS.has(window.location.hostname));
}
