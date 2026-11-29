import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { toast } from 'sonner';
import { createTask } from '@/services/kanban';
import { useKanbanAddTask } from '../useKanbanAddTask';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/kanban', () => ({ createTask: vi.fn() }));
vi.mock('@/services/riskHeldToast', () => ({ isRiskHeldError: () => false }));

const createTaskMock = vi.mocked(createTask);

function setup() {
  const onCreated = vi.fn().mockResolvedValue(undefined);
  const hook = renderHook(() => useKanbanAddTask({ boardId: 'board-1', onCreated }));
  return { ...hook, onCreated };
}

/** Fills the form the way a user who had set up the built-in worker would, before switching executors. */
function fillBuiltInForm(result: ReturnType<typeof setup>['result']) {
  act(() => {
    result.current.setAddingColumn('ready');
    result.current.setNewTaskTitle('Fix the retry');
    result.current.setNewTaskAgentId('writer');
    result.current.setNewTaskModelOverride('openai/gpt-5');
    result.current.setNewTaskSkills('web-search, code-review');
    result.current.setNewTaskGoalMode(true);
    result.current.setNewTaskGoalMaxTurns(10);
  });
}

describe('useKanbanAddTask executor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    createTaskMock.mockResolvedValue({} as Awaited<ReturnType<typeof createTask>>);
  });

  it('creates a task for the built-in worker with its agent, model, skills and goal mode', async () => {
    const { result } = setup();
    fillBuiltInForm(result);

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(createTaskMock).toHaveBeenCalledWith(
      'board-1',
      expect.objectContaining({
        agent_id: 'writer',
        model_override: 'openai/gpt-5',
        extra_skill_ids: ['web-search', 'code-review'],
        goal_mode: true,
        goal_max_turns: 10,
        external_agent: undefined,
      }),
    );
  });

  it('creates a task on an external agent without anything that only shapes the built-in worker', async () => {
    const { result } = setup();
    fillBuiltInForm(result);
    act(() => result.current.setNewTaskExternalAgent('claude'));

    await act(async () => {
      await result.current.handleAddTask();
    });

    const [, body] = createTaskMock.mock.calls[0];
    expect(body).toEqual(expect.objectContaining({ title: 'Fix the retry', external_agent: 'claude' }));
    // The server refuses the pairing, so the form must not send what the user set before switching.
    expect(body.agent_id).toBeUndefined();
    expect(body.model_override).toBeUndefined();
    expect(body.extra_skill_ids).toBeUndefined();
    expect(body.goal_mode).toBeUndefined();
    expect(body.goal_max_turns).toBeUndefined();
  });

  it('empties the whole form after a task is created, the executor included', async () => {
    const { result, onCreated } = setup();
    fillBuiltInForm(result);
    act(() => result.current.setNewTaskExternalAgent('claude'));

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(onCreated).toHaveBeenCalledTimes(1);
    expect(toast.success).toHaveBeenCalledWith('taskAdded');
    expect(result.current.addingColumn).toBeNull();
    expect(result.current.newTaskTitle).toBe('');
    expect(result.current.newTaskExternalAgent).toBe('');
    expect(result.current.newTaskAgentId).toBe('');
    expect(result.current.newTaskGoalMode).toBe(false);
  });

  it('keeps what was typed, executor included, when the server refuses the task', async () => {
    createTaskMock.mockRejectedValue(new Error('403'));
    const { result, onCreated } = setup();
    fillBuiltInForm(result);
    act(() => result.current.setNewTaskExternalAgent('claude'));

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(toast.error).toHaveBeenCalledWith('addError');
    expect(onCreated).not.toHaveBeenCalled();
    expect(result.current.newTaskTitle).toBe('Fix the retry');
    expect(result.current.newTaskExternalAgent).toBe('claude');
  });

  it('clears the executor when the form is cancelled', () => {
    const { result } = setup();
    act(() => {
      result.current.setNewTaskExternalAgent('claude');
      result.current.resetAddForm();
    });

    expect(result.current.newTaskExternalAgent).toBe('');
  });
});
