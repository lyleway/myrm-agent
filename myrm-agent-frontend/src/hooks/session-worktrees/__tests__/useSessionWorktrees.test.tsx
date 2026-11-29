import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { announceWorktreesChanged } from '@/services/sessionWorktrees';
import type { WorktreeList } from '@/services/sessionWorktreeTypes';
import { deferred } from '@/test-utils/deferred';

import { useSessionWorktrees } from '../useSessionWorktrees';

const hoisted = vi.hoisted(() => ({ list: vi.fn() }));

vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  listWorktrees: (...args: unknown[]) => hoisted.list(...args),
}));

const listOf = (branch: string): WorktreeList => ({
  worktrees: [
    {
      worktree: {
        id: `wt-${branch}`,
        sourceRoot: '/work/api',
        path: `/home/.myrm/worktrees/${branch}`,
        branch,
        baseBranch: 'main',
        baseCommit: 'abc123',
        workspaceSubpath: null,
      },
      present: true,
      readable: true,
      head: 'abc123',
      upstream: null,
      ahead: 0,
      behind: 0,
      commits: 0,
      files: [],
      filesTruncated: false,
    },
  ],
  deliveryUnavailable: null,
});

const branchesShown = (state: ReturnType<typeof useSessionWorktrees>['state']) =>
  state.status === 'ready' ? state.list.worktrees.map((copy) => copy.worktree.branch) : state.status;

beforeEach(() => {
  hoisted.list.mockReset();
});

describe('useSessionWorktrees', () => {
  it('is loading until the copies are read, then shows them', async () => {
    const pending = deferred<WorktreeList>();
    hoisted.list.mockReturnValue(pending.promise);

    const { result } = renderHook(() => useSessionWorktrees('chat-1'));
    expect(result.current.state).toEqual({ status: 'loading' });

    await act(async () => pending.resolve(listOf('a')));

    expect(branchesShown(result.current.state)).toEqual(['a']);
    expect(hoisted.list).toHaveBeenCalledExactlyOnceWith('chat-1');
  });

  it('fails when the first read fails', async () => {
    hoisted.list.mockRejectedValue(new Error('offline'));

    const { result } = renderHook(() => useSessionWorktrees('chat-1'));

    await waitFor(() => expect(result.current.state.status).toBe('failed'));
  });

  it('keeps the copies on screen while it reads them again, then shows the new ones', async () => {
    hoisted.list.mockResolvedValueOnce(listOf('a'));
    const { result } = renderHook(() => useSessionWorktrees('chat-1'));
    await waitFor(() => expect(branchesShown(result.current.state)).toEqual(['a']));
    const again = deferred<WorktreeList>();
    hoisted.list.mockReturnValueOnce(again.promise);

    act(() => result.current.reload());

    expect(branchesShown(result.current.state)).toEqual(['a']);
    await act(async () => again.resolve(listOf('b')));
    expect(branchesShown(result.current.state)).toEqual(['b']);
  });

  it('keeps the copies it has when a later read fails, since they are still there', async () => {
    hoisted.list.mockResolvedValueOnce(listOf('a'));
    const { result } = renderHook(() => useSessionWorktrees('chat-1'));
    await waitFor(() => expect(branchesShown(result.current.state)).toEqual(['a']));
    hoisted.list.mockRejectedValueOnce(new Error('offline'));

    act(() => result.current.reload());
    await waitFor(() => expect(hoisted.list).toHaveBeenCalledTimes(2));
    await act(async () => undefined);

    expect(branchesShown(result.current.state)).toEqual(['a']);
  });

  it('never shows the copies of one chat for another', async () => {
    hoisted.list.mockResolvedValueOnce(listOf('first'));
    const { result, rerender } = renderHook(({ chatId }) => useSessionWorktrees(chatId), {
      initialProps: { chatId: 'chat-1' },
    });
    await waitFor(() => expect(branchesShown(result.current.state)).toEqual(['first']));
    const second = deferred<WorktreeList>();
    hoisted.list.mockReturnValueOnce(second.promise);

    rerender({ chatId: 'chat-2' });

    expect(result.current.state).toEqual({ status: 'loading' });
    await act(async () => second.resolve(listOf('second')));
    expect(branchesShown(result.current.state)).toEqual(['second']);
  });

  it('ignores a late answer for the chat it has moved away from', async () => {
    const slow = deferred<WorktreeList>();
    hoisted.list.mockReturnValueOnce(slow.promise);
    const { result, rerender } = renderHook(({ chatId }) => useSessionWorktrees(chatId), {
      initialProps: { chatId: 'chat-1' },
    });
    hoisted.list.mockResolvedValueOnce(listOf('second'));

    rerender({ chatId: 'chat-2' });
    await waitFor(() => expect(branchesShown(result.current.state)).toEqual(['second']));
    await act(async () => slow.resolve(listOf('first')));

    expect(branchesShown(result.current.state)).toEqual(['second']);
  });

  it('reads again when the copies of this chat were changed elsewhere, and not for another chat', async () => {
    hoisted.list.mockResolvedValue(listOf('a'));
    renderHook(() => useSessionWorktrees('chat-1'));
    await waitFor(() => expect(hoisted.list).toHaveBeenCalledTimes(1));

    act(() => announceWorktreesChanged('chat-2'));
    await act(async () => undefined);
    expect(hoisted.list).toHaveBeenCalledTimes(1);

    act(() => announceWorktreesChanged('chat-1'));
    await waitFor(() => expect(hoisted.list).toHaveBeenCalledTimes(2));
  });

  it('stops listening for changes once it is gone', async () => {
    hoisted.list.mockResolvedValue(listOf('a'));
    const { unmount } = renderHook(() => useSessionWorktrees('chat-1'));
    await waitFor(() => expect(hoisted.list).toHaveBeenCalledTimes(1));

    unmount();
    act(() => announceWorktreesChanged('chat-1'));
    await act(async () => undefined);

    expect(hoisted.list).toHaveBeenCalledTimes(1);
  });
});
