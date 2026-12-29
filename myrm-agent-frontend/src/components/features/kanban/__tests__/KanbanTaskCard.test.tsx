import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { KanbanTask, TaskStatus } from '@/services/kanban';
import blockedReasons from '@shared/config/kanban_blocked_reasons.json';
import KanbanTaskCard from '../KanbanTaskCard';

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/hooks/agent/useAgentName', () => ({
  useAgentName: () => null,
}));

vi.mock('../KanbanSpecifyDialog', () => ({
  default: () => null,
}));

vi.mock('../KanbanDecomposeDialog', () => ({
  default: () => null,
}));

vi.mock('../KanbanMarkdown', () => ({
  default: ({ children }: { children: string }) => <span>{children}</span>,
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock('@/services/kanban', () => ({
  hasKanbanCompletionIntent: () => false,
  listRuns: vi.fn().mockResolvedValue({ items: [] }),
  listEvents: vi.fn().mockResolvedValue({ items: [] }),
  listDependencies: vi.fn().mockResolvedValue({ items: [] }),
  listDependents: vi.fn().mockResolvedValue({ items: [] }),
  getTask: vi.fn(),
  addComment: vi.fn(),
  addDependency: vi.fn(),
  removeDependency: vi.fn(),
}));

vi.mock('lucide-react', () => ({
  Clock: () => <span />,
  ExternalLink: () => <span />,
  FolderGit2: () => <span />,
  GitBranch: () => <span />,
  Paperclip: () => <span />,
  User: () => <span />,
  ShieldAlert: () => <span />,
  ShieldCheck: () => <span />,
  UserCheck: () => <span />,
  Bot: () => <span />,
  Ellipsis: () => <span />,
}));

function makeTask(overrides: Partial<KanbanTask> = {}): KanbanTask {
  return {
    task_id: 'task-queued-1',
    board_id: 'board-1',
    title: 'Queued Task',
    description: '',
    status: 'ready' as TaskStatus,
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
    ...overrides,
  };
}

const noop = () => {};

describe('KanbanTaskCard concurrency queued badge', () => {
  it('renders queued badge for a ready task when concurrency is full', () => {
    render(
      <KanbanTaskCard
        task={makeTask({ status: 'ready' })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
        queuedByConcurrency
      />,
    );
    expect(screen.getByTestId('kanban-task-queued-badge')).toBeTruthy();
  });

  it('does not render the badge when concurrency is not full', () => {
    render(
      <KanbanTaskCard
        task={makeTask({ status: 'ready' })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
      />,
    );
    expect(screen.queryByTestId('kanban-task-queued-badge')).toBeNull();
  });

  it('does not render the badge for a running task even when concurrency is full', () => {
    render(
      <KanbanTaskCard
        task={makeTask({ status: 'running' })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
        queuedByConcurrency
      />,
    );
    expect(screen.queryByTestId('kanban-task-queued-badge')).toBeNull();
  });
});

describe('KanbanTaskCard executor badge', () => {
  const renderCard = (overrides: Partial<KanbanTask>) =>
    render(<KanbanTaskCard task={makeTask(overrides)} allTasks={[]} onMove={noop} onDelete={noop} onRefresh={noop} />);

  it('names the external agent a task runs on', () => {
    renderCard({ external_agent: 'claude' });

    const badge = screen.getByTestId('kanban-card-external-agent');
    expect(badge.textContent).toBe('claude');
    expect(badge.getAttribute('title')).toBe('executorExternalBadgeTitle');
  });

  it('shows no executor badge on a task that runs on the built-in worker', () => {
    renderCard({ external_agent: null });

    expect(screen.queryByTestId('kanban-card-external-agent')).toBeNull();
  });

  it('warns on a task whose external agent was given Full Autonomy', () => {
    renderCard({ external_agent: 'claude', external_permission_mode: 'allow_all' });

    const badge = screen.getByTestId('kanban-card-external-autonomous');
    expect(badge.textContent).toBe('externalModeAllowAll');
    expect(badge.getAttribute('title')).toBe('executorExternalAutonomousTitle');
  });

  it.each([
    ['one that asks first', { external_agent: 'claude', external_permission_mode: 'safe' as const }],
    ['one made before the choice existed', { external_agent: 'claude' }],
    ['one on the built-in worker', { external_agent: null }],
  ])('shows no warning on %s', (_, overrides) => {
    renderCard(overrides);

    expect(screen.queryByTestId('kanban-card-external-autonomous')).toBeNull();
  });
});

describe('KanbanTaskCard repositories badge', () => {
  const renderCard = (overrides: Partial<KanbanTask>) =>
    render(<KanbanTaskCard task={makeTask(overrides)} allTasks={[]} onMove={noop} onDelete={noop} onRefresh={noop} />);

  it('counts the repositories a task spans, the working folder included, and lists them on hover', () => {
    renderCard({ workspace_path: '/work/api', extra_repos: ['/work/web', '/work/docs'] });

    const badge = screen.getByTestId('kanban-card-repos');
    expect(badge.textContent).toBe('repoCount');
    expect(badge.getAttribute('title')).toBe('/work/api\n/work/web\n/work/docs');
  });

  it('lists only the further repositories when the task works in the board folder', () => {
    renderCard({ workspace_path: null, extra_repos: ['/work/web'] });

    expect(screen.getByTestId('kanban-card-repos').getAttribute('title')).toBe('/work/web');
  });

  it.each([[undefined], [[]]])('shows no repositories badge on a task that works in one repository (%j)', (repos) => {
    renderCard({ workspace_path: '/work/api', extra_repos: repos });

    expect(screen.queryByTestId('kanban-card-repos')).toBeNull();
  });
});

describe('KanbanTaskCard blocked reason', () => {
  const renderBlocked = (reason: string) =>
    render(
      <KanbanTaskCard
        task={makeTask({ status: 'blocked', block_kind: 'human', blocked_reason: reason })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
      />,
    );

  it('shows a dependency merge failure in the interface language', () => {
    renderBlocked(blockedReasons.parentMergeFailed);
    expect(screen.getByText('blockedReason.parentMergeFailed')).toBeTruthy();
    expect(screen.queryByText(/Merging a dependency/)).toBeNull();
  });

  it('shows a usage-limit wait and a batch pause in the interface language, not the server marker', () => {
    renderBlocked(blockedReasons.usageLimit);
    expect(screen.getByText('blockedReason.usageLimit')).toBeTruthy();
    cleanup();

    renderBlocked(blockedReasons.batchPause);
    expect(screen.getByText('blockedReason.batchPause')).toBeTruthy();
    expect(screen.queryByText(blockedReasons.batchPause)).toBeNull();
  });

  it('shows any other reason as written', () => {
    renderBlocked('Waiting for the reviewer');
    expect(screen.getByText('Waiting for the reviewer')).toBeTruthy();
  });

  it('cuts the reason to one line on the card and keeps the whole sentence as its hover text', () => {
    renderBlocked(blockedReasons.approvalNeeded);

    const text = screen.getByText('blockedReason.approvalNeeded');
    expect(text.className).toContain('truncate');
    expect(text.parentElement?.getAttribute('title')).toBe('blockedReason.approvalNeeded');
  });

  it('says in the interface language that a scheduled task is about to resume once its time has passed', () => {
    render(
      <KanbanTaskCard
        task={makeTask({
          status: 'blocked',
          block_kind: 'scheduled',
          blocked_reason: blockedReasons.usageLimit,
          scheduled_until: new Date(Date.now() - 1000).toISOString(),
        })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
      />,
    );
    expect(screen.getByText('autoUnblocking')).toBeTruthy();
    expect(screen.queryByText(/auto-unblocking/)).toBeNull();
  });

  it('shows no block details on a task that left the blocked column, even if it still carries them', () => {
    render(
      <KanbanTaskCard
        task={makeTask({
          status: 'ready',
          block_kind: 'scheduled',
          blocked_reason: 'Waiting for the reviewer',
          scheduled_until: new Date(Date.now() - 1000).toISOString(),
        })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
      />,
    );
    expect(screen.queryByText('Waiting for the reviewer')).toBeNull();
    expect(screen.queryByText('autoUnblocking')).toBeNull();
  });
});

describe('KanbanTaskCard attachment badge inside a draggable card', () => {
  it('opens the drawer on click without letting the card see the press or double-click', () => {
    const card = { onMouseDown: vi.fn(), onTouchStart: vi.fn(), onDoubleClick: vi.fn() };
    const onOpenTaskDrawer = vi.fn();
    const task = makeTask({
      attachments: [{ file_id: 'f1', filename: 'spec.pdf', content_type: 'application/pdf', url: '/files/f1' }],
    });
    render(
      // The wrapper stands in for the dnd-kit draggable card, which activates on mouse down, touch start and listens for double-click.
      <div
        role="presentation"
        onMouseDown={card.onMouseDown}
        onTouchStart={card.onTouchStart}
        onDoubleClick={card.onDoubleClick}
      >
        <KanbanTaskCard
          task={task}
          allTasks={[]}
          onMove={noop}
          onDelete={noop}
          onRefresh={noop}
          onOpenTaskDrawer={onOpenTaskDrawer}
        />
      </div>,
    );

    const badge = screen.getByTestId(`kanban-task-attachment-badge-${task.task_id}`);
    fireEvent.mouseDown(badge);
    fireEvent.touchStart(badge);
    fireEvent.click(badge);
    fireEvent.doubleClick(badge);

    expect(onOpenTaskDrawer).toHaveBeenCalledTimes(1);
    expect(onOpenTaskDrawer).toHaveBeenCalledWith(task.task_id);
    expect(card.onMouseDown).not.toHaveBeenCalled();
    expect(card.onTouchStart).not.toHaveBeenCalled();
    expect(card.onDoubleClick).not.toHaveBeenCalled();
  });
});

describe('KanbanTaskCard details toggle', () => {
  it('names the toggle once and reports its state through aria-expanded', async () => {
    render(<KanbanTaskCard task={makeTask()} allTasks={[]} onMove={noop} onDelete={noop} onRefresh={noop} />);

    const toggle = screen.getByRole('button', { name: 'taskDetails', expanded: false });
    fireEvent.click(toggle);

    await waitFor(() => expect(screen.getByRole('button', { name: 'taskDetails', expanded: true })).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'taskDetails', expanded: true }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'taskDetails', expanded: false })).toBeTruthy());
  });
});

describe('KanbanTaskCard times the server sends as UTC without an offset', () => {
  beforeEach(() => {
    // 09:30 UTC is 17:30 here, so reading the same digits as local time puts a time eight hours off.
    vi.stubEnv('TZ', 'Asia/Shanghai');
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-11-30T09:30:00Z'));
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllEnvs();
  });

  it('ages a task from the instant it was created', () => {
    render(
      <KanbanTaskCard
        task={makeTask({ created_at: '2026-11-30T09:29:30' })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
      />,
    );
    expect(screen.getByText('justNow')).toBeTruthy();
  });

  it('counts down to the instant a scheduled task resumes', () => {
    render(
      <KanbanTaskCard
        task={makeTask({ status: 'blocked', block_kind: 'scheduled', scheduled_until: '2026-11-30T11:00:00' })}
        allTasks={[]}
        onMove={noop}
        onDelete={noop}
        onRefresh={noop}
      />,
    );
    expect(screen.getByText('1h 30m')).toBeTruthy();
  });
});
