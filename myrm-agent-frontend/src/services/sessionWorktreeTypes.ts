/**
 * [INPUT]
 * - (none: plain data shapes)
 *
 * [OUTPUT]
 * - SessionWorktree, WorktreeState, WorktreeList, Isolation, SkippedRoot, SetupResult, FileDiff, WorktreeDiff, Commit,
 *   PushTarget, PullRequest, Removal, WorktreeSetup, DiffScope, ChangeKind, UnavailableReason, SkipReason: what the
 *   server answers about the per-chat copies of a repository, in camelCase
 * - WorktreeFailure: the reasons a request is refused or fails, one value per reason the server tells apart
 * - IsolationWire: an isolation as the server writes it (a fork answers with one inside its own answer)
 * - toState, toIsolation, toSetup, toPushTarget, toWorktree: the readings of the answers the client service converts
 *
 * [POS]
 * Data contracts of the session worktree client. The server writes snake_case; every screen reads camelCase, converted
 * once here.
 */

/** Why an action beyond the host is refused: a hosted deployment has no user account behind it, or the connection is a remote one. */
export type UnavailableReason = 'deployment' | 'remote';

export type ChangeKind = 'added' | 'modified' | 'deleted' | 'renamed' | 'untracked' | 'conflicted';

export type DiffScope = 'since-start' | 'uncommitted';

export interface SessionWorktree {
  id: string;
  /** The repository's own folder the copy was cut from. */
  sourceRoot: string;
  /** The copy's directory. */
  path: string;
  branch: string;
  /** The branch the repository had checked out when the copy was cut. */
  baseBranch: string | null;
  /** The commit everything the chat changed is measured against. */
  baseCommit: string;
  workspaceSubpath: string | null;
}

export interface ChangedFile {
  path: string;
  kind: ChangeKind;
  originalPath: string | null;
}

export interface WorktreeState {
  worktree: SessionWorktree;
  /** False when the copy's directory was deleted by hand. */
  present: boolean;
  /** False when git could not read the copy; nothing below is known then. */
  readable: boolean;
  head: string | null;
  upstream: string | null;
  ahead: number;
  behind: number;
  /** Commits made in the copy since it began. */
  commits: number | null;
  /** Files with changes that are not committed. */
  files: ChangedFile[];
  filesTruncated: boolean;
}

export interface WorktreeList {
  worktrees: WorktreeState[];
  deliveryUnavailable: UnavailableReason | null;
}

export type SkipReason = 'not-a-repository' | 'no-commits' | 'create-failed';

/** A folder of the chat that got no copy: the agent keeps working in the folder itself. */
export interface SkippedRoot {
  root: string;
  reason: SkipReason;
  message: string;
}

export interface SetupResult {
  copied: string[];
  linked: string[];
  skipped: string[];
  /** Null when no setup command ran. */
  commandOk: boolean | null;
  outputTail: string;
}

export interface Isolation {
  worktrees: SessionWorktree[];
  /** The ids of the copies made now; the others already existed. */
  created: string[];
  skipped: SkippedRoot[];
  /** Per repository, the uncommitted files its own folder holds that the new copy does not. */
  uncommittedInSource: Record<string, number>;
  setup: Record<string, SetupResult>;
}

export interface FileDiff {
  path: string;
  kind: ChangeKind;
  original: string | null;
  current: string | null;
  binary: boolean;
  truncated: boolean;
  additions: number;
  deletions: number;
}

export interface WorktreeDiff {
  files: FileDiff[];
  /** True when more files changed than were read. */
  more: boolean;
}

export interface Commit {
  sha: string;
  files: number;
}

export interface PushTarget {
  remote: string;
  /** Where a push would go, without credentials. */
  url: string;
  webUrl: string | null;
}

export interface PullRequest {
  url: string | null;
  /** Where to open the pull request by hand. */
  compareUrl: string | null;
  /** Why none was opened, when none was. */
  reason: WorktreeFailure | null;
}

export interface Removal {
  /** The branch left in the repository because it holds commits no other branch has. */
  keptBranch: string | null;
  keptCommits: number;
}

/** How a new copy is prepared. */
export interface WorktreeSetup {
  copyFiles: string[];
  linkDirectories: string[];
  command: string | null;
  /** Why this connection may not set the command, or null. */
  commandUnavailable: UnavailableReason | null;
}

