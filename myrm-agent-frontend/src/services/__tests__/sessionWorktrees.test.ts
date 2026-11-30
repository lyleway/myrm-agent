import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, apiRequest } from '@/lib/api';
import {
  SESSION_WORKTREES_CHANGED_EVENT,
  announceWorktreesChanged,
  classifyWorktreeError,
  commitWorktree,
  getWorktreeDiff,
  getWorktreeSetup,
  isolateChat,
  listWorktrees,
  openPullRequest,
  pushWorktree,
  readPushTarget,
  removeWorktree,
  saveWorktreeSetup,
  undeliveredFileCount,
} from '@/services/sessionWorktrees';
import { WORKTREE_REASONS } from '@/services/sessionWorktreeTypes';

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest: vi.fn(),
}));

const copyBody = {
  id: 'wt-1',
  source_root: '/work/api',
  path: '/home/.myrm/worktrees/api-1',
  branch: 'myrm/chat-1',
  base_branch: 'main',
  base_commit: 'abc123',
  workspace_subpath: 'packages/web',
};

const refusal = (...details: Array<{ field: string; issue: string }>) => new ApiError('refused', 409, details);

/** The request the last call sent: its url, options and the JSON it carried. */
function sent() {
  const [url, options] = vi.mocked(apiRequest).mock.calls.at(-1) as [string, RequestInit & Record<string, unknown>];
  return { url, options, body: options.body ? JSON.parse(String(options.body)) : undefined };
}

beforeEach(() => {
  vi.mocked(apiRequest).mockReset();
});

describe('classifyWorktreeError', () => {
  it.each(WORKTREE_REASONS)('reads %s from the reason the server gave', (reason) => {
    expect(classifyWorktreeError(refusal({ field: 'reason', issue: reason }))).toBe(reason);
  });

  it('reads the reason, not another detail that comes first', () => {
    const error = refusal({ field: 'files', issue: '3' }, { field: 'reason', issue: 'undelivered-work' });

    expect(classifyWorktreeError(error)).toBe('undelivered-work');
  });

  it('calls a reason it does not know, and an error that has none, a plain failure', () => {
    expect(classifyWorktreeError(refusal({ field: 'reason', issue: 'a-new-reason' }))).toBe('failed');
    expect(classifyWorktreeError(refusal({ field: 'files', issue: '3' }))).toBe('failed');
    expect(classifyWorktreeError(refusal())).toBe('failed');
  });

  it('does not take a failure that is not an API error for a reason', () => {
    expect(classifyWorktreeError(new Error('chat-busy'))).toBe('failed');
    expect(classifyWorktreeError('chat-busy')).toBe('failed');
    expect(classifyWorktreeError(undefined)).toBe('failed');
  });
});

describe('undeliveredFileCount', () => {
  it('reads how many files a refused removal would have lost', () => {
    expect(undeliveredFileCount(refusal({ field: 'files', issue: '12' }))).toBe(12);
  });

  it.each(['0', '-2', '1.5', 'many', ''])('is 0 for %j', (issue) => {
    expect(undeliveredFileCount(refusal({ field: 'files', issue }))).toBe(0);
  });

  it('is 0 when the error does not say, or is not an API error', () => {
    expect(undeliveredFileCount(refusal({ field: 'reason', issue: 'undelivered-work' }))).toBe(0);
    expect(undeliveredFileCount(new Error('12'))).toBe(0);
  });
});

