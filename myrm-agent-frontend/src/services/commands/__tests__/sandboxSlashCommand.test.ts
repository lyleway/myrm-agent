import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { Isolation, SessionWorktree } from '@/services/sessionWorktreeTypes';
import useChatStore from '@/store/useChatStore';
import { useWorkbenchStore } from '@/store/useWorkbenchStore';

const kit = vi.hoisted(() => ({
  isolateChat: vi.fn<(chatId: string) => Promise<Isolation>>(),
  announce: vi.fn<(chatId: string) => void>(),
  showToast: vi.fn(),
  loadingToast: vi.fn(() => 'loading-toast'),
  dismissToast: vi.fn(),
}));

vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  isolateChat: kit.isolateChat,
  announceWorktreesChanged: kit.announce,
}));
vi.mock('@/services/i18nToastService', () => ({
  showI18nToast: kit.showToast,
  translateI18nKey: (key: string) => `[${key}]`,
}));
vi.mock('sonner', () => ({ toast: { loading: kit.loadingToast, dismiss: kit.dismissToast } }));

import { executeSandboxSlashCommand } from '../sandboxSlashCommand';

const DONE = { success: true, newInputValue: '' };

const copy = (id: string): SessionWorktree => ({
  id,
  sourceRoot: `/work/${id}`,
  path: `/home/.myrm/worktrees/${id}`,
  branch: `myrm/${id}`,
  baseBranch: 'main',
  baseCommit: 'abc123',
  workspaceSubpath: null,
});

const isolation = (overrides: Partial<Isolation> = {}): Isolation => ({
  worktrees: [copy('api')],
  created: ['api'],
  skipped: [],
  uncommittedInSource: {},
  setup: {},
  ...overrides,
});

const refusal = (reason: string) => new ApiError('English text', 409, [{ field: 'reason', issue: reason }]);

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState({ chatId: 'chat-1', loading: false });
  useWorkbenchStore.setState({ isOpen: false, activeTab: 'files' });
  kit.isolateChat.mockResolvedValue(isolation());
});

describe('executeSandboxSlashCommand when it cannot start', () => {
  it('says there is no chat to work on and asks nothing of the server', async () => {
    useChatStore.setState({ chatId: undefined });

    await expect(executeSandboxSlashCommand()).resolves.toEqual({ success: false, error: 'No active chat' });

    expect(kit.showToast).toHaveBeenCalledWith('commands.builtin.noActiveChat', undefined, { type: 'info' });
    expect(kit.isolateChat).not.toHaveBeenCalled();
  });

  it('waits for the reply that is running instead of asking the server to refuse it', async () => {
    useChatStore.setState({ loading: true });

    await expect(executeSandboxSlashCommand()).resolves.toMatchObject({ success: false });

    expect(kit.showToast).toHaveBeenCalledWith('commands.builtin.sandboxBusy', undefined, { type: 'warning' });
    expect(kit.isolateChat).not.toHaveBeenCalled();
    expect(kit.loadingToast).not.toHaveBeenCalled();
  });
});

describe('executeSandboxSlashCommand when it works', () => {
  it('makes the copies, says how many, and shows them in the workbench', async () => {
    kit.isolateChat.mockResolvedValue(isolation({ worktrees: [copy('api'), copy('web')], created: ['api', 'web'] }));

    await expect(executeSandboxSlashCommand()).resolves.toEqual(DONE);

    expect(kit.isolateChat).toHaveBeenCalledExactlyOnceWith('chat-1');
    expect(kit.loadingToast).toHaveBeenCalledWith('[commands.builtin.sandboxWorking]');
    expect(kit.dismissToast).toHaveBeenCalledWith('loading-toast');
    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith(
      'commands.builtin.sandboxCreated',
      { count: 2 },
      { type: 'success' },
    );
    expect(kit.announce).toHaveBeenCalledExactlyOnceWith('chat-1');
    expect(useWorkbenchStore.getState()).toMatchObject({ isOpen: true, activeTab: 'worktrees' });
  });

  it('says the chat already works in copies when none had to be made', async () => {
    kit.isolateChat.mockResolvedValue(isolation({ worktrees: [copy('api'), copy('web')], created: [] }));

    await expect(executeSandboxSlashCommand()).resolves.toEqual(DONE);

    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith(
      'commands.builtin.sandboxAlready',
      { count: 2 },
      { type: 'success' },
    );
  });

  it('warns, with the total, that uncommitted files of the folders are not in the copies', async () => {
    kit.isolateChat.mockResolvedValue(isolation({ uncommittedInSource: { '/work/api': 3, '/work/web': 2 } }));

    await executeSandboxSlashCommand();

    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith(
      'commands.builtin.sandboxCreated',
      { count: 1 },
      { type: 'success', descriptionKey: 'commands.builtin.sandboxUncommitted', descriptionValues: { count: 5 } },
    );
  });

  it('does not warn about nothing', async () => {
    kit.isolateChat.mockResolvedValue(isolation({ uncommittedInSource: { '/work/api': 0 } }));

    await executeSandboxSlashCommand();

    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith(
      'commands.builtin.sandboxCreated',
      { count: 1 },
      { type: 'success' },
    );
  });

  it('only says so, and opens nothing, when no folder of the chat could be copied', async () => {
    kit.isolateChat.mockResolvedValue(
      isolation({
        worktrees: [],
        created: [],
        skipped: [{ root: '/work/notes', reason: 'not-a-repository', message: 'not a git repository' }],
      }),
    );

    await expect(executeSandboxSlashCommand()).resolves.toEqual(DONE);

    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith('commands.builtin.sandboxNothing', undefined, {
      type: 'info',
    });
    expect(kit.announce).not.toHaveBeenCalled();
    expect(useWorkbenchStore.getState()).toMatchObject({ isOpen: false, activeTab: 'files' });
  });
});

describe('executeSandboxSlashCommand when the server refuses', () => {
  it.each([
    { reason: 'chat-busy', key: 'sandboxBusy', type: 'warning' },
    { reason: 'incognito-chat', key: 'sandboxIncognito', type: 'warning' },
    { reason: 'unreadable', key: 'sandboxFailed', type: 'error' },
  ])('tells $reason as $key and leaves the workbench alone', async ({ reason, key, type }) => {
    kit.isolateChat.mockRejectedValue(refusal(reason));

    await expect(executeSandboxSlashCommand()).resolves.toEqual({ success: false, error: 'Sandbox failed' });

    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith(`commands.builtin.${key}`, undefined, { type });
    expect(kit.dismissToast).toHaveBeenCalledWith('loading-toast');
    expect(kit.announce).not.toHaveBeenCalled();
    expect(useWorkbenchStore.getState().isOpen).toBe(false);
  });

  it('tells a failure that is not an answer of the server as a plain failure', async () => {
    kit.isolateChat.mockRejectedValue(new TypeError('Failed to fetch'));

    await expect(executeSandboxSlashCommand()).resolves.toMatchObject({ success: false });

    expect(kit.showToast).toHaveBeenCalledExactlyOnceWith('commands.builtin.sandboxFailed', undefined, {
      type: 'error',
    });
  });
});
