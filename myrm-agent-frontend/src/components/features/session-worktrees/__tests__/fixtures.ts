import type { ChangedFile, ChangeKind, SessionWorktree, WorktreeState } from '@/services/sessionWorktreeTypes';

export const worktree = (overrides: Partial<SessionWorktree> = {}): SessionWorktree => ({
  id: 'wt-1',
  sourceRoot: '/work/api',
  path: '/home/.myrm/worktrees/api-1',
  branch: 'myrm/chat-1',
  baseBranch: 'main',
  baseCommit: 'abc123',
  workspaceSubpath: null,
  ...overrides,
});

export const changed = (path: string, kind: ChangeKind = 'modified'): ChangedFile => ({
  path,
  kind,
  originalPath: null,
});

export const worktreeState = (overrides: Partial<WorktreeState> = {}): WorktreeState => ({
  worktree: worktree(),
  present: true,
  readable: true,
  head: 'abc123',
  upstream: null,
  ahead: 0,
  behind: 0,
  commits: 0,
  files: [],
  filesTruncated: false,
  ...overrides,
});