describe('what the copies of a chat look like', () => {
  it('reads each copy and why delivery is not offered, in camelCase', async () => {
    vi.mocked(apiRequest).mockResolvedValue({
      worktrees: [
        {
          worktree: copyBody,
          present: true,
          readable: true,
          head: 'def456',
          upstream: 'origin/myrm/chat-1',
          ahead: 2,
          behind: 1,
          commits: 3,
          files: [{ path: 'a.ts', kind: 'renamed', original_path: 'b.ts' }],
          files_truncated: true,
        },
      ],
      delivery_unavailable: 'remote',
    });

    const list = await listWorktrees('chat/1');

    expect(sent().url).toBe('/session-worktrees/chats/chat%2F1');
    expect(sent().options).toMatchObject({ method: 'GET', silent: true });
    expect(list).toEqual({
      worktrees: [
        {
          worktree: {
            id: 'wt-1',
            sourceRoot: '/work/api',
            path: '/home/.myrm/worktrees/api-1',
            branch: 'myrm/chat-1',
            baseBranch: 'main',
            baseCommit: 'abc123',
            workspaceSubpath: 'packages/web',
          },
          present: true,
          readable: true,
          head: 'def456',
          upstream: 'origin/myrm/chat-1',
          ahead: 2,
          behind: 1,
          commits: 3,
          files: [{ path: 'a.ts', kind: 'renamed', originalPath: 'b.ts' }],
          filesTruncated: true,
        },
      ],
      deliveryUnavailable: 'remote',
    });
  });

  it('gives a chat copies, allowing a checkout as long as the server does, and reads what came of it', async () => {
    vi.mocked(apiRequest).mockResolvedValue({
      worktrees: [copyBody],
      created: ['wt-1'],
      skipped: [{ root: '/work/notes', reason: 'not-a-repository', message: 'not a git repository' }],
      uncommitted_in_source: { '/work/api': 4 },
      setup: {
        'wt-1': { copied: ['.env'], linked: ['node_modules'], skipped: [], command_ok: false, output_tail: 'boom' },
      },
    });

    const isolation = await isolateChat('chat-1');

    expect(sent().url).toBe('/session-worktrees/chats/chat-1');
    expect(sent().options).toMatchObject({ method: 'POST', silent: true, timeout: 20 * 60_000 });
    expect(isolation).toMatchObject({
      created: ['wt-1'],
      skipped: [{ root: '/work/notes', reason: 'not-a-repository' }],
      uncommittedInSource: { '/work/api': 4 },
      setup: { 'wt-1': { copied: ['.env'], linked: ['node_modules'], commandOk: false, outputTail: 'boom' } },
    });
    expect(isolation.worktrees[0]).toMatchObject({ sourceRoot: '/work/api', workspaceSubpath: 'packages/web' });
  });

  it('asks for the changes of one copy, since it began or only what is not committed', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ files: [], more: false });

    await getWorktreeDiff('chat-1', 'wt/1', 'uncommitted');

    expect(sent().url).toBe('/session-worktrees/chats/chat-1/wt%2F1/diff?scope=uncommitted');
    expect(sent().options).toMatchObject({ method: 'GET', silent: true });
  });
});

describe('what delivering a copy sends', () => {
  it('commits with the message the person wrote', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ sha: 'abc', files: 3 });

    await expect(commitWorktree('chat-1', 'wt-1', 'Fix the parser')).resolves.toEqual({ sha: 'abc', files: 3 });

    expect(sent().url).toBe('/session-worktrees/chats/chat-1/wt-1/commit');
    expect(sent().body).toEqual({ message: 'Fix the parser' });
    expect(sent().options).toMatchObject({ method: 'POST', silent: true });
  });

  it('reads where a push would go before asking for one', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ remote: 'origin', url: 'https://example.test/a.git', web_url: null });

    await expect(readPushTarget('chat-1', 'wt-1')).resolves.toEqual({
      remote: 'origin',
      url: 'https://example.test/a.git',
      webUrl: null,
    });

    expect(sent().url).toBe('/session-worktrees/chats/chat-1/wt-1/push-target');
  });

  it('pushes only to the address the person was shown, within a little more than the server allows', async () => {
    vi.mocked(apiRequest).mockResolvedValue({
      remote: 'origin',
      url: 'https://example.test/a.git',
      web_url: 'https://example.test/a',
    });

    const target = await pushWorktree('chat-1', 'wt-1', 'https://example.test/a.git');

    expect(sent().url).toBe('/session-worktrees/chats/chat-1/wt-1/push');
    expect(sent().body).toEqual({ expected_url: 'https://example.test/a.git' });
    expect(sent().options).toMatchObject({ method: 'POST', silent: true, timeout: 130_000 });
    expect(target.webUrl).toBe('https://example.test/a');
  });

  it('opens a pull request and keeps the reason it was not opened, when the server gave one', async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({
      url: 'https://example.test/pull/1',
      compare_url: null,
      reason: null,
    });
    await expect(openPullRequest('chat-1', 'wt-1', { title: 'Fix', body: 'Details', base: 'main' })).resolves.toEqual({
      url: 'https://example.test/pull/1',
      compareUrl: null,
      reason: null,
    });
    expect(sent().url).toBe('/session-worktrees/chats/chat-1/wt-1/pull-request');
    expect(sent().body).toEqual({ title: 'Fix', body: 'Details', base: 'main' });
    expect(sent().options).toMatchObject({ method: 'POST', silent: true, timeout: 70_000 });

    vi.mocked(apiRequest).mockResolvedValueOnce({
      url: null,
      compare_url: 'https://example.test/compare/x',
      reason: 'gh-missing',
    });
    await expect(openPullRequest('chat-1', 'wt-1', { title: 'Fix', body: '', base: null })).resolves.toEqual({
      url: null,
      compareUrl: 'https://example.test/compare/x',
      reason: 'gh-missing',
    });

    vi.mocked(apiRequest).mockResolvedValueOnce({
      url: null,
      compare_url: null,
      reason: 'a-reason-from-a-newer-server',
    });
    await expect(openPullRequest('chat-1', 'wt-1', { title: 'Fix', body: '', base: null })).resolves.toMatchObject({
      reason: 'failed',
    });
  });
});

