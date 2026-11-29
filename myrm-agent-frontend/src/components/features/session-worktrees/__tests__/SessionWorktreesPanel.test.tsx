import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { SessionWorktreesState } from '@/hooks/session-worktrees/useSessionWorktrees';
import type { Isolation, UnavailableReason, WorktreeState } from '@/services/sessionWorktreeTypes';
import useChatStore from '@/store/useChatStore';
import { deferred } from '@/test-utils/deferred';

import { SessionWorktreesPanel } from '../SessionWorktreesPanel';
import { worktree, worktreeState } from './fixtures';

const hoisted = vi.hoisted(() => ({
  state: { status: 'loading' } as SessionWorktreesState,
  reload: vi.fn(),
  isolate: vi.fn(),
}));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/hooks/session-worktrees/useSessionWorktrees', () => ({
  useSessionWorktrees: () => ({ state: hoisted.state, reload: hoisted.reload }),
}));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  isolateChat: (...args: unknown[]) => hoisted.isolate(...args),
}));
vi.mock('../WorktreeSetupForm', () => ({ WorktreeSetupForm: () => <div data-testid="setup-form" /> }));
vi.mock('../IsolationNotice', () => ({
  IsolationNotice: ({ outcome, onDismiss }: { outcome: Isolation; onDismiss: () => void }) => (
    <div data-testid="notice">
      made {outcome.created.join(',')}
      <button type="button" onClick={onDismiss}>
        dismiss notice
      </button>
    </div>
  ),
}));
vi.mock('../WorktreeCard', () => ({
  WorktreeCard: ({
    state,
    deliveryUnavailable,
    onChanged,
  }: {
    state: WorktreeState;
    deliveryUnavailable: UnavailableReason | null;
    onChanged: () => void;
  }) => (
    <article data-testid="card" data-delivery={deliveryUnavailable ?? 'available'}>
      {state.worktree.id}
      <button type="button" onClick={onChanged}>
        changed {state.worktree.id}
      </button>
    </article>
  ),
}));

const ready = (copies: WorktreeState[], deliveryUnavailable: UnavailableReason | null = null) => {
  hoisted.state = { status: 'ready', list: { worktrees: copies, deliveryUnavailable } };
};
const isolation = (overrides: Partial<Isolation> = {}): Isolation => ({
  worktrees: [worktree()],
  created: ['wt-1'],
  skipped: [],
  uncommittedInSource: {},
  setup: {},
  ...overrides,
});
const refusal = (reason: string) => new ApiError('English text', 409, [{ field: 'reason', issue: reason }]);

const create = () => screen.getByRole('button', { name: /^(Create copies|Creating\.\.\.)$/ });
const stream = (loading: boolean) => act(() => useChatStore.setState({ loading }));

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.state = { status: 'loading' };
  hoisted.isolate.mockResolvedValue(isolation());
  useChatStore.setState({ loading: false });
});

