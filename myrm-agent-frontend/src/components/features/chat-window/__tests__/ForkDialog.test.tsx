import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { ForkConversationResponse } from '@/services/fork-api';
import type { IsolationWire, WorktreeList } from '@/services/sessionWorktreeTypes';
import useChatStore from '@/store/useChatStore';
import { deferred } from '@/test-utils/deferred';

import { ForkDialog } from '../ForkDialog';

const hoisted = vi.hoisted(() => ({ push: vi.fn(), toast: vi.fn(), fork: vi.fn(), list: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: hoisted.push }) }));
vi.mock('@/hooks/shared/useToast', () => ({ useToast: () => ({ toast: hoisted.toast }) }));
vi.mock('@/services/fork-api', () => ({ forkConversation: (...args: unknown[]) => hoisted.fork(...args) }));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  listWorktrees: (...args: unknown[]) => hoisted.list(...args),
}));

const forked = (newChatId = 'chat-2', isolation: IsolationWire | null = null): ForkConversationResponse => ({
  success: true,
  data: { new_chat_id: newChatId, parent_chat_id: 'chat-1', fork_point: 4, isolation },
});

const copy = {
  id: 'wt-1',
  source_root: '/work/api',
  path: '/home/.myrm/worktrees/api-1',
  branch: 'myrm/chat-2',
  base_branch: 'main',
  base_commit: 'abc123',
  workspace_subpath: null,
};
const isolation = (overrides: Partial<IsolationWire> = {}): IsolationWire => ({
  worktrees: [copy],
  created: ['wt-1'],
  skipped: [],
  uncommitted_in_source: {},
  setup: {},
  ...overrides,
});
const noCopies: WorktreeList = { worktrees: [], deliveryUnavailable: null };
const parentCopies = (): WorktreeList => ({
  worktrees: [
    {
      worktree: {
        id: 'wt-0',
        sourceRoot: '/work/api',
        path: '/home/.myrm/worktrees/api-0',
        branch: 'myrm/chat-1',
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

function renderDialog() {
  const onOpenChange = vi.fn();
  render(<ForkDialog open onOpenChange={onOpenChange} chatId="chat-1" messageIndex={4} />);
  return onOpenChange;
}

const create = () => screen.getByRole('button', { name: /Create Now|Creating/ });
const cancel = () => screen.getByRole('button', { name: 'Cancel' });
const regularBranch = () => screen.getByRole('button', { name: /Regular Branch/ });
const acceptance = () => screen.getByRole('button', { name: /Independent Acceptance Task/ });
const titleInput = () => screen.getByLabelText('New Conversation Title');
const scopeInput = () => screen.getByLabelText(/Audit Focus/);
const dialog = () => screen.getByRole('dialog');

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.list.mockResolvedValue(noCopies);
  useChatStore.setState({ loading: false });
});

describe('ForkDialog form', () => {
  it('names the message in people numbers, from 1', () => {
    renderDialog();

    expect(screen.getByText(/branch from message #5,/)).toBeInTheDocument();
  });

  it('starts as a regular branch without the acceptance scope field', () => {
    renderDialog();

    expect(regularBranch()).toHaveAttribute('aria-pressed', 'true');
    expect(acceptance()).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByLabelText(/Audit Focus/)).toBeNull();
  });

  it('shows the scope field only for an acceptance task and says which mode is picked', () => {
    renderDialog();

    fireEvent.click(acceptance());

    expect(acceptance()).toHaveAttribute('aria-pressed', 'true');
    expect(regularBranch()).toHaveAttribute('aria-pressed', 'false');
    expect(scopeInput()).toBeInTheDocument();

    fireEvent.click(regularBranch());

    expect(screen.queryByLabelText(/Audit Focus/)).toBeNull();
  });

  it('closes from Cancel and from Escape while idle, and keeps the built-in close button', () => {
    const onOpenChange = renderDialog();

    fireEvent.click(cancel());
    fireEvent.keyDown(dialog(), { key: 'Escape' });

    expect(onOpenChange).toHaveBeenCalledTimes(2);
    expect(onOpenChange).toHaveBeenNthCalledWith(1, false);
    expect(onOpenChange).toHaveBeenNthCalledWith(2, false);
    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
  });
});

describe('ForkDialog what it sends', () => {
  beforeEach(() => hoisted.fork.mockResolvedValue(forked()));

  it('forks as a regular branch with no title or scope when none is given', async () => {
    renderDialog();

    fireEvent.click(create());

    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));
    expect(hoisted.fork).toHaveBeenCalledWith('chat-1', 4, undefined, { mode: 'full_clone' });
  });

  it('sends the title without the spaces around it, and none at all when it is only spaces', async () => {
    renderDialog();

    fireEvent.change(titleInput(), { target: { value: '  Plan B  ' } });
    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));
    expect(hoisted.fork).toHaveBeenLastCalledWith('chat-1', 4, 'Plan B', { mode: 'full_clone' });

    fireEvent.change(titleInput(), { target: { value: '   ' } });
    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(2));
    expect(hoisted.fork).toHaveBeenLastCalledWith('chat-1', 4, undefined, { mode: 'full_clone' });
  });

  it('sends the acceptance scope, trimmed, only for an acceptance task', async () => {
    renderDialog();
    fireEvent.click(acceptance());
    fireEvent.change(scopeInput(), { target: { value: '  edge cases  ' } });

    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));
    expect(hoisted.fork).toHaveBeenLastCalledWith('chat-1', 4, undefined, {
      mode: 'acceptance_verifier',
      acceptanceScope: 'edge cases',
    });

    fireEvent.change(scopeInput(), { target: { value: '   ' } });
    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(2));
    expect(hoisted.fork).toHaveBeenLastCalledWith('chat-1', 4, undefined, { mode: 'acceptance_verifier' });

    fireEvent.change(scopeInput(), { target: { value: 'left over' } });
    fireEvent.click(regularBranch());
    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(3));
    expect(hoisted.fork).toHaveBeenLastCalledWith('chat-1', 4, undefined, { mode: 'full_clone' });
  });

  it('forks on Enter in the title, except for an acceptance task', async () => {
    renderDialog();

    fireEvent.keyDown(titleInput(), { key: 'a' });
    expect(hoisted.fork).not.toHaveBeenCalled();
    fireEvent.keyDown(titleInput(), { key: 'Enter' });
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));

    fireEvent.click(acceptance());
    fireEvent.keyDown(titleInput(), { key: 'Enter' });
    await act(async () => undefined);
    expect(hoisted.fork).toHaveBeenCalledTimes(1);
  });
});

