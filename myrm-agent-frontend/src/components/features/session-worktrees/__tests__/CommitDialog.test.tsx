import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { Commit } from '@/services/sessionWorktreeTypes';
import { deferred } from '@/test-utils/deferred';

import { CommitDialog } from '../CommitDialog';
import { changed, worktreeState } from './fixtures';

const hoisted = vi.hoisted(() => ({ commit: vi.fn(), success: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/lib/utils/toast', () => ({ toast: { success: (...args: unknown[]) => hoisted.success(...args) } }));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  commitWorktree: (...args: unknown[]) => hoisted.commit(...args),
}));

const refusal = (reason: string) => new ApiError('English text', 409, [{ field: 'reason', issue: reason }]);

function renderDialog(open = true) {
  const onClose = vi.fn();
  const onDone = vi.fn();
  render(
    <CommitDialog
      open={open}
      chatId="chat-1"
      state={worktreeState({ files: [changed('a.ts'), changed('b.ts')] })}
      onClose={onClose}
      onDone={onDone}
    />,
  );
  return { onClose, onDone };
}

const message = () => screen.getByLabelText('Commit message');
const commit = () => screen.getByRole('button', { name: /^Commit(ting\.\.\.)?$/ });
const cancel = () => screen.getByRole('button', { name: 'Cancel' });
const write = (text: string) => fireEvent.change(message(), { target: { value: text } });

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.commit.mockResolvedValue({ sha: 'abc', files: 2 } satisfies Commit);
});

describe('CommitDialog', () => {
  it('shows nothing while it is closed', () => {
    renderDialog(false);

    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('says how many files go into the commit and on which branch, and that only the copy changes', () => {
    renderDialog();

    expect(screen.getByText(/^2 changed files on myrm\/chat-1 will be committed\./)).toBeInTheDocument();
    expect(screen.getByText(/your own folder is not touched/)).toBeInTheDocument();
  });

  it('cannot commit without a message, nor with one of only spaces', () => {
    renderDialog();
    expect(commit()).toBeDisabled();

    write('   \n ');
    expect(commit()).toBeDisabled();

    write('Fix the parser');
    expect(commit()).toBeEnabled();
  });

  it('commits with the message without the spaces around it, tells how many files, and is done', async () => {
    const { onDone } = renderDialog();
    write('  Fix the parser  ');

    fireEvent.click(commit());

    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.commit).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1', 'Fix the parser');
    expect(hoisted.success).toHaveBeenCalledExactlyOnceWith('Committed 2 files');
    expect(message()).toHaveValue('');
  });

  it.each([
    { name: 'Ctrl', key: { ctrlKey: true } },
    { name: 'Cmd', key: { metaKey: true } },
  ])('commits on $name+Enter, and not on a plain Enter that only starts a new line', async ({ key }) => {
    const { onDone } = renderDialog();
    write('Fix');

    fireEvent.keyDown(message(), { key: 'Enter' });
    await act(async () => undefined);
    expect(hoisted.commit).not.toHaveBeenCalled();

    fireEvent.keyDown(message(), { key: 'Enter', ...key });
    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.commit).toHaveBeenCalledTimes(1);
  });

  it('does not commit on the shortcut without a message', async () => {
    renderDialog();

    fireEvent.keyDown(message(), { key: 'Enter', ctrlKey: true });
    await act(async () => undefined);

    expect(hoisted.commit).not.toHaveBeenCalled();
  });

  it('stays busy and cannot be dismissed while the commit is being made, then asks only once', async () => {
    const pending = deferred<Commit>();
    hoisted.commit.mockReturnValue(pending.promise);
    const { onClose, onDone } = renderDialog();
    write('Fix');

    fireEvent.click(commit());
    fireEvent.keyDown(message(), { key: 'Enter', ctrlKey: true });

    expect(commit()).toHaveTextContent('Committing...');
    expect(commit()).toBeDisabled();
    expect(cancel()).toBeDisabled();
    expect(message()).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    expect(hoisted.commit).toHaveBeenCalledTimes(1);

    await act(async () => pending.resolve({ sha: 'abc', files: 2 }));
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it('says in the interface language why it failed, keeps the message, and can be tried again', async () => {
    hoisted.commit.mockRejectedValueOnce(refusal('nothing-to-commit'));
    const { onDone } = renderDialog();
    write('Fix');

    fireEvent.click(commit());

    expect(await screen.findByRole('alert')).toHaveTextContent('There is nothing to commit.');
    expect(onDone).not.toHaveBeenCalled();
    expect(message()).toHaveValue('Fix');
    expect(commit()).toBeEnabled();

    fireEvent.click(commit());
    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('closes from Cancel and forgets the failure it showed', async () => {
    hoisted.commit.mockRejectedValue(refusal('chat-busy'));
    const { onClose } = renderDialog();
    write('Fix');
    fireEvent.click(commit());
    await screen.findByRole('alert');

    fireEvent.click(cancel());

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('closes from Escape while idle', () => {
    const { onClose } = renderDialog();

    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
