/**
 * [INPUT]
 * - @/services/api::apiClient (POS: centralized frontend API client adapter)
 * - @/lib/api::ApiError (POS: the failure a request raises; `code` is the HTTP status, `details` carries the machine-readable reason)
 * - @/services/sessionWorktreeTypes (POS: the data contracts and their conversion from the server's snake_case)
 *
 * [OUTPUT]
 * - classifyWorktreeError, undeliveredFileCount: why a request failed, in a form a screen can word
 * - SESSION_WORKTREES_CHANGED_EVENT, announceWorktreesChanged: tells an open copies panel that a chat's copies changed elsewhere
 * - listWorktrees, isolateChat, getWorktreeDiff, commitWorktree, readPushTarget, pushWorktree, openPullRequest,
 *   removeWorktree, getWorktreeSetup, saveWorktreeSetup
 *
 * [POS]
 * Client service layer for the per-chat copies of a repository (git worktrees): give a chat copies of its own, read what
 * they changed, commit, push and open a pull request from them, and take them away. Requests are silent: the panel words
 * a failure in the user's language from its reason, so the global toast never repeats the server's English message.
 * The delivery endpoints refuse a connection that may not use the user's git account with a 403, which the global
 * handler would read as a session that ended in a remote gateway, so a screen asks `WorktreeList.deliveryUnavailable`
 * first and never calls them when it is set.
 */

import { ApiError } from '@/lib/api';
import { apiClient } from './api';
import {
  WORKTREE_REASONS,
  toIsolation,
  toPushTarget,
  toSetup,
  toState,
  type Commit,
  type DiffScope,
  type Isolation,
  type IsolationWire,
  type PullRequest,
  type PullRequestBody,
  type PushTarget,
  type PushTargetBody,
  type Removal,
  type RemovalBody,
  type WorktreeDiff,
  type WorktreeFailure,
  type WorktreeList,
  type WorktreeListBody,
  type WorktreeSetup,
  type WorktreeSetupBody,
} from './sessionWorktreeTypes';

const KNOWN_REASON_SET: ReadonlySet<string> = new Set(WORKTREE_REASONS);

/** Fired on `window` when a chat's copies were made or changed outside the panel (the `/sandbox` command), so an open panel reads them again. */
export const SESSION_WORKTREES_CHANGED_EVENT = 'myrm:session-worktrees-changed';

export function announceWorktreesChanged(chatId: string): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent<{ chatId: string }>(SESSION_WORKTREES_CHANGED_EVENT, { detail: { chatId } }));
  }
}

function detailIssue(error: ApiError, field: string): string | undefined {
  return error.details.find((detail) => detail.field === field)?.issue;
}

function asFailure(reason: string | null | undefined): WorktreeFailure {
  return reason != null && KNOWN_REASON_SET.has(reason) ? (reason as WorktreeFailure) : 'failed';
}

/** Names why a request failed, so a screen can say it in the user's language; anything unrecognised is `failed`. */
export function classifyWorktreeError(error: unknown): WorktreeFailure {
  return error instanceof ApiError ? asFailure(detailIssue(error, 'reason')) : 'failed';
}

/** How many uncommitted files a refused removal would have lost; 0 when the error does not say. */
export function undeliveredFileCount(error: unknown): number {
  if (!(error instanceof ApiError)) {
    return 0;
  }
  const count = Number(detailIssue(error, 'files'));
  return Number.isInteger(count) && count > 0 ? count : 0;
}

/** The server bounds a checkout of a large repository and the user's setup command at ten minutes each. */
const ISOLATE_TIMEOUT_MS = 20 * 60_000;
/** A little above what the server allows a push (two minutes) and a pull request (one minute), so its own answer arrives first. */
const PUSH_TIMEOUT_MS = 130_000;
const PULL_REQUEST_TIMEOUT_MS = 70_000;

function base(chatId: string): string {
  return `/session-worktrees/chats/${encodeURIComponent(chatId)}`;
}

/** The chat's copies, each as it is on disk now, and whether this connection may push. */
export async function listWorktrees(chatId: string): Promise<WorktreeList> {
  const body = await apiClient.get<WorktreeListBody>(base(chatId), { silent: true });
  return { worktrees: body.worktrees.map(toState), deliveryUnavailable: body.delivery_unavailable };
}

