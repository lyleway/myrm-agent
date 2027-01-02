import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { toast } from 'sonner';
import { completionCriteriaToText, updateTask, type CompletionCriteria, type KanbanTask } from '@/services/kanban';
import { useKanbanTaskDrawer } from '../useKanbanTaskDrawer';

const agentState = vi.hoisted(() => ({ agents: [] as never[], fetchAgents: vi.fn() }));

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/riskHeldToast', () => ({ isRiskHeldError: () => false }));
vi.mock('@/store/useAgentStore', () => ({
  default: (select: (state: typeof agentState) => unknown) => select(agentState),
}));
vi.mock('@/services/kanban', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/kanban')>();
  return {
    ...actual,
    updateTask: vi.fn(),
    listRuns: vi.fn(),
    listEvents: vi.fn(),
    listDependencies: vi.fn(),
    listDependents: vi.fn(),
    getTaskDiagnostics: vi.fn(),
  };
});

const updateTaskMock = vi.mocked(updateTask);
const t = (key: string) => key;

function setup(criteria: CompletionCriteria) {
  const task = { task_id: 'task-1', title: 'Ship it', completion_criteria: criteria } as KanbanTask;
  const onRefresh = vi.fn();
  const hook = renderHook(() =>
    useKanbanTaskDrawer({
      task,
      allTasks: [],
      open: false,
      onOpenChange: vi.fn(),
      onRefresh,
      onRequestMove: vi.fn(),
      t,
    }),
  );
  return { ...hook, onRefresh };
}

describe('useKanbanTaskDrawer completion criteria editing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    updateTaskMock.mockResolvedValue({} as KanbanTask);
  });

  it('does not flatten untouched structured criteria into a plain string', async () => {
    const structured: CompletionCriteria = [
      { type: 'shell', command: 'test -f out.txt', timeout_seconds: 10 },
      { type: 'semantic', criteria: 'summary is complete' },
    ];
    const { result, onRefresh } = setup(structured);
    act(() => {
      result.current.setEditingCriteria(true);
      result.current.setCriteriaText(completionCriteriaToText(structured));
    });

    await act(() => result.current.handleSaveCriteria());

    expect(updateTaskMock).not.toHaveBeenCalled();
    expect(result.current.editingCriteria).toBe(false);
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it('sends an explicit null when the user clears existing criteria', async () => {
    const { result } = setup('old criterion');
    act(() => {
      result.current.setEditingCriteria(true);
      result.current.setCriteriaText('   ');
    });

    await act(() => result.current.handleSaveCriteria());

    expect(updateTaskMock).toHaveBeenCalledWith('task-1', { completion_criteria: null });
    expect(toast.success).toHaveBeenCalledWith('criteriaUpdated');
  });

  it('sends the edited plain text when the user changes criteria', async () => {
    const { result } = setup('old criterion');
    act(() => {
      result.current.setEditingCriteria(true);
      result.current.setCriteriaText('new criterion');
    });

    await act(() => result.current.handleSaveCriteria());

    expect(updateTaskMock).toHaveBeenCalledWith('task-1', { completion_criteria: 'new criterion' });
  });
});
