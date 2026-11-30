/** @vitest-environment jsdom */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import {
  bulkAction,
  createTask,
  getBoardSummary,
  listTasks,
  moveTask,
  retryTask,
  type BulkActionResult,
  type KanbanBoard,
  type KanbanTask,
  type TaskStatus,
} from '@/services/kanban';
import KanbanBoardView from '../KanbanBoardView';

vi.mock('next-intl', async () => {
  const actual = await vi.importActual<typeof import('next-intl')>('next-intl');
  const { default: messages } = await import('../../../../../locales/en.json');
  // The board reads `kanban`, and its drag-and-drop hook reads `common.dnd`; each namespace keeps one stable
  // translator so memoized consumers do not rebuild on every render.
  const board = actual.createTranslator({ locale: 'en', messages, namespace: 'kanban' });
  const dnd = actual.createTranslator({ locale: 'en', messages, namespace: 'common.dnd' });
  return { useTranslations: (namespace?: string) => (namespace === 'common.dnd' ? dnd : board), useLocale: () => 'en' };
});

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn() }),
  usePathname: () => '/kanban',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('next/dynamic', () => ({ default: () => () => null }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } }));
vi.mock('@/hooks/agent/useAgentName', () => ({
  useAgentNameMap: () => new Map<string, string>(),
  useAgentName: () => null,
}));

const agentState = { agents: [] as never[], fetchAgents: vi.fn() };
vi.mock('@/store/useAgentStore', () => ({
  default: (selector: (s: typeof agentState) => unknown) => selector(agentState),
  __esModule: true,
}));
const providerState = { getEnabledModels: () => [] };
vi.mock('@/store/useProviderStore', () => ({
  default: (selector: (s: typeof providerState) => unknown) => selector(providerState),
  __esModule: true,
}));

const EMPTY_SUMMARY = vi.hoisted(() => ({
  board: {},
  task_counts: {},
  total_tasks: 0,
  dispatcher_active: false,
  by_agent: [],
  oldest_ready_age_seconds: null,
  stale_running_count: 0,
}));

vi.mock('@/services/kanban', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/kanban')>()),
  listTasks: vi.fn(),
  getBoardSummary: vi.fn().mockResolvedValue(EMPTY_SUMMARY),
  listBoardEdges: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  moveTask: vi.fn(),
  retryTask: vi.fn(),
  bulkAction: vi.fn(),
  createTask: vi.fn(),
}));

const BOARD: KanbanBoard = {
  board_id: 'board-1',
  name: 'Ops',
  description: '',
  settings: {},
  created_at: '2026-08-10T00:00:00Z',
  updated_at: '2026-08-10T00:00:00Z',
} as KanbanBoard;

function makeTask(taskId: string, title: string, status: TaskStatus): KanbanTask {
  return {
    task_id: taskId,
    board_id: 'board-1',
    title,
    description: '',
    status,
    priority: 'normal',
    retry_count: 0,
    max_retries: 3,
    consecutive_failures: 0,
    result: '',
    error: '',
    metadata: {},
    extra_skill_ids: [],
    attachment_ids: [],
    attachments: [],
    dep_count: 0,
    children_total: 0,
    children_done: 0,
    comment_count: 0,
    created_at: '2026-08-10T00:00:00Z',
    updated_at: '2026-08-10T00:00:00Z',
  };
}

const FAILED = makeTask('t-failed', 'Broken sync', 'failed');
const READY = makeTask('t-ready', 'Fresh draft', 'ready');

async function renderBoard() {
  vi.mocked(listTasks).mockResolvedValue({ items: [FAILED, READY], total: 2 });
  const user = userEvent.setup();
  render(<KanbanBoardView board={BOARD} onBack={vi.fn()} />);
  await screen.findByText('Broken sync');
  return user;
}

/** Opens the actions menu of the card with the given title: the nearest ancestor holding exactly one menu trigger. */
async function openCardMenu(user: ReturnType<typeof userEvent.setup>, title: string) {
  for (let el = screen.getByText(title).parentElement; el; el = el.parentElement) {
    const triggers = within(el).queryAllByRole('button', { name: 'Task actions' });
    if (triggers.length === 1) {
      await user.click(triggers[0]);
      return;
    }
    if (triggers.length > 1) {
      break;
    }
  }
  throw new Error(`No card menu found for ${title}`);
}

