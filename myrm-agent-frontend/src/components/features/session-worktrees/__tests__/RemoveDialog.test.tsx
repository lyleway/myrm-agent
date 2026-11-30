import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { Removal, WorktreeState } from '@/services/sessionWorktreeTypes';

import { RemoveDialog } from '../RemoveDialog';
import { changed, worktreeState } from './fixtures';

const hoisted = vi.hoisted(() => ({ remove: vi.fn(), success: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/lib/utils/toast', () => ({ toast: { success: (...args: unknown[]) => hoisted.success(...args) } }));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  removeWorktree: (...args: unknown[]) => hoisted.remove(...args),
}));

const unsaved = (count: number) =>
  new ApiError('English text', 409, [
    { field: 'reason', issue: 'undelivered-work' },
    { field: 'files', issue: String(count) },
  ]);

function renderDialog(state: WorktreeState = worktreeState()) {
  const onClose = vi.fn();
  const onDone = vi.fn();
  render(<RemoveDialog open chatId="chat-1" state={state} onClose={onClose} onDone={onDone} />);
  return { onClose, onDone };
}

const remove = () => screen.getByRole('button', { name: /^(Remove copy|Removing\.\.\.)$/ });
const consent = () => screen.queryByRole('checkbox');

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.remove.mockResolvedValue({ keptBranch: null, keptCommits: 0 } satisfies Removal);
});

describe('RemoveDialog a copy with nothing unsaved', () => {
  it('names the repository, says the folder is deleted, and asks for no consent', () => {
    renderDialog();

    expect(screen.getByText('Remove the copy of api')).toBeInTheDocument();
    expect(screen.getByText(/The copy's folder is deleted/)).toBeInTheDocument();
    expect(screen.queryByText(/made in this copy/)).toBeNull();
    expect(consent()).toBeNull();
    expect(remove()).toBeEnabled();
  });

  it('removes it without discarding, and says so', async () => {
    const { onDone } = renderDialog();

    fireEvent.click(remove());

    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.remove).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1', false);
    expect(hoisted.success).toHaveBeenCalledExactlyOnceWith('Copy removed');
  });

  it('says the commits stay in the repository, and which branch keeps them when the server kept one', async () => {
    hoisted.remove.mockResolvedValue({ keptBranch: 'myrm/chat-1', keptCommits: 2 });
    const { onDone } = renderDialog(worktreeState({ commits: 2 }));
    expect(screen.getByText('2 commits made in this copy stay in your repository.')).toBeInTheDocument();

    fireEvent.click(remove());

    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.success).toHaveBeenCalledExactlyOnceWith('Copy removed. 2 commits are kept on myrm/chat-1.');
  });

  it('writes one commit in the singular', () => {
    renderDialog(worktreeState({ commits: 1 }));

    expect(screen.getByText('1 commit made in this copy stays in your repository.')).toBeInTheDocument();
  });
});

describe('RemoveDialog a copy with uncommitted files', () => {
  const dirty = () => worktreeState({ files: [changed('a.ts'), changed('b.ts')] });

  it('will not remove until the person has agreed that the files are lost', () => {
    renderDialog(dirty());

    expect(screen.getByText('Discard 2 uncommitted files. This cannot be undone.')).toBeInTheDocument();
    expect(consent()).not.toBeChecked();
    expect(remove()).toBeDisabled();

    fireEvent.click(consent() as HTMLElement);

    expect(consent()).toBeChecked();
    expect(remove()).toBeEnabled();
  });

  it('removes with the discard flag once agreed', async () => {
    const { onDone } = renderDialog(dirty());
    fireEvent.click(consent() as HTMLElement);

    fireEvent.click(remove());

    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.remove).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1', true);
  });

  it('forgets the agreement when it is cancelled, so it is asked again the next time', () => {
    const { onClose } = renderDialog(dirty());
    fireEvent.click(consent() as HTMLElement);

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(consent()).not.toBeChecked();
  });
});

describe('RemoveDialog when the copy changed after the list was read', () => {
  it('shows the true number of files the server counted, and asks for agreement before trying again', async () => {
    hoisted.remove.mockRejectedValueOnce(unsaved(5));
    const { onDone } = renderDialog();

    fireEvent.click(remove());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The copy still has uncommitted files. Confirm that they can be discarded.',
    );
    expect(screen.getByText('Discard 5 uncommitted files. This cannot be undone.')).toBeInTheDocument();
    expect(remove()).toBeDisabled();
    expect(onDone).not.toHaveBeenCalled();

    fireEvent.click(consent() as HTMLElement);
    fireEvent.click(remove());

    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(hoisted.remove).toHaveBeenLastCalledWith('chat-1', 'wt-1', true);
  });

  it('keeps the larger count when the server counted fewer than the list did', async () => {
    hoisted.remove.mockRejectedValueOnce(unsaved(1));
    renderDialog(worktreeState({ files: [changed('a.ts'), changed('b.ts'), changed('c.ts')] }));
    fireEvent.click(consent() as HTMLElement);

    fireEvent.click(remove());

    await screen.findByRole('alert');
    expect(screen.getByText('Discard 3 uncommitted files. This cannot be undone.')).toBeInTheDocument();
  });
});

describe('RemoveDialog while and when it fails', () => {
  it('says in the interface language why the copy could not be removed, and stays open', async () => {
    hoisted.remove.mockRejectedValue(new ApiError('English text', 500, [{ field: 'reason', issue: 'remove-failed' }]));
    const { onDone, onClose } = renderDialog();

    fireEvent.click(remove());

    expect(await screen.findByRole('alert')).toHaveTextContent('The copy could not be removed. Please try again.');
    expect(onDone).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(remove()).toBeEnabled();
  });

  it('cannot be dismissed while the removal runs', async () => {
    let finish: (removal: Removal) => void = () => undefined;
    hoisted.remove.mockReturnValue(new Promise<Removal>((resolve) => (finish = resolve)));
    const { onClose } = renderDialog();

    fireEvent.click(remove());

    expect(remove()).toHaveTextContent('Removing...');
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    finish({ keptBranch: null, keptCommits: 0 });
    await vi.waitFor(() => expect(hoisted.success).toHaveBeenCalled());
  });
});