describe('ForkDialog while the fork is being made', () => {
  it('shows it is busy, cannot be dismissed, and goes to the new chat when done', async () => {
    const pending = deferred<ForkConversationResponse>();
    hoisted.fork.mockReturnValue(pending.promise);
    const onOpenChange = renderDialog();

    fireEvent.click(create());

    expect(create()).toHaveTextContent('Creating...');
    expect(create()).toBeDisabled();
    expect(cancel()).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    fireEvent.keyDown(dialog(), { key: 'Escape' });
    fireEvent.keyDown(titleInput(), { key: 'Enter' });
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(hoisted.fork).toHaveBeenCalledTimes(1);

    await act(async () => pending.resolve(forked('chat-9')));

    expect(hoisted.toast).toHaveBeenCalledWith({
      title: 'Conversation forked successfully',
      description: 'New branch created from message #5',
    });
    expect(hoisted.push).toHaveBeenCalledWith('/chat-9');
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  });
});

describe('ForkDialog when it cannot fork', () => {
  const failure = (description: string) => ({
    title: 'Fork failed',
    description,
    variant: 'destructive',
  });

  it('refuses while the agent is answering and sends nothing', async () => {
    useChatStore.setState({ loading: true });
    renderDialog();

    fireEvent.click(create());

    expect(hoisted.toast).toHaveBeenCalledWith(failure('Cannot fork while the agent is responding'));
    expect(hoisted.fork).not.toHaveBeenCalled();
    expect(create()).toBeEnabled();
  });

  it('reports the reason and stays open, ready to try again', async () => {
    hoisted.fork.mockRejectedValue(new Error('Parent conversation not found'));
    const onOpenChange = renderDialog();

    fireEvent.click(create());

    await vi.waitFor(() => expect(hoisted.toast).toHaveBeenCalledWith(failure('Parent conversation not found')));
    expect(hoisted.push).not.toHaveBeenCalled();
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(create()).toBeEnabled();
    expect(cancel()).toBeEnabled();
  });

  it('does not make up a reason for a failure that has none', async () => {
    hoisted.fork.mockRejectedValue('boom');
    renderDialog();

    fireEvent.click(create());

    await vi.waitFor(() => expect(hoisted.toast).toHaveBeenCalledWith(failure('Unknown error occurred')));
  });

  it('treats an answer without a new chat as a failure with a different reason than its title', async () => {
    hoisted.fork.mockResolvedValue({ success: false, data: null });
    renderDialog();

    fireEvent.click(create());

    await vi.waitFor(() => expect(hoisted.toast).toHaveBeenCalledWith(failure('Unknown error occurred')));
    expect(hoisted.push).not.toHaveBeenCalled();
  });
});

