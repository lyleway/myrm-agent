import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { PushTarget } from '@/services/sessionWorktreeTypes';
import { deferred } from '@/test-utils/deferred';

import { PushDialog } from '../PushDialog';
import { worktree, worktreeState } from './fixtures';

const hoisted = vi.hoisted(() => ({ target: vi.fn(), push: vi.fn(), success: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/lib/utils/toast', () => ({ toast: { success: (...args: unknown[]) => hoisted.success(...args) } }));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  readPushTarget: (...args: unknown[]) => hoisted.target(...args),
  pushWorktree: (...args: unknown[]) => hoisted.push(...args),
}));

const refusal = (reason: string) => new ApiError('English text', 409, [{ field: 'reason', issue: reason }]);
const target: PushTarget = { remote: 'origin', url: 'https://example.test/acme/api.git', webUrl: null };

function renderDialog(open = true) {
  const onClose = vi.fn();
  const onDone = vi.fn();
  const element = (isOpen: boolean, copy = worktree()) => (
    <PushDialog
      open={isOpen}
      chatId="chat-1"
      state={worktreeState({ worktree: copy, commits: 1 })}
      onClose={onClose}
      onDone={onDone}
    />
  );
  const view = render(element(open));
  return {
    onClose,
    onDone,
    setOpen: (isOpen: boolean) => view.rerender(element(isOpen)),
    showCopy: (copy: ReturnType<typeof worktree>) => view.rerender(element(true, copy)),
  };
}

const push = () => screen.getByRole('button', { name: /^Push(ing\.\.\.)?$/ });
const cancel = () => screen.getByRole('button', { name: 'Cancel' });

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.target.mockResolvedValue(target);
  hoisted.push.mockResolvedValue(target);
});

describe('PushDialog before it pushes', () => {
  it('asks nothing of the server while it is closed', () => {
    renderDialog(false);

    expect(hoisted.target).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('shows where the push would go before offering it, and cannot push until that is known', async () => {
    const pending = deferred<PushTarget>();
    hoisted.target.mockReturnValue(pending.promise);
    renderDialog();

    expect(screen.getByText('Checking where this goes')).toBeInTheDocument();
    expect(push()).toBeDisabled();

    await act(async () => pending.resolve(target));

    expect(screen.getByText('Pushing to origin')).toBeInTheDocument();
    expect(screen.getByText('https://example.test/acme/api.git')).toBeInTheDocument();
    expect(push()).toBeEnabled();
    expect(hoisted.target).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1');
  });

  it('says why there is nowhere to push to, and offers no push', async () => {
    hoisted.target.mockRejectedValue(refusal('no-remote'));
    renderDialog();

    expect(await screen.findByRole('alert')).toHaveTextContent('This repository has no remote to push to.');
    expect(push()).toBeDisabled();
  });

  it('reads the destination again every time it is opened, since the remote may have changed', async () => {
    const { setOpen } = renderDialog();
    await screen.findByText('Pushing to origin');
    hoisted.target.mockResolvedValue({ remote: 'upstream', url: 'https://example.test/other/api.git', webUrl: null });

    setOpen(false);
    setOpen(true);

    expect(await screen.findByText('Pushing to upstream')).toBeInTheDocument();
    expect(hoisted.target).toHaveBeenCalledTimes(2);
  });

  it('shows nothing of an earlier destination while the next one is being read', async () => {
    const { setOpen } = renderDialog();
    await screen.findByText('Pushing to origin');
    hoisted.target.mockReturnValue(deferred<PushTarget>().promise);

    setOpen(false);
    setOpen(true);

    expect(screen.getByText('Checking where this goes')).toBeInTheDocument();
    expect(screen.queryByText('Pushing to origin')).toBeNull();
    expect(push()).toBeDisabled();
  });

  it('never lets the answer of an earlier opening stand in for the current one', async () => {
    const earlier = deferred<PushTarget>();
    const current = deferred<PushTarget>();
    hoisted.target.mockReturnValueOnce(earlier.promise).mockReturnValueOnce(current.promise);
    const { setOpen } = renderDialog();
    setOpen(false);
    setOpen(true);

    await act(async () => earlier.resolve({ remote: 'stale', url: 'https://example.test/stale.git', webUrl: null }));
    expect(screen.getByText('Checking where this goes')).toBeInTheDocument();
    expect(push()).toBeDisabled();

    await act(async () => current.resolve(target));
    expect(screen.getByText('Pushing to origin')).toBeInTheDocument();
  });

  it('does not let the failure of an earlier opening speak for the current one either', async () => {
    const earlier = deferred<PushTarget>();
    const current = deferred<PushTarget>();
    hoisted.target.mockReturnValueOnce(earlier.promise).mockReturnValueOnce(current.promise);
    const { setOpen } = renderDialog();
    setOpen(false);
    setOpen(true);

    await act(async () => earlier.reject(refusal('no-remote')));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText('Checking where this goes')).toBeInTheDocument();

    await act(async () => current.resolve(target));
    expect(screen.getByText('Pushing to origin')).toBeInTheDocument();
  });

  it('reads again for another copy, without showing the destination of the copy before', async () => {
    const { showCopy } = renderDialog();
    await screen.findByText('Pushing to origin');
    hoisted.target.mockReturnValue(deferred<PushTarget>().promise);

    showCopy(worktree({ id: 'wt-2' }));

    expect(hoisted.target).toHaveBeenLastCalledWith('chat-1', 'wt-2');
    expect(screen.getByText('Checking where this goes')).toBeInTheDocument();
    expect(screen.queryByText('Pushing to origin')).toBeNull();
  });
});

describe('PushDialog while and after it pushes', () => {
  it('pushes to the address the person was shown, tells which branch went, and is done', async () => {
    const { onDone } = renderDialog();
    await screen.findByText('Pushing to origin');

    fireEvent.click(push());

    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.push).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1', 'https://example.test/acme/api.git');
    expect(hoisted.success).toHaveBeenCalledExactlyOnceWith('Pushed myrm/chat-1');
  });

  it('stays busy and cannot be dismissed while the push runs', async () => {
    const pending = deferred<PushTarget>();
    hoisted.push.mockReturnValue(pending.promise);
    const { onClose, onDone } = renderDialog();
    await screen.findByText('Pushing to origin');

    fireEvent.click(push());

    expect(push()).toHaveTextContent('Pushing...');
    expect(push()).toBeDisabled();
    expect(cancel()).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();

    await act(async () => pending.resolve(target));
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it('says in the interface language why the remote refused, and can be tried again', async () => {
    hoisted.push.mockRejectedValueOnce(refusal('rejected'));
    const { onDone } = renderDialog();
    await screen.findByText('Pushing to origin');

    fireEvent.click(push());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The remote rejected the push, usually because it already has newer commits on this branch.',
    );
    expect(onDone).not.toHaveBeenCalled();
    expect(push()).toBeEnabled();

    fireEvent.click(push());
    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
  });

  it('closes from Cancel', async () => {
    const { onClose } = renderDialog();
    await screen.findByText('Pushing to origin');

    fireEvent.click(cancel());

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
