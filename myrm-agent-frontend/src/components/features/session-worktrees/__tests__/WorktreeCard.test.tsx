import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { UnavailableReason, WorktreeState } from '@/services/sessionWorktreeTypes';

import { WorktreeCard } from '../WorktreeCard';
import { changed, worktree, worktreeState } from './fixtures';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

vi.mock('../CommitDialog', async () => (await import('./dialogStub')).dialogStub('CommitDialog', 'commit'));
vi.mock('../PushDialog', async () => (await import('./dialogStub')).dialogStub('PushDialog', 'push'));
vi.mock('../PullRequestDialog', async () =>
  (await import('./dialogStub')).dialogStub('PullRequestDialog', 'pullRequest'),
);
vi.mock('../RemoveDialog', async () => (await import('./dialogStub')).dialogStub('RemoveDialog', 'remove'));
vi.mock('../WorktreeDiffList', () => ({
  WorktreeDiffList: ({ worktreeId, refreshKey }: { worktreeId: string; refreshKey: string }) => (
    <div data-testid="diff-list" data-refresh={refreshKey}>
      changes of {worktreeId}
    </div>
  ),
}));

function renderCard(
  state: WorktreeState,
  {
    deliveryUnavailable = null,
    onChanged = vi.fn(),
  }: { deliveryUnavailable?: UnavailableReason | null; onChanged?: () => void } = {},
) {
  const view = render(
    <WorktreeCard chatId="chat-1" state={state} deliveryUnavailable={deliveryUnavailable} onChanged={onChanged} />,
  );
  return {
    onChanged,
    again: (next: WorktreeState) =>
      view.rerender(
        <WorktreeCard chatId="chat-1" state={next} deliveryUnavailable={deliveryUnavailable} onChanged={onChanged} />,
      ),
  };
}

const button = (name: string) => screen.queryByRole('button', { name });
const opened = (name: string) => screen.getByTestId(`${name}-dialog`).getAttribute('data-open') === 'true';

describe('WorktreeCard what it says', () => {
  it('names the repository by its folder, with the branch the copy works on and the one it came from', () => {
    renderCard(worktreeState());

    expect(screen.getByRole('article', { name: 'api' })).toBeInTheDocument();
    expect(screen.getByText('myrm/chat-1')).toBeInTheDocument();
    expect(screen.getByText('from main')).toBeInTheDocument();
    expect(screen.getByTitle('/work/api')).toHaveTextContent('api');
  });

  it('leaves out the origin of a copy that came from no branch', () => {
    renderCard(worktreeState({ worktree: worktree({ baseBranch: null }) }));

    expect(screen.queryByText(/^from\b/)).toBeNull();
  });

  it('says a copy without changes is clean', () => {
    renderCard(worktreeState());

    expect(screen.getByText('No uncommitted changes')).toBeInTheDocument();
  });

  it('counts the uncommitted files, saying so when more exist than were read', () => {
    renderCard(worktreeState({ files: [changed('a.ts'), changed('b.ts')] }));
    expect(screen.getByText('2 uncommitted files')).toBeInTheDocument();
  });

  it('writes one file in the singular and a truncated list with a plus', () => {
    const { again } = renderCard(worktreeState({ files: [changed('a.ts')] }));
    expect(screen.getByText('1 uncommitted file')).toBeInTheDocument();

    again(worktreeState({ files: Array.from({ length: 200 }, (_, i) => changed(`f${i}.ts`)), filesTruncated: true }));
    expect(screen.getByText('200+ uncommitted files')).toBeInTheDocument();
  });

  it('counts commits, and says they are pushed once the remote has them all', () => {
    const { again } = renderCard(worktreeState({ commits: 2 }));
    expect(screen.getByText(/^2 commits · No uncommitted changes/)).toBeInTheDocument();
    expect(screen.queryByText(/pushed/)).toBeNull();

    again(worktreeState({ commits: 1, upstream: 'origin/myrm/chat-1', ahead: 0 }));
    expect(screen.getByText(/^1 commit \(pushed\) · /)).toBeInTheDocument();
  });

  it('does not call a branch pushed while it is ahead of its remote', () => {
    renderCard(worktreeState({ commits: 3, upstream: 'origin/myrm/chat-1', ahead: 1 }));

    expect(screen.queryByText(/\(pushed\)/)).toBeNull();
  });
});