describe('KanbanBoardView retry, archive and move errors', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('retrying a failed card asks first, then calls the retry API and refreshes the board', async () => {
    vi.mocked(retryTask).mockResolvedValue({ ...FAILED, status: 'ready' });
    const user = await renderBoard();
    const callsBefore = vi.mocked(listTasks).mock.calls.length;

    await openCardMenu(user, 'Broken sync');
    await user.click(screen.getByRole('menuitem', { name: 'Retry' }));

    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Retry this task?');
    expect(retryTask).not.toHaveBeenCalled();

    await user.click(screen.getByTestId('confirm-dialog-confirm'));

    await waitFor(() => expect(retryTask).toHaveBeenCalledWith('t-failed'));
    expect(moveTask).not.toHaveBeenCalled();
    await waitFor(() => expect(vi.mocked(listTasks).mock.calls.length).toBeGreaterThan(callsBefore));
    expect(toast.success).toHaveBeenCalledWith('Task queued to run again');
  });

  it('a failed retry shows the localized error, not the server message', async () => {
    vi.mocked(retryTask).mockRejectedValue(new ApiError('internal: sqlite busy at 0x7f'));
    const user = await renderBoard();

    await openCardMenu(user, 'Broken sync');
    await user.click(screen.getByRole('menuitem', { name: 'Retry' }));
    await user.click(await screen.findByTestId('confirm-dialog-confirm'));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to retry task'));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it('archiving from the card menu asks first and only then moves the task', async () => {
    vi.mocked(moveTask).mockResolvedValue({ ...FAILED, status: 'archived' });
    const user = await renderBoard();

    await openCardMenu(user, 'Broken sync');
    await user.click(screen.getByRole('menuitem', { name: 'Archive' }));

    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Archive this task?');
    expect(dialog).toHaveTextContent('"Broken sync"');
    expect(moveTask).not.toHaveBeenCalled();

    await user.click(screen.getByTestId('confirm-dialog-confirm'));

    await waitFor(() => expect(moveTask).toHaveBeenCalledWith('t-failed', 'archived', { force: false }));
  });

  it('a rejected move shows the localized message, never the raw server text', async () => {
    vi.mocked(moveTask).mockRejectedValue(new ApiError('Cannot transition from ready to running: trace 9f3a'));
    const user = await renderBoard();

    await openCardMenu(user, 'Fresh draft');
    await user.click(screen.getByRole('menuitem', { name: 'Start' }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to move task'));
    expect(toast.error).toHaveBeenCalledTimes(1);
  });
});

describe('KanbanBoardView bulk selection', () => {
  // The API order interleaves columns, as it does in production.
  const ALPHA = makeTask('t-alpha', 'Alpha ready', 'ready');
  const BRAVO = makeTask('t-bravo', 'Bravo backlog', 'backlog');
  const DELTA = makeTask('t-delta', 'Delta ready', 'ready');

  const bulkResult = (failedIds: string[]): BulkActionResult => ({
    results: ['t-alpha', 't-bravo'].map((taskId) => ({ task_id: taskId, success: !failedIds.includes(taskId) })),
    total: 2,
    succeeded: 2 - failedIds.length,
    failed: failedIds.length,
  });

  const ctrlClick = (title: string) => fireEvent.click(screen.getByText(title), { metaKey: true });
  const bar = () => screen.queryByTestId('kanban-bulk-bar');

  async function renderSelectable() {
    vi.mocked(listTasks).mockResolvedValue({ items: [ALPHA, BRAVO, DELTA], total: 3 });
    const user = userEvent.setup();
    render(<KanbanBoardView board={BOARD} onBack={vi.fn()} />);
    await screen.findByText('Alpha ready');
    return user;
  }

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('Shift-click selects the cards between the clicks in that column, not the other columns in between', async () => {
    await renderSelectable();

    ctrlClick('Alpha ready');
    fireEvent.click(screen.getByText('Delta ready'), { shiftKey: true });

    expect(bar()).toHaveTextContent('2 selected');
  });

  it('after a partial failure only the failed task stays selected', async () => {
    vi.mocked(bulkAction).mockResolvedValue(bulkResult(['t-bravo']));
    const user = await renderSelectable();
    ctrlClick('Alpha ready');
    ctrlClick('Bravo backlog');
    expect(bar()).toHaveTextContent('2 selected');

    await user.click(screen.getByRole('button', { name: 'Archive' }));
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(bar()).toHaveTextContent('1 selected'));
    expect(bulkAction).toHaveBeenCalledWith('board-1', ['t-alpha', 't-bravo'], 'archive', {}, false);
  });

  it('after a fully successful action the selection is empty', async () => {
    vi.mocked(bulkAction).mockResolvedValue(bulkResult([]));
    const user = await renderSelectable();
    ctrlClick('Alpha ready');
    ctrlClick('Bravo backlog');

    await user.click(screen.getByRole('button', { name: 'Archive' }));
    await user.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(bar()).toBeNull());
  });

  it('Escape closes an open bar menu first and only a second Escape clears the selection', async () => {
    const user = await renderSelectable();
    ctrlClick('Alpha ready');
    ctrlClick('Bravo backlog');
    await user.click(screen.getByRole('button', { name: 'Move to' }));
    expect(await screen.findByRole('menuitem', { name: 'Ready' })).toBeTruthy();

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
    expect(bar()).toHaveTextContent('2 selected');

    await user.keyboard('{Escape}');
    await waitFor(() => expect(bar()).toBeNull());
  });

  it('a selected task that disappears after a refresh leaves the selection', async () => {
    await renderSelectable();
    ctrlClick('Alpha ready');
    ctrlClick('Bravo backlog');
    expect(bar()).toHaveTextContent('2 selected');

    vi.mocked(listTasks).mockResolvedValue({ items: [ALPHA, DELTA], total: 2 });
    window.dispatchEvent(new CustomEvent('kanban-task-updated', { detail: { board_id: 'board-1' } }));

    await waitFor(() => expect(bar()).toHaveTextContent('1 selected'));
  });

  it('a selected task that the responsibility filter hides leaves the selection', async () => {
    const charlie = makeTask('t-charlie', 'Charlie broken', 'failed');
    vi.mocked(listTasks).mockResolvedValue({ items: [ALPHA, charlie], total: 2 });
    const user = userEvent.setup();
    render(<KanbanBoardView board={BOARD} onBack={vi.fn()} />);
    await screen.findByText('Alpha ready');
    ctrlClick('Alpha ready');
    ctrlClick('Charlie broken');
    expect(bar()).toHaveTextContent('2 selected');

    await user.click(screen.getByRole('button', { name: 'Needs Action' }));

    await waitFor(() => expect(bar()).toHaveTextContent('1 selected'));
    expect(screen.queryByText('Alpha ready')).toBeNull();
  });
});

