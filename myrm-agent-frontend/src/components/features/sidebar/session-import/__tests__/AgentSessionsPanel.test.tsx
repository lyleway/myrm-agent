import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import { importAgentSession, listAgentSessions } from '@/services/agentSessions';
import type { SavedSession, SavedSessionPage, SessionAgent } from '@/services/agentSessionTypes';
import { deferred } from '@/test-utils/deferred';

import { AgentSessionsPanel } from '../AgentSessionsPanel';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/services/agentSessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/agentSessions')>()),
  listAgentSessions: vi.fn(),
  importAgentSession: vi.fn(),
}));

const CLAUDE: SessionAgent = { name: 'claude', backend: 'claude', needsFolder: false };
const CODEX: SessionAgent = { name: 'codex', backend: 'codex', needsFolder: false };
const GEMINI: SessionAgent = { name: 'gemini', backend: 'acp', needsFolder: true };

const saved = (sessionId: string, overrides: Partial<SavedSession> = {}): SavedSession => ({
  sessionId,
  title: `Talk ${sessionId}`,
  cwd: '/Users/me/api',
  createdAt: 1_700_000_000,
  updatedAt: 1_700_000_100,
  chatId: null,
  taskId: null,
  ...overrides,
});

const page = (sessions: SavedSession[], nextCursor: string | null = null): SavedSessionPage => ({
  sessions,
  nextCursor,
});

const refusal = (reason: string) => new ApiError('refused', 409, [{ field: 'reason', issue: reason }]);

function setup(agents: SessionAgent[] = [CLAUDE]) {
  const onImported = vi.fn();
  const onOpen = vi.fn();
  render(<AgentSessionsPanel agents={agents} onImported={onImported} onOpen={onOpen} />);
  return { onImported, onOpen, user: userEvent.setup() };
}

const importButton = (title: string) => screen.findByRole('button', { name: `Import ${title}` });

beforeEach(() => {
  localStorage.clear();
  vi.mocked(listAgentSessions).mockReset();
  vi.mocked(importAgentSession).mockReset();
});

describe('listing', () => {
  it('shows a placeholder while the agent is asked, then the conversations', async () => {
    const answer = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions).mockReturnValue(answer.promise);
    setup();

    expect(screen.getByText('Loading conversations')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Saved conversations' })).not.toBeInTheDocument();

    answer.resolve(page([saved('a'), saved('b')]));

    expect(await importButton('Talk a')).toBeVisible();
    expect(screen.getByRole('list', { name: 'Saved conversations' })).toBeVisible();
    expect(screen.queryByText('Loading conversations')).not.toBeInTheDocument();
  });

  it('draws no choice of agent when there is one', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a')]));
    setup([CLAUDE]);

    await importButton('Talk a');

    expect(screen.queryByRole('group', { name: 'Choose an agent' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'claude' })).not.toBeInTheDocument();
  });

  it('says there is nothing yet, in the words of what was asked', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([]));
    setup([CLAUDE]);

    expect(await screen.findByText('No saved conversations here yet.')).toBeVisible();
  });

  it('says why the agent could not be read, and asks again on request', async () => {
    vi.mocked(listAgentSessions)
      .mockRejectedValueOnce(refusal('source_unavailable'))
      .mockResolvedValue(page([saved('a')]));
    const { user } = setup();

    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't read the agent's saved conversations.");
    await user.click(screen.getByRole('button', { name: 'Try again' }));

    expect(await importButton('Talk a')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows more on request and keeps what was shown', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page([saved('a')], 'cursor-2'))
      .mockResolvedValueOnce(page([saved('b')]));
    const { user } = setup();

    await user.click(await screen.findByRole('button', { name: 'Show more' }));

    expect(await importButton('Talk b')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Import Talk a' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
  });

  it('starts again from the first page when the list went out of date', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page([saved('a')], 'cursor-2'))
      .mockRejectedValueOnce(refusal('invalid_cursor'))
      .mockResolvedValueOnce(page([saved('fresh')]));
    const { user } = setup();

    await user.click(await screen.findByRole('button', { name: 'Show more' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The list is out of date. Show it again.');
    await user.click(screen.getByRole('button', { name: 'Try again' }));

    expect(await importButton('Talk fresh')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Import Talk a' })).not.toBeInTheDocument();
    expect(vi.mocked(listAgentSessions).mock.calls[2][0]).toEqual({ agent: 'claude', folder: undefined });
  });

  it('opens the chat of a conversation that is in Myrm already', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a', { chatId: 'chat-5' })]));
    const { onOpen, user } = setup();

    await user.click(await screen.findByRole('button', { name: 'Open Talk a' }));

    expect(onOpen).toHaveBeenCalledExactlyOnceWith('chat-5');
    expect(importAgentSession).not.toHaveBeenCalled();
  });

  it('shows where each conversation ran when the list is not about one folder', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a')]));
    setup();

    await importButton('Talk a');

    expect(screen.getByText('~/api')).toBeVisible();
  });
});