describe('taking a copy away', () => {
  it.each([true, false])('says whether the uncommitted files may be discarded (%s)', async (discard) => {
    vi.mocked(apiRequest).mockResolvedValue({ kept_branch: 'myrm/chat-1', kept_commits: 2 });

    await expect(removeWorktree('chat-1', 'wt-1', discard)).resolves.toEqual({
      keptBranch: 'myrm/chat-1',
      keptCommits: 2,
    });

    expect(sent().url).toBe(`/session-worktrees/chats/chat-1/wt-1?discard=${discard}`);
    expect(sent().options).toMatchObject({ method: 'DELETE', silent: true });
  });
});

describe('how new copies are prepared', () => {
  it('reads the setup and that a connection may not change the command', async () => {
    vi.mocked(apiRequest).mockResolvedValue({
      copy_files: ['.env'],
      link_directories: ['node_modules'],
      command: 'bun install',
      command_unavailable: 'remote',
    });

    await expect(getWorktreeSetup()).resolves.toEqual({
      copyFiles: ['.env'],
      linkDirectories: ['node_modules'],
      command: 'bun install',
      commandUnavailable: 'remote',
    });
    expect(sent().url).toBe('/session-worktrees/setup');
  });

  it('takes a setup from an older answer that does not say anything about the command being unavailable', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ copy_files: [], link_directories: [], command: null });

    await expect(getWorktreeSetup()).resolves.toMatchObject({ commandUnavailable: null });
  });

  it('saves the three parts of the setup under the names the server uses', async () => {
    vi.mocked(apiRequest).mockResolvedValue({ copy_files: ['.env'], link_directories: [], command: null });

    await saveWorktreeSetup({ copyFiles: ['.env'], linkDirectories: [], command: null });

    expect(sent().url).toBe('/session-worktrees/setup');
    expect(sent().body).toEqual({ copy_files: ['.env'], link_directories: [], command: null });
    expect(sent().options).toMatchObject({ method: 'PUT', silent: true });
  });
});

describe('announceWorktreesChanged', () => {
  it('tells an open panel which chat changed', () => {
    const heard = vi.fn();
    window.addEventListener(SESSION_WORKTREES_CHANGED_EVENT, heard);

    announceWorktreesChanged('chat-7');
    window.removeEventListener(SESSION_WORKTREES_CHANGED_EVENT, heard);

    expect(heard).toHaveBeenCalledTimes(1);
    expect((heard.mock.calls[0][0] as CustomEvent).detail).toEqual({ chatId: 'chat-7' });
  });
});