export const WORKTREE_REASONS = [
  'chat-not-found',
  'chat-busy',
  'incognito-chat',
  'worktree-not-found',
  'directory-missing',
  'unreadable',
  'undelivered-work',
  'remove-failed',
  'fork-not-isolated',
  'empty-message',
  'invalid-branch',
  'nothing-to-commit',
  'detached-head',
  'unfinished-operation',
  'no-remote',
  'unsupported-remote',
  'lfs-unsupported',
  'remote-changed',
  'rejected',
  'unsafe-repository',
  'pr-exists',
  'auth-required',
  'network',
  'timeout',
  'gh-missing',
  'gh-unauthenticated',
  'deployment',
  'remote',
  'error',
] as const;

/** Why a request was refused or failed, in the words of the server's own enums; `failed` is anything it did not name. */
export type WorktreeFailure = (typeof WORKTREE_REASONS)[number] | 'failed';

interface SessionWorktreeBody {
  id: string;
  source_root: string;
  path: string;
  branch: string;
  base_branch: string | null;
  base_commit: string;
  workspace_subpath: string | null;
}

interface ChangedFileBody {
  path: string;
  kind: ChangeKind;
  original_path: string | null;
}

interface WorktreeStateBody {
  worktree: SessionWorktreeBody;
  present: boolean;
  readable: boolean;
  head: string | null;
  upstream: string | null;
  ahead: number;
  behind: number;
  commits: number | null;
  files: ChangedFileBody[];
  files_truncated: boolean;
}

export interface WorktreeListBody {
  worktrees: WorktreeStateBody[];
  delivery_unavailable: UnavailableReason | null;
}

interface SetupResultBody {
  copied: string[];
  linked: string[];
  skipped: string[];
  command_ok: boolean | null;
  output_tail: string;
}

/** An isolation as the server writes it; a fork answers with one inside its own answer. */
export interface IsolationWire {
  worktrees: SessionWorktreeBody[];
  created: string[];
  skipped: SkippedRoot[];
  uncommitted_in_source: Record<string, number>;
  setup: Record<string, SetupResultBody>;
}

export interface PushTargetBody {
  remote: string;
  url: string;
  web_url: string | null;
}

export interface PullRequestBody {
  url: string | null;
  compare_url: string | null;
  reason: string | null;
}

export interface RemovalBody {
  kept_branch: string | null;
  kept_commits: number;
}

export interface WorktreeSetupBody {
  copy_files: string[];
  link_directories: string[];
  command: string | null;
  command_unavailable?: UnavailableReason | null;
}

export function toWorktree(body: SessionWorktreeBody): SessionWorktree {
  return {
    id: body.id,
    sourceRoot: body.source_root,
    path: body.path,
    branch: body.branch,
    baseBranch: body.base_branch,
    baseCommit: body.base_commit,
    workspaceSubpath: body.workspace_subpath,
  };
}

export function toState(body: WorktreeStateBody): WorktreeState {
  return {
    worktree: toWorktree(body.worktree),
    present: body.present,
    readable: body.readable,
    head: body.head,
    upstream: body.upstream,
    ahead: body.ahead,
    behind: body.behind,
    commits: body.commits,
    files: body.files.map((file) => ({ path: file.path, kind: file.kind, originalPath: file.original_path })),
    filesTruncated: body.files_truncated,
  };
}

export function toSetupResult(body: SetupResultBody): SetupResult {
  return {
    copied: body.copied,
    linked: body.linked,
    skipped: body.skipped,
    commandOk: body.command_ok,
    outputTail: body.output_tail,
  };
}

export function toIsolation(body: IsolationWire): Isolation {
  return {
    worktrees: body.worktrees.map(toWorktree),
    created: body.created,
    skipped: body.skipped,
    uncommittedInSource: body.uncommitted_in_source,
    setup: Object.fromEntries(Object.entries(body.setup).map(([id, result]) => [id, toSetupResult(result)])),
  };
}

export function toSetup(body: WorktreeSetupBody): WorktreeSetup {
  return {
    copyFiles: body.copy_files,
    linkDirectories: body.link_directories,
    command: body.command,
    commandUnavailable: body.command_unavailable ?? null,
  };
}

export function toPushTarget(body: PushTargetBody): PushTarget {
  return { remote: body.remote, url: body.url, webUrl: body.web_url };
}