describe('several agents', () => {
  it('lists the first agent, and the conversations of another when it is chosen', async () => {
    vi.mocked(listAgentSessions).mockImplementation(async ({ agent }) => page([saved(`${agent}-1`)]));
    const { user } = setup([CLAUDE, CODEX]);

    expect(await importButton('Talk claude-1')).toBeVisible();
    expect(screen.getByRole('group', { name: 'Choose an agent' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'claude' })).toHaveAttribute('aria-pressed', 'true');

    await user.click(screen.getByRole('button', { name: 'codex' }));

    expect(await importButton('Talk codex-1')).toBeVisible();
    expect(screen.getByRole('button', { name: 'codex' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'claude' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByRole('button', { name: 'Import Talk claude-1' })).not.toBeInTheDocument();
  });

  it('forgets the failure of an import when another agent is chosen', async () => {
    vi.mocked(listAgentSessions).mockImplementation(async ({ agent }) => page([saved(`${agent}-1`)]));
    vi.mocked(importAgentSession).mockRejectedValue(refusal('session_not_found'));
    const { user } = setup([CLAUDE, CODEX]);

    await user.click(await importButton('Talk claude-1'));
    expect(await screen.findByRole('alert')).toHaveTextContent('That conversation is no longer there.');
    await user.click(screen.getByRole('button', { name: 'codex' }));

    await importButton('Talk codex-1');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('an agent that lists by folder', () => {
  it('asks for the folder first, and reads nothing until one is chosen', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('g1')]));
    const { user } = setup([GEMINI]);

    expect(screen.getByLabelText('Project folder')).toBeVisible();
    expect(listAgentSessions).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText('Project folder'), '/work/api{Enter}');

    expect(await importButton('Talk g1')).toBeVisible();
    expect(listAgentSessions).toHaveBeenCalledExactlyOnceWith({ agent: 'gemini', folder: '/work/api' });
  });

  it('does not repeat the folder on each row, and says when the folder has nothing', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page([saved('g1')]))
      .mockResolvedValueOnce(page([]));
    const { user } = setup([GEMINI]);

    await user.type(screen.getByLabelText('Project folder'), '/work/api{Enter}');
    await importButton('Talk g1');
    expect(screen.queryByText('~/api')).not.toBeInTheDocument();

    await user.clear(screen.getByLabelText('Project folder'));
    await user.type(screen.getByLabelText('Project folder'), '/work/empty{Enter}');

    expect(await screen.findByText('No saved conversations for this folder.')).toBeVisible();
  });

  it('brings in a conversation of the folder the list was read for', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('g1', { title: 'Port the API' })]));
    vi.mocked(importAgentSession).mockResolvedValue({ chatId: 'chat-g', created: true, continues: true });
    const { onImported, user } = setup([GEMINI]);

    await user.type(screen.getByLabelText('Project folder'), '/work/api{Enter}');
    await user.click(await importButton('Port the API'));

    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
    expect(importAgentSession).toHaveBeenCalledExactlyOnceWith({
      agent: 'gemini',
      sessionId: 'g1',
      folder: '/work/api',
    });
  });

  it('does not send the folder to an agent that does not list by folder', async () => {
    vi.mocked(listAgentSessions).mockImplementation(async ({ agent }) => page([saved(`${agent}-1`)]));
    vi.mocked(importAgentSession).mockResolvedValue({ chatId: 'chat-c', created: true, continues: true });
    const { user } = setup([GEMINI, CLAUDE]);

    await user.type(screen.getByLabelText('Project folder'), '/work/api{Enter}');
    await importButton('Talk gemini-1');
    await user.click(screen.getByRole('button', { name: 'claude' }));
    await user.click(await importButton('Talk claude-1'));

    await waitFor(() => expect(importAgentSession).toHaveBeenCalledTimes(1));
    expect(importAgentSession).toHaveBeenCalledWith({ agent: 'claude', sessionId: 'claude-1', folder: undefined });
  });

  it('keeps the folder when another agent that lists by folder is chosen', async () => {
    const OPENCODE: SessionAgent = { name: 'opencode', backend: 'acp', needsFolder: true };
    vi.mocked(listAgentSessions).mockImplementation(async ({ agent }) => page([saved(`${agent}-1`)]));
    const { user } = setup([GEMINI, OPENCODE]);

    await user.type(screen.getByLabelText('Project folder'), '/work/api{Enter}');
    await importButton('Talk gemini-1');
    await user.click(screen.getByRole('button', { name: 'opencode' }));

    expect(await importButton('Talk opencode-1')).toBeVisible();
    expect(listAgentSessions).toHaveBeenLastCalledWith({ agent: 'opencode', folder: '/work/api' });
    expect(screen.getByLabelText('Project folder')).toHaveValue('/work/api');
  });
});