/** Gives the chat a copy of every repository it works in and points it at them; the ones it has are kept. */
export async function isolateChat(chatId: string): Promise<Isolation> {
  return toIsolation(
    await apiClient.post<IsolationWire>(base(chatId), undefined, { silent: true, timeout: ISOLATE_TIMEOUT_MS }),
  );
}

/** What a copy changed as before and after text: since it began, or only what is not committed yet. */
export async function getWorktreeDiff(chatId: string, worktreeId: string, scope: DiffScope): Promise<WorktreeDiff> {
  const [chat, copy] = [encodeURIComponent(chatId), encodeURIComponent(worktreeId)];
  return apiClient.get<WorktreeDiff>(`/session-worktrees/chats/${chat}/${copy}/diff`, {
    params: { scope },
    silent: true,
  });
}

export async function commitWorktree(chatId: string, worktreeId: string, message: string): Promise<Commit> {
  const [chat, copy] = [encodeURIComponent(chatId), encodeURIComponent(worktreeId)];
  return apiClient.post<Commit>(`/session-worktrees/chats/${chat}/${copy}/commit`, { message }, { silent: true });
}

/** Where a push of the copy's branch would go: what to show before asking to push. */
export async function readPushTarget(chatId: string, worktreeId: string): Promise<PushTarget> {
  const [chat, copy] = [encodeURIComponent(chatId), encodeURIComponent(worktreeId)];
  const body = await apiClient.get<PushTargetBody>(`/session-worktrees/chats/${chat}/${copy}/push-target`, {
    silent: true,
  });
  return toPushTarget(body);
}

/** Pushes the branch to the url the person was shown; the server refuses when the remote points elsewhere by now. */
export async function pushWorktree(chatId: string, worktreeId: string, expectedUrl: string): Promise<PushTarget> {
  const [chat, copy] = [encodeURIComponent(chatId), encodeURIComponent(worktreeId)];
  const body = await apiClient.post<PushTargetBody>(
    `/session-worktrees/chats/${chat}/${copy}/push`,
    { expected_url: expectedUrl },
    { silent: true, timeout: PUSH_TIMEOUT_MS },
  );
  return toPushTarget(body);
}

export async function openPullRequest(
  chatId: string,
  worktreeId: string,
  request: { title: string; body: string; base: string | null },
): Promise<PullRequest> {
  const [chat, copy] = [encodeURIComponent(chatId), encodeURIComponent(worktreeId)];
  const body = await apiClient.post<PullRequestBody>(`/session-worktrees/chats/${chat}/${copy}/pull-request`, request, {
    silent: true,
    timeout: PULL_REQUEST_TIMEOUT_MS,
  });
  return { url: body.url, compareUrl: body.compare_url, reason: body.reason === null ? null : asFailure(body.reason) };
}

/** Removes a copy and points the chat back at its repository; refused (`undelivered-work`) while it holds uncommitted files unless discarded. */
export async function removeWorktree(chatId: string, worktreeId: string, discard: boolean): Promise<Removal> {
  const [chat, copy] = [encodeURIComponent(chatId), encodeURIComponent(worktreeId)];
  const body = await apiClient.delete<RemovalBody>(`/session-worktrees/chats/${chat}/${copy}`, {
    params: { discard },
    silent: true,
  });
  return { keptBranch: body.kept_branch, keptCommits: body.kept_commits };
}

export async function getWorktreeSetup(): Promise<WorktreeSetup> {
  return toSetup(await apiClient.get<WorktreeSetupBody>('/session-worktrees/setup', { silent: true }));
}

/** Replaces the setup of new copies; a command that differs from the stored one is refused to a connection that may not set it. */
export async function saveWorktreeSetup(
  setup: Pick<WorktreeSetup, 'copyFiles' | 'linkDirectories' | 'command'>,
): Promise<WorktreeSetup> {
  return toSetup(
    await apiClient.put<WorktreeSetupBody>(
      '/session-worktrees/setup',
      { copy_files: setup.copyFiles, link_directories: setup.linkDirectories, command: setup.command },
      { silent: true },
    ),
  );
}
