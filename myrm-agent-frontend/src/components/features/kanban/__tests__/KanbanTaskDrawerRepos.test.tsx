import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import type { KanbanTask, TaskStatus } from '@/services/kanban';
import KanbanTaskDrawer from '../KanbanTaskDrawer';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));

vi.mock('@/hooks/agent/useAgentName', () => ({ useAgentName: () => null }));

const mockAgentStore = { agents: [] as never[], fetchAgents: vi.fn() };
vi.mock('@/store/useAgentStore', () => ({
  default: (selector: (s: typeof mockAgentStore) => unknown) => selector(mockAgentStore),
  __esModule: true,
}));

vi.mock('@/services/kanban', () => ({
  listRuns: vi.fn().mockResolvedValue({ items: [] }),
  listEvents: vi.fn().mockResolvedValue({ items: [] }),
  listDependencies: vi.fn().mockResolvedValue({ items: [] }),
  listDependents: vi.fn().mockResolvedValue({ items: [] }),
  addComment: vi.fn(),
  addDependency: vi.fn(),
  removeDependency: vi.fn(),
  getTask: vi.fn(),
  moveTask: vi.fn(),
  promoteTask: vi.fn(),
  reclaimTask: vi.fn(),
  updateTask: vi.fn().mockResolvedValue({}),
  getTaskDiagnostics: vi.fn().mockResolvedValue({ diagnostics: [] }),
  KANBAN_SOURCE_CHAT_METADATA_KEY: 'source_chat_id',
}));

vi.mock('@/lib/api', () => ({ getApiUrl: (path: string) => `http://localhost:8080/api/v1${path}` }));
vi.mock('../KanbanDiagnosticsSection', () => ({ default: () => null }));
vi.mock('../KanbanTaskExecutorRow', () => ({ KanbanTaskExecutorRow: () => null }));
vi.mock('../RaceSection', () => ({ default: () => null }));
vi.mock('../KanbanEventTimeline', () => ({ KanbanRunHistory: () => null, KanbanEventTimeline: () => null }));
vi.mock('../KanbanMarkdown', () => ({ default: ({ children }: { children: string }) => <span>{children}</span> }));

function makeTask(overrides: Partial<KanbanTask> = {}): KanbanTask {
  return {
    task_id: 'task-1',
    board_id: 'board-1',
    title: 'Rename the field',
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
    created_at: '2026-05-29T00:00:00Z',
    updated_at: '2026-05-29T00:00:00Z',
    ...overrides,
  };
}

async function renderDrawer(task: KanbanTask) {
  render(
    <KanbanTaskDrawer
      task={task}
      allTasks={[task]}
      open={true}
      onOpenChange={vi.fn()}
      onRefresh={vi.fn()}
      onRequestMove={vi.fn()}
      enabledModels={[]}
    />,
  );
  await waitFor(() => expect(screen.queryByText('attachments')).toBeTruthy(), { timeout: 3000 });
}

describe('KanbanTaskDrawer repositories', () => {
  it('lists the repositories of a task that spans several, between its details and its attachments', async () => {
    await renderDrawer(makeTask({ workspace_path: '/work/api', extra_repos: ['/work/web', '/work/docs'] }));

    const section = screen.getByTestId('kanban-task-repos');
    expect(section.textContent).toContain('/work/api');
    expect(section.textContent).toContain('/work/web');
    expect(section.textContent).toContain('/work/docs');
    const attachments = screen.getByText('attachments');
    expect(section.compareDocumentPosition(attachments) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('has no repositories block for a task that works in one repository', async () => {
    await renderDrawer(makeTask({ workspace_path: '/work/api' }));

    expect(screen.queryByTestId('kanban-task-repos')).toBeNull();
  });
});