describe('bringing a conversation in', () => {
  it('hands over what was brought in, titled as the list showed it', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a', { title: 'Fix the build' })]));
    vi.mocked(importAgentSession).mockResolvedValue({ chatId: 'chat-1', created: true, continues: true });
    const { onImported, user } = setup([CODEX]);

    await user.click(await importButton('Fix the build'));

    await waitFor(() =>
      expect(onImported).toHaveBeenCalledExactlyOnceWith({
        kind: 'saved',
        title: 'Fix the build',
        chatId: 'chat-1',
        agent: 'codex',
        created: true,
        continues: true,
      }),
    );
    expect(importAgentSession).toHaveBeenCalledExactlyOnceWith({ agent: 'codex', sessionId: 'a', folder: undefined });
  });

  it('gives an untitled conversation a name, and passes on that the agent cannot carry on or that it existed', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a', { title: '' })]));
    vi.mocked(importAgentSession).mockResolvedValue({ chatId: 'chat-3', created: false, continues: false });
    const { onImported, user } = setup();

    await user.click(await importButton('Untitled conversation'));

    await waitFor(() =>
      expect(onImported).toHaveBeenCalledExactlyOnceWith({
        kind: 'saved',
        title: 'Untitled conversation',
        chatId: 'chat-3',
        agent: 'claude',
        created: false,
        continues: false,
      }),
    );
  });

  it('shows the one being brought in and holds the others until it is done', async () => {
    const answer = deferred<{ chatId: string; created: boolean; continues: boolean }>();
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a'), saved('b')]));
    vi.mocked(importAgentSession).mockReturnValue(answer.promise);
    const { user } = setup();

    await user.click(await importButton('Talk a'));

    const [first, second] = screen.getAllByTestId('import-session-row');
    await waitFor(() => expect(within(first).getByRole('button')).toBeDisabled());
    expect(within(second).getByRole('button')).toBeDisabled();
    expect(importAgentSession).toHaveBeenCalledTimes(1);
    answer.resolve({ chatId: 'chat-1', created: true, continues: true });
  });

  it.each([
    ['in_use_by_task', "A task is continuing this conversation, so it can't be brought into a chat."],
    ['empty', 'This conversation has no messages to show.'],
    ['too_large', 'This conversation is too large to bring in.'],
    [
      'source_unavailable',
      "Couldn't read the agent's saved conversations. Check that it is installed and signed in, then try again.",
    ],
  ])('says in its own words why a conversation was refused: %s', async (reason, sentence) => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a')]));
    vi.mocked(importAgentSession).mockRejectedValue(refusal(reason));
    const { onImported, user } = setup();

    await user.click(await importButton('Talk a'));

    expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
    expect(onImported).not.toHaveBeenCalled();
  });

  it('frees the list after a refusal, and forgets the message when the next one starts', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a')]));
    const next = deferred<{ chatId: string; created: boolean; continues: boolean }>();
    vi.mocked(importAgentSession).mockRejectedValueOnce(refusal('empty')).mockReturnValueOnce(next.promise);
    const { user } = setup();

    await user.click(await importButton('Talk a'));
    await screen.findByRole('alert');
    expect(screen.getByRole('button', { name: 'Import Talk a' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: 'Import Talk a' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    next.resolve({ chatId: 'chat-1', created: true, continues: true });
  });

  it("tells a failure it cannot name in plain words, never the server's own message", async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page([saved('a')]));
    vi.mocked(importAgentSession).mockRejectedValue(new ApiError('Traceback: boom', 500, []));
    const { user } = setup();

    await user.click(await importButton('Talk a'));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent("Couldn't bring the conversation in. Try again.");
    expect(alert).not.toHaveTextContent('Traceback');
  });
});