describe('ForkDialog separate copies', () => {
  const copiesSwitch = () => screen.getByRole('switch', { name: 'Work in separate copies' });
  const switchShown = () => screen.findByRole('switch', { name: 'Work in separate copies' });

  beforeEach(() => {
    hoisted.fork.mockResolvedValue(forked());
  });

  it('offers them for a regular branch once it is known that the chat works in its own folders', async () => {
    renderDialog();

    expect(screen.queryByRole('switch')).toBeNull();
    expect(await switchShown()).not.toBeChecked();
    expect(hoisted.list).toHaveBeenCalledExactlyOnceWith('chat-1');
  });

  it('does not offer them for an acceptance task, which has to see the files of the conversation', async () => {
    renderDialog();
    await switchShown();

    fireEvent.click(acceptance());
    expect(screen.queryByRole('switch')).toBeNull();

    fireEvent.click(regularBranch());
    expect(copiesSwitch()).toBeInTheDocument();
  });

  it('does not make the person wait for the answer, nor stop at a failed one', async () => {
    hoisted.list.mockRejectedValue(new Error('offline'));
    renderDialog();
    await act(async () => undefined);

    expect(screen.queryByRole('switch')).toBeNull();
    expect(create()).toBeEnabled();
    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledWith('chat-1', 4, undefined, { mode: 'full_clone' }));
  });

  it('says a chat that works in copies gives its branch copies of its own, with nothing to choose', async () => {
    hoisted.list.mockResolvedValue(parentCopies());
    renderDialog();

    expect(await screen.findByText(/gets copies of its own, cut from what each one has committed/)).toBeInTheDocument();
    expect(screen.queryByRole('switch')).toBeNull();

    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));
    expect(hoisted.fork).toHaveBeenCalledWith('chat-1', 4, undefined, { mode: 'full_clone' });
    expect(vi.mocked(hoisted.fork).mock.calls[0][3]).not.toHaveProperty('isolateWorkspace', true);
  });

  it('says nothing about copies of its own to an acceptance task, which reads the very folders of the chat', async () => {
    hoisted.list.mockResolvedValue(parentCopies());
    renderDialog();
    expect(await screen.findByText(/gets copies of its own/)).toBeInTheDocument();

    fireEvent.click(acceptance());
    expect(screen.queryByText(/gets copies of its own/)).toBeNull();

    fireEvent.click(regularBranch());
    expect(screen.getByText(/gets copies of its own/)).toBeInTheDocument();
  });

  it('asks for copies only when they are switched on', async () => {
    renderDialog();
    fireEvent.click(await switchShown());
    expect(copiesSwitch()).toBeChecked();

    fireEvent.click(create());

    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));
    expect(hoisted.fork).toHaveBeenCalledWith('chat-1', 4, undefined, { mode: 'full_clone', isolateWorkspace: true });
  });

  it('never asks an acceptance task for copies, even after they were switched on', async () => {
    renderDialog();
    fireEvent.click(await switchShown());
    fireEvent.click(acceptance());

    fireEvent.click(create());

    await vi.waitFor(() => expect(hoisted.fork).toHaveBeenCalledTimes(1));
    expect(hoisted.fork).toHaveBeenCalledWith('chat-1', 4, undefined, { mode: 'acceptance_verifier' });
    expect(vi.mocked(hoisted.fork).mock.calls[0][3]).not.toHaveProperty('isolateWorkspace', true);
  });

  it('keeps the switch from changing while the branch is being made', async () => {
    hoisted.fork.mockReturnValue(deferred<ForkConversationResponse>().promise);
    renderDialog();
    await switchShown();

    fireEvent.click(create());

    expect(copiesSwitch()).toBeDisabled();
  });
});