describe('KanbanBoardView add task across repositories', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(createTask).mockResolvedValue(READY);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(getBoardSummary).mockResolvedValue(EMPTY_SUMMARY as never);
  });

  /** Opens the add form of the Ready column on a board whose settings are the given ones. */
  async function openAddForm(settings: Partial<KanbanBoard['settings']> = {}) {
    vi.mocked(listTasks).mockResolvedValue({ items: [READY], total: 1 });
    const user = userEvent.setup();
    render(<KanbanBoardView board={{ ...BOARD, settings: { ...BOARD.settings, ...settings } }} onBack={vi.fn()} />);
    await screen.findByText('Fresh draft');
    await user.click(screen.getByTestId('kanban-add-task-ready'));
    return user;
  }

  it('creates a task that works in a folder of its own and in further repositories', async () => {
    const user = await openAddForm();

    await user.type(screen.getByPlaceholderText('Task title'), 'Rename the field');
    await user.type(screen.getByTestId('kanban-create-working-folder'), '/work/api');
    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    await user.type(screen.getByTestId('kanban-create-repos'), '/work/web{Enter}/work/docs');
    await user.type(screen.getByPlaceholderText('Task title'), '{Enter}');

    await waitFor(() =>
      expect(createTask).toHaveBeenCalledWith(
        'board-1',
        expect.objectContaining({
          title: 'Rename the field',
          workspace_path: '/work/api',
          extra_repos: ['/work/web', '/work/docs'],
        }),
      ),
    );
    expect(toast.success).toHaveBeenCalledWith('Task added');
    await waitFor(() => expect(screen.queryByTestId('kanban-create-working-folder')).toBeNull());
  });

  it('keeps further repositories closed to a task with no folder when the board has no default folder', async () => {
    const user = await openAddForm();

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    expect(screen.getByTestId('kanban-create-repos')).toBeDisabled();
    expect(screen.getByTestId('kanban-create-repos-needs-folder')).toHaveTextContent(
      'Set a working folder first, or give this board a default folder.',
    );

    await user.type(screen.getByTestId('kanban-create-working-folder'), '/work/api');
    expect(screen.getByTestId('kanban-create-repos')).toBeEnabled();
    expect(screen.queryByTestId('kanban-create-repos-needs-folder')).toBeNull();
  });

  it('takes further repositories for a task that works in the default folder of the board', async () => {
    const user = await openAddForm({ default_workdir: '/work/api' });

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    await user.type(screen.getByTestId('kanban-create-repos'), '/work/web');
    await user.type(screen.getByPlaceholderText('Task title'), 'Rename the field{Enter}');

    await waitFor(() => expect(createTask).toHaveBeenCalledTimes(1));
    const [, body] = vi.mocked(createTask).mock.calls[0];
    expect(body.workspace_path).toBeUndefined();
    expect(body.extra_repos).toEqual(['/work/web']);
  });

  it('goes by the default folder the board summary reports, which is newer than the board the page was opened with', async () => {
    vi.mocked(getBoardSummary).mockResolvedValue({
      ...EMPTY_SUMMARY,
      board: { settings: { default_workdir: '/work/fresh' } },
    } as never);
    const user = await openAddForm();

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));

    await waitFor(() => expect(screen.getByTestId('kanban-create-repos')).toBeEnabled());
  });

  it('says why the server refused the repositories and keeps what was typed', async () => {
    vi.mocked(createTask).mockRejectedValue(
      new ApiError('refused', 40001, [{ field: 'extra_repos', issue: 'overlapping_repos' }]),
    );
    const user = await openAddForm({ default_workdir: '/work/api' });

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    await user.type(screen.getByTestId('kanban-create-repos'), '/work/api/sub');
    await user.type(screen.getByPlaceholderText('Task title'), 'Rename the field{Enter}');

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Two of these folders are the same or one holds the other. Keep only one of them.',
      ),
    );
    expect(screen.getByTestId('kanban-create-repos')).toHaveValue('/work/api/sub');
    expect(screen.getByPlaceholderText('Task title')).toHaveValue('Rename the field');
  });

  it('shows on the card how many repositories a task spans, the working folder included', async () => {
    const spanning = {
      ...makeTask('t-span', 'Rename the field', 'ready'),
      workspace_path: '/work/api',
      extra_repos: ['/work/web', '/work/docs'],
    };
    vi.mocked(listTasks).mockResolvedValue({ items: [spanning], total: 1 });
    render(<KanbanBoardView board={BOARD} onBack={vi.fn()} />);

    const chip = await screen.findByTestId('kanban-card-repos');

    expect(chip).toHaveTextContent('3 repos');
    expect(chip).toHaveAttribute('title', '/work/api\n/work/web\n/work/docs');
  });

  it('attaches a file pasted into any field of the form', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ file_id: 'f9', filename: 'shot.png', content_type: 'image/png' }),
      })),
    );
    await openAddForm();

    fireEvent.paste(screen.getByPlaceholderText('Task title'), {
      clipboardData: { items: [{ kind: 'file', getAsFile: () => new File(['x'], 'shot.png', { type: 'image/png' }) }] },
    });

    expect(await screen.findByText('shot.png')).toBeInTheDocument();
  });

  it('attaches the files picked in the form to the task, and a removed one is left out', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ file_id: 'f1', filename: 'spec.pdf', content_type: 'application/pdf' }),
      })),
    );
    const user = await openAddForm();

    await user.type(screen.getByPlaceholderText('Task title'), 'Rename the field');
    await user.upload(
      screen.getByTestId('kanban-create-attachment-input'),
      new File(['x'], 'spec.pdf', { type: 'application/pdf' }),
    );
    expect(await screen.findByText('spec.pdf')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Remove attachment' }));
    expect(screen.queryByText('spec.pdf')).toBeNull();

    await user.upload(
      screen.getByTestId('kanban-create-attachment-input'),
      new File(['x'], 'spec.pdf', { type: 'application/pdf' }),
    );
    await screen.findByText('spec.pdf');
    await user.type(screen.getByPlaceholderText('Task title'), '{Enter}');

    await waitFor(() =>
      expect(createTask).toHaveBeenCalledWith('board-1', expect.objectContaining({ attachment_ids: ['f1'] })),
    );
  });
});