describe('SessionWorktreesPanel reading', () => {
  it('shows that it is loading, with the setup form already at hand', () => {
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(screen.getByRole('status', { name: 'Loading copies' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Separate copies' })).toBeInTheDocument();
    expect(screen.getByTestId('setup-form')).toBeInTheDocument();
    expect(screen.queryByText('Work in a copy of your repository')).toBeNull();
  });

  it('says the copies could not be read, and reads again on request', () => {
    hoisted.state = { status: 'failed' };
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(screen.getByRole('alert')).toHaveTextContent('Could not read the copies of this chat. Please try again.');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });

  it('reads again on request from the header', () => {
    ready([worktreeState()]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });
});

describe('SessionWorktreesPanel copies', () => {
  it('shows one card per copy, and has the list read again when a card changed something', () => {
    ready([worktreeState(), worktreeState({ worktree: worktree({ id: 'wt-2', sourceRoot: '/work/web' }) })]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(screen.getAllByTestId('card').map((card) => card.textContent)).toEqual([
      expect.stringContaining('wt-1'),
      expect.stringContaining('wt-2'),
    ]);
    expect(screen.queryByText('Work in a copy of your repository')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'changed wt-2' }));
    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });

  it('passes the cards what the connection cannot do, and tells the person once', () => {
    ready([worktreeState()], 'remote');
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(screen.getByTestId('card')).toHaveAttribute('data-delivery', 'remote');
    expect(screen.getByText(/only works from that computer/)).toBeInTheDocument();
  });

  it('words the hosted case differently', () => {
    ready([worktreeState()], 'deployment');
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(screen.getByText(/A hosted deployment has no git account of yours/)).toBeInTheDocument();
  });

  it('says nothing about delivery when it is available, or when there is no copy to deliver', () => {
    ready([worktreeState()]);
    const { unmount } = render(<SessionWorktreesPanel chatId="chat-1" />);
    expect(screen.queryByText(/git account/)).toBeNull();
    unmount();

    ready([], 'deployment');
    render(<SessionWorktreesPanel chatId="chat-1" />);
    expect(screen.queryByText(/git account/)).toBeNull();
  });
});

describe('SessionWorktreesPanel making copies', () => {
  it('invites the person to create copies when there are none', () => {
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(screen.getByText('Work in a copy of your repository')).toBeInTheDocument();
    expect(create()).toBeEnabled();
    expect(screen.queryByTestId('card')).toBeNull();
  });

  it('creates copies for this chat, has the list read again, and shows what that left to know', async () => {
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    fireEvent.click(create());

    expect(await screen.findByTestId('notice')).toHaveTextContent('made wt-1');
    expect(hoisted.isolate).toHaveBeenCalledExactlyOnceWith('chat-1');
    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });

  it('is busy while creating and asks the server once however often it is pressed', async () => {
    const pending = deferred<Isolation>();
    hoisted.isolate.mockReturnValue(pending.promise);
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    fireEvent.click(create());
    fireEvent.click(create());

    expect(create()).toHaveTextContent('Creating...');
    expect(create()).toBeDisabled();
    expect(hoisted.isolate).toHaveBeenCalledTimes(1);

    await act(async () => pending.resolve(isolation()));
    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });

  it('cannot create while a reply is running, and says to wait', () => {
    useChatStore.setState({ loading: true });
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    expect(create()).toBeDisabled();
    expect(screen.getByText('Wait for the current reply to finish first.')).toBeInTheDocument();
    fireEvent.click(create());
    expect(hoisted.isolate).not.toHaveBeenCalled();
  });

  it('can create again once the reply is done', () => {
    useChatStore.setState({ loading: true });
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    stream(false);

    expect(create()).toBeEnabled();
    expect(screen.queryByText('Wait for the current reply to finish first.')).toBeNull();
  });

  it('says in the interface language why creating failed, and shows no notice', async () => {
    hoisted.isolate.mockRejectedValue(refusal('chat-busy'));
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);

    fireEvent.click(create());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The agent is still working. Wait for the reply to finish and try again.',
    );
    expect(screen.queryByTestId('notice')).toBeNull();
    expect(hoisted.reload).not.toHaveBeenCalled();
  });

  it('dismisses the notice', async () => {
    ready([]);
    render(<SessionWorktreesPanel chatId="chat-1" />);
    fireEvent.click(create());
    await screen.findByTestId('notice');

    fireEvent.click(screen.getByRole('button', { name: 'dismiss notice' }));

    expect(screen.queryByTestId('notice')).toBeNull();
  });
});

describe('SessionWorktreesPanel while the agent works', () => {
  it('reads the copies again when a reply finishes, which is when the agent has changed them', () => {
    ready([worktreeState()]);
    useChatStore.setState({ loading: true });
    render(<SessionWorktreesPanel chatId="chat-1" />);
    expect(hoisted.reload).not.toHaveBeenCalled();

    stream(false);

    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });

  it('does not read again when a reply starts, nor on opening, nor while nothing is running', () => {
    ready([worktreeState()]);
    render(<SessionWorktreesPanel chatId="chat-1" />);
    expect(hoisted.reload).not.toHaveBeenCalled();

    stream(true);
    expect(hoisted.reload).not.toHaveBeenCalled();

    stream(false);
    stream(false);
    expect(hoisted.reload).toHaveBeenCalledTimes(1);
  });
});
