import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { toast } from 'sonner';
import type { KanbanTask } from '@/services/kanban';
import { updateTask } from '@/services/kanban';
import { useKanbanTaskDrawerExecutor } from '../useKanbanTaskDrawerExecutor';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/kanban', () => ({ updateTask: vi.fn() }));

const updateTaskMock = vi.mocked(updateTask);
const t = (key: string) => key;
const task = { task_id: 'task-1' } as KanbanTask;

function setup(current: KanbanTask | null = task) {
  const onRefresh = vi.fn();
  const hook = renderHook(() => useKanbanTaskDrawerExecutor({ task: current, onRefresh, t }));
  return { ...hook, onRefresh };
}

describe('useKanbanTaskDrawerExecutor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    updateTaskMock.mockResolvedValue({} as KanbanTask);
  });

  it('hands a task to an external agent and takes the built-in worker agent and model off it, since the agent brings its own', async () => {
    const { result, onRefresh } = setup();

    await act(() => result.current.handleExecutorChange('claude'));

    expect(updateTaskMock).toHaveBeenCalledWith('task-1', {
      external_agent: 'claude',
      agent_id: null,
      model_override: null,
    });
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('hands the task back to the built-in worker without touching anything else', async () => {
    const { result, onRefresh } = setup();

    await act(() => result.current.handleExecutorChange(null));

    expect(updateTaskMock).toHaveBeenCalledWith('task-1', { external_agent: null });
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('assigns a built-in agent', async () => {
    const { result } = setup();

    await act(() => result.current.handleAgentChange('writer'));
    await act(() => result.current.handleAgentChange(null));

    expect(updateTaskMock).toHaveBeenNthCalledWith(1, 'task-1', { agent_id: 'writer' });
    expect(updateTaskMock).toHaveBeenNthCalledWith(2, 'task-1', { agent_id: null });
  });

  it('tells the user when the change is refused, and does not refresh', async () => {
    updateTaskMock.mockRejectedValue(new Error('403'));
    const { result, onRefresh } = setup();

    await act(() => result.current.handleExecutorChange('claude'));

    expect(toast.error).toHaveBeenCalledWith('updateError');
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it('does nothing while no task is open', async () => {
    const { result, onRefresh } = setup(null);

    await act(() => result.current.handleExecutorChange('claude'));
    await act(() => result.current.handleAgentChange('writer'));

    expect(updateTaskMock).not.toHaveBeenCalled();
    expect(onRefresh).not.toHaveBeenCalled();
  });
});
