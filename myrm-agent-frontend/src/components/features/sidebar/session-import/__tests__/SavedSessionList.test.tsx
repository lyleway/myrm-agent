import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { SavedSession } from '@/services/agentSessionTypes';

import { SavedSessionList, type SavedSessionListProps } from '../SavedSessionList';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

const threeHoursAgo = () => Math.floor(Date.now() / 1000) - 3 * 3600;

const saved = (overrides: Partial<SavedSession> = {}): SavedSession => ({
  sessionId: 's-1',
  title: 'Fix the build',
  cwd: '/Users/me/api',
  createdAt: threeHoursAgo() - 600,
  updatedAt: threeHoursAgo(),
  chatId: null,
  taskId: null,
  ...overrides,
});

function setup(overrides: Partial<SavedSessionListProps> = {}) {
  const handlers = { onImport: vi.fn(), onOpen: vi.fn(), onMore: vi.fn(), onRetry: vi.fn() };
  const props: SavedSessionListProps = {
    sessions: [saved()],
    showFolder: true,
    importing: null,
    hasMore: false,
    loadingMore: false,
    failure: null,
    ...handlers,
    ...overrides,
  };
  render(<SavedSessionList {...props} />);
  return { ...handlers, user: userEvent.setup() };
}

const rows = () => screen.getAllByTestId('import-session-row');

describe('SavedSessionList rows', () => {
  it('says what each conversation is, when it was last used and the folder it ran in', () => {
    setup();

    const [row] = rows();
    expect(within(row).getByText('Fix the build')).toBeVisible();
    expect(within(row).getByText('3 hours ago')).toBeVisible();
    expect(within(row).getByText('~/api')).toBeVisible();
  });

  it('leaves the folder out when the list is already about one folder', () => {
    setup({ showFolder: false });

    expect(screen.queryByText('~/api')).not.toBeInTheDocument();
  });

  it('dates a conversation by its last use, else by its start, else not at all', () => {
    setup({
      sessions: [
        saved({ sessionId: 'a', updatedAt: threeHoursAgo(), createdAt: threeHoursAgo() - 2 * 86400 }),
        saved({ sessionId: 'b', updatedAt: null, createdAt: threeHoursAgo() - 7200 }),
        saved({ sessionId: 'c', updatedAt: null, createdAt: null }),
      ],
    });

    const [used, started, undated] = rows();
    expect(within(used).getByText('3 hours ago')).toBeVisible();
    expect(within(started).getByText('5 hours ago')).toBeVisible();
    expect(within(undated).queryByText(/ago|now/)).not.toBeInTheDocument();
  });

  it('gives a conversation without a title a name', () => {
    setup({ sessions: [saved({ title: '   ' })] });

    expect(screen.getByText('Untitled conversation')).toBeVisible();
  });

  it('does not repeat the folder when the agent did not say it', () => {
    setup({ sessions: [saved({ cwd: null })] });

    expect(within(rows()[0]).queryByText('·')).not.toBeInTheDocument();
  });
});

describe('what can be done with a conversation', () => {
  it('imports one that is not in Myrm yet', async () => {
    const entry = saved();
    const { onImport, user } = setup({ sessions: [entry] });

    await user.click(screen.getByRole('button', { name: 'Import Fix the build' }));

    expect(onImport).toHaveBeenCalledExactlyOnceWith(entry);
  });

  it('opens the chat of one that is in Myrm already, rather than offering it twice', async () => {
    const { onImport, onOpen, user } = setup({ sessions: [saved({ chatId: 'chat-7' })] });

    expect(screen.queryByRole('button', { name: /^Import/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Open Fix the build' }));

    expect(onOpen).toHaveBeenCalledExactlyOnceWith('chat-7');
    expect(onImport).not.toHaveBeenCalled();
  });

  it('only names a conversation a task continues, since a second owner would split it', () => {
    setup({ sessions: [saved({ taskId: 'task-2' })] });

    expect(within(rows()[0]).getByText('In a task')).toBeVisible();
    expect(within(rows()[0]).queryByRole('button')).not.toBeInTheDocument();
  });

  it('opens the chat when a conversation is both in a chat and in a task', () => {
    setup({ sessions: [saved({ chatId: 'chat-7', taskId: 'task-2' })] });

    expect(screen.getByRole('button', { name: 'Open Fix the build' })).toBeVisible();
    expect(screen.queryByText('In a task')).not.toBeInTheDocument();
  });

  it('keeps the others waiting while one is being brought in', () => {
    setup({
      sessions: [saved({ sessionId: 'a', title: 'First' }), saved({ sessionId: 'b', title: 'Second' })],
      importing: 'a',
    });

    const [first, second] = rows();
    expect(within(first).getByRole('button')).toBeDisabled();
    expect(first.querySelector('.animate-spin')).not.toBeNull();
    expect(within(second).getByRole('button')).toBeDisabled();
    expect(second.querySelector('.animate-spin')).toBeNull();
  });

  it('does not stop the chats from being opened while one is being brought in', async () => {
    const { onOpen, user } = setup({
      sessions: [
        saved({ sessionId: 'a', title: 'First' }),
        saved({ sessionId: 'b', title: 'Second', chatId: 'chat-b' }),
      ],
      importing: 'a',
    });

    await user.click(screen.getByRole('button', { name: 'Open Second' }));

    expect(onOpen).toHaveBeenCalledExactlyOnceWith('chat-b');
  });
});

describe('the end of the list', () => {
  it('asks for the next page when more is pressed', async () => {
    const { onMore, user } = setup({ hasMore: true });

    await user.click(screen.getByRole('button', { name: 'Show more' }));

    expect(onMore).toHaveBeenCalledTimes(1);
  });

  it('shows no button for more at the end', () => {
    setup({ hasMore: false });

    expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
  });

  it('shows that more is on its way', () => {
    setup({ hasMore: true, loadingMore: true });

    expect(screen.getByRole('button', { name: 'Show more' })).toBeDisabled();
  });

  it('says why a page could not be read, and tries again instead of offering more', async () => {
    const { onRetry, user } = setup({ hasMore: true, failure: 'source_unavailable' });

    expect(screen.getByRole('alert')).toHaveTextContent("Couldn't read the agent's saved conversations.");
    expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));

    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