describe('ForkDialog what it tells once the branch exists', () => {
  const successDescription = () => (hoisted.toast.mock.calls[0][0] as { description: string }).description;

  const forkWith = async (response: ForkConversationResponse, switchOn = false) => {
    hoisted.fork.mockResolvedValue(response);
    renderDialog();
    if (switchOn) {
      fireEvent.click(await screen.findByRole('switch', { name: 'Work in separate copies' }));
    }
    fireEvent.click(create());
    await vi.waitFor(() => expect(hoisted.toast).toHaveBeenCalledTimes(1));
  };

  it('names the copies the branch works in', async () => {
    await forkWith(forked('chat-2', isolation()), true);

    expect(successDescription()).toBe('New branch created from message #5, working in a copy of its own.');
    expect(hoisted.push).toHaveBeenCalledWith('/chat-2');
  });

  it('counts several copies', async () => {
    await forkWith(forked('chat-2', isolation({ worktrees: [copy, { ...copy, id: 'wt-2' }] })), true);

    expect(successDescription()).toBe('New branch created from message #5, working in 2 copies of its own.');
  });

  it('warns that uncommitted files stay behind, since a copy starts from the last commit', async () => {
    await forkWith(forked('chat-2', isolation({ uncommitted_in_source: { '/work/api': 3, '/work/web': 1 } })), true);

    expect(successDescription()).toBe(
      'New branch created from message #5, working in a copy of its own. 4 uncommitted files are not in the copies, which start from the last commit.',
    );
  });

  it('says so when no folder could be copied, instead of promising copies', async () => {
    await forkWith(
      forked(
        'chat-2',
        isolation({
          worktrees: [],
          created: [],
          skipped: [{ root: '/work/notes', reason: 'not-a-repository', message: 'not a git repository' }],
        }),
      ),
      true,
    );

    expect(successDescription()).toBe(
      'New branch created from message #5. No folder of this chat is a git repository with a commit, so it works in the same folders.',
    );
  });

  it('keeps the plain sentence for a branch that has no copies', async () => {
    await forkWith(forked());

    expect(successDescription()).toBe('New branch created from message #5');
  });
});

describe('ForkDialog when the branch cannot get copies', () => {
  const refused = (reason: string) =>
    new ApiError('The copy it is forked from cannot be read', 409, [{ field: 'reason', issue: reason }]);

  it('says in the interface language that nothing was created, not the English of the server', async () => {
    hoisted.fork.mockRejectedValue(refused('fork-not-isolated'));
    hoisted.list.mockResolvedValue(parentCopies());
    renderDialog();

    fireEvent.click(create());

    await vi.waitFor(() =>
      expect(hoisted.toast).toHaveBeenCalledWith({
        title: 'Fork failed',
        description: 'The branch could not get copies of its own, so it was not created. Nothing was changed.',
        variant: 'destructive',
      }),
    );
    expect(hoisted.push).not.toHaveBeenCalled();
    expect(create()).toBeEnabled();
  });

  it('keeps the server text for any other refusal', async () => {
    hoisted.fork.mockRejectedValue(refused('chat-busy'));
    renderDialog();

    fireEvent.click(create());

    await vi.waitFor(() =>
      expect(hoisted.toast).toHaveBeenCalledWith({
        title: 'Fork failed',
        description: 'The copy it is forked from cannot be read',
        variant: 'destructive',
      }),
    );
  });
});