describe('WorktreeCard what it offers next', () => {
  it('offers a commit only when there is something to commit', () => {
    const { again } = renderCard(worktreeState());
    expect(button('Commit')).toBeDisabled();

    again(worktreeState({ files: [changed('a.ts')] }));
    expect(button('Commit')).toBeEnabled();
  });

  it('offers a push once there is a commit the remote does not have, and no pull request yet', () => {
    renderCard(worktreeState({ commits: 1 }));

    expect(button('Push')).toBeInTheDocument();
    expect(button('Open pull request')).toBeNull();
  });

  it('offers a pull request once the commits are pushed, and no push', () => {
    renderCard(worktreeState({ commits: 1, upstream: 'origin/myrm/chat-1', ahead: 0 }));

    expect(button('Open pull request')).toBeInTheDocument();
    expect(button('Push')).toBeNull();
  });

  it('offers neither without a commit to deliver', () => {
    renderCard(worktreeState({ files: [changed('a.ts')] }));

    expect(button('Push')).toBeNull();
    expect(button('Open pull request')).toBeNull();
  });

  it.each<UnavailableReason>(['deployment', 'remote'])(
    'offers no push or pull request over a %s connection, which the server would refuse, but still a commit',
    (reason) => {
      renderCard(worktreeState({ commits: 2, files: [changed('a.ts')] }), { deliveryUnavailable: reason });

      expect(button('Push')).toBeNull();
      expect(button('Open pull request')).toBeNull();
      expect(button('Commit')).toBeEnabled();
    },
  );

  it('offers removal in every state', () => {
    const { again } = renderCard(worktreeState());
    expect(button('Remove')).toBeInTheDocument();

    again(worktreeState({ readable: false }));
    expect(button('Remove')).toBeInTheDocument();

    again(worktreeState({ present: false }));
    expect(button('Remove')).toBeInTheDocument();
  });
});

describe('WorktreeCard when the copy cannot be used', () => {
  it('says a copy git cannot read cannot be read, and offers nothing that needs it', () => {
    renderCard(worktreeState({ readable: false, commits: 2, files: [changed('a.ts')] }));

    expect(screen.getByText(/This copy cannot be read/)).toBeInTheDocument();
    expect(button('Commit')).toBeNull();
    expect(button('Push')).toBeNull();
    expect(button('Changes')).toBeNull();
    expect(screen.queryByText(/\d+ commits?/)).toBeNull();
  });

  it('says a copy whose folder was deleted by hand was deleted', () => {
    renderCard(worktreeState({ present: false, readable: false }));

    expect(screen.getByText(/folder was deleted/)).toBeInTheDocument();
    expect(button('Commit')).toBeNull();
  });
});

describe('WorktreeCard changes', () => {
  it('shows the changes of the copy only after they are asked for, and hides them again', () => {
    renderCard(worktreeState());
    expect(screen.queryByTestId('diff-list')).toBeNull();

    fireEvent.click(button('Changes') as HTMLElement);
    expect(screen.getByTestId('diff-list')).toHaveTextContent('changes of wt-1');
    expect(button('Changes')).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(button('Changes') as HTMLElement);
    expect(screen.queryByTestId('diff-list')).toBeNull();
  });

  it('makes the list read again whenever the copy moved', () => {
    const { again } = renderCard(worktreeState({ head: 'aaa', commits: 1 }));
    fireEvent.click(button('Changes') as HTMLElement);
    const keyOf = () => screen.getByTestId('diff-list').getAttribute('data-refresh');
    const first = keyOf();

    again(worktreeState({ head: 'bbb', commits: 1 }));
    const afterCommit = keyOf();
    again(worktreeState({ head: 'bbb', commits: 1, files: [changed('a.ts')] }));
    const afterEdit = keyOf();
    again(worktreeState({ head: 'bbb', commits: 2, files: [changed('a.ts')] }));

    expect(new Set([first, afterCommit, afterEdit, keyOf()]).size).toBe(4);
  });
});

const STEPS = [
  { start: 'Commit', dialog: 'commit', state: worktreeState({ files: [changed('a.ts')] }) },
  { start: 'Push', dialog: 'push', state: worktreeState({ commits: 1 }) },
  {
    start: 'Open pull request',
    dialog: 'pullRequest',
    state: worktreeState({ commits: 1, upstream: 'origin/myrm/chat-1' }),
  },
  { start: 'Remove', dialog: 'remove', state: worktreeState() },
];

describe('WorktreeCard steps', () => {
  it.each(STEPS)('opens only the $dialog dialog from $start', ({ start, dialog, state }) => {
    renderCard(state);
    for (const name of ['commit', 'push', 'pullRequest', 'remove']) {
      expect(opened(name)).toBe(false);
    }

    fireEvent.click(button(start) as HTMLElement);

    for (const name of ['commit', 'push', 'pullRequest', 'remove']) {
      expect(opened(name)).toBe(name === dialog);
    }
  });

  it.each(STEPS)('closes the $dialog dialog without telling the panel anything changed', ({ start, dialog, state }) => {
    const { onChanged } = renderCard(state);
    fireEvent.click(button(start) as HTMLElement);

    fireEvent.click(button(`close ${dialog}`) as HTMLElement);

    expect(opened(dialog)).toBe(false);
    expect(onChanged).not.toHaveBeenCalled();
  });

  it.each(['commit', 'push', 'remove'])('closes the %s dialog and has the list read again when it is done', (name) => {
    const state = worktreeState({ files: [changed('a.ts')], commits: 1 });
    const { onChanged } = renderCard(state);
    fireEvent.click(button({ commit: 'Commit', push: 'Push', remove: 'Remove' }[name] as string) as HTMLElement);

    fireEvent.click(button(`finish ${name}`) as HTMLElement);

    expect(opened(name)).toBe(false);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });
});
