import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { toast } from 'sonner';
import { ApiError } from '@/lib/api';
import { createTask } from '@/services/kanban';
import { useKanbanAddTask } from '../useKanbanAddTask';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/kanban', () => ({ createTask: vi.fn() }));
vi.mock('@/services/riskHeldToast', () => ({ isRiskHeldError: () => false }));
const asksBeforeActing = vi.hoisted(() => ({ value: true as boolean | null }));
vi.mock('../useExternalAgentAutonomy', () => ({ useExternalAgentAskProof: () => asksBeforeActing.value }));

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

describe('useKanbanAddTask permission mode', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    asksBeforeActing.value = true;
    createTaskMock.mockResolvedValue({} as Awaited<ReturnType<typeof createTask>>);
  });

  function startExternalTask(result: ReturnType<typeof setup>['result']) {
    act(() => {
      result.current.setAddingColumn('ready');
      result.current.setNewTaskTitle('Fix the retry');
      result.current.setNewTaskExternalAgent('claude');
    });
  }

  async function submit(result: ReturnType<typeof setup>['result']) {
    await act(async () => {
      await result.current.handleAddTask();
    });
    return createTaskMock.mock.calls[0][1];
  }

  it('sends no mode for an external agent task, so the server keeps asking first', async () => {
    const { result } = setup();
    startExternalTask(result);

    expect(result.current.newTaskExternalMode).toBe('safe');
    expect((await submit(result)).external_permission_mode).toBeUndefined();
  });

  it('sends Full Autonomy once it was chosen for the external agent', async () => {
    const { result } = setup();
    startExternalTask(result);
    act(() => result.current.setNewTaskExternalMode('allow_all'));

    expect(await submit(result)).toEqual(
      expect.objectContaining({ external_agent: 'claude', external_permission_mode: 'allow_all' }),
    );
  });

  it('starts over at asking first when another agent is chosen, because the person agreed for one agent only', () => {
    const { result } = setup();
    startExternalTask(result);
    act(() => result.current.setNewTaskExternalMode('allow_all'));

    act(() => result.current.setNewTaskExternalAgent('gemini'));

    expect(result.current.newTaskExternalAgent).toBe('gemini');
    expect(result.current.newTaskExternalMode).toBe('safe');
  });

  it('never sends Full Autonomy for a task that goes to the built-in worker', async () => {
    const { result } = setup();
    act(() => {
      result.current.setAddingColumn('ready');
      result.current.setNewTaskTitle('Fix the retry');
      result.current.setNewTaskExternalMode('allow_all');
    });

    expect((await submit(result)).external_permission_mode).toBeUndefined();
  });

  it('keeps the choice when the server refuses the task, and asks first again once a task has been created', async () => {
    createTaskMock.mockRejectedValueOnce(new Error('403'));
    const { result } = setup();
    startExternalTask(result);
    act(() => result.current.setNewTaskExternalMode('allow_all'));

    await act(async () => {
      await result.current.handleAddTask();
    });
    expect(result.current.newTaskExternalMode).toBe('allow_all');

    await act(async () => {
      await result.current.handleAddTask();
    });
    expect(result.current.newTaskExternalMode).toBe('safe');
  });

  it('asks first again when the form is cancelled', () => {
    const { result } = setup();
    startExternalTask(result);
    act(() => result.current.setNewTaskExternalMode('allow_all'));

    act(() => result.current.resetAddForm());

    expect(result.current.newTaskExternalMode).toBe('safe');
  });

  it('refuses to submit a task on an engine that does not ask while it is still set to ask first', async () => {
    asksBeforeActing.value = false;
    const { result, onCreated } = setup();
    startExternalTask(result);

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(createTaskMock).not.toHaveBeenCalled();
    expect(toast.error).toHaveBeenCalledWith('externalModeNoAsk');
    expect(onCreated).not.toHaveBeenCalled();
  });

  it('submits Full Autonomy for an engine that does not ask once it is chosen', async () => {
    asksBeforeActing.value = false;
    const { result } = setup();
    startExternalTask(result);
    act(() => result.current.setNewTaskExternalMode('allow_all'));

    expect(await submit(result)).toEqual(
      expect.objectContaining({ external_agent: 'claude', external_permission_mode: 'allow_all' }),
    );
  });
});

describe('useKanbanAddTask repositories', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    createTaskMock.mockResolvedValue({} as Awaited<ReturnType<typeof createTask>>);
  });

  function startTask(result: ReturnType<typeof setup>['result']) {
    act(() => {
      result.current.setAddingColumn('ready');
      result.current.setNewTaskTitle('Rename the field');
    });
  }

  it('sends the working folder and the further repositories as a clean list', async () => {
    const { result } = setup();
    startTask(result);
    act(() => {
      result.current.setNewTaskWorkspacePath('  /work/api  ');
      result.current.setNewTaskBranch('feat/rename');
      result.current.setNewTaskRepos(' /work/web \n\n/work/docs\r\n   \n');
    });

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(createTaskMock).toHaveBeenCalledWith(
      'board-1',
      expect.objectContaining({
        workspace_path: '/work/api',
        branch: 'feat/rename',
        extra_repos: ['/work/web', '/work/docs'],
      }),
    );
  });

  it('sends neither when nothing was typed, so a task keeps working in the board folder', async () => {
    const { result } = setup();
    startTask(result);
    act(() => {
      result.current.setNewTaskWorkspacePath('   ');
      result.current.setNewTaskRepos(' \n \n');
    });

    await act(async () => {
      await result.current.handleAddTask();
    });

    const [, body] = createTaskMock.mock.calls[0];
    expect(body.workspace_path).toBeUndefined();
    expect(body.extra_repos).toBeUndefined();
  });

  it('empties the folders with the rest of the form when a task is created or the form is cancelled', async () => {
    const { result } = setup();
    startTask(result);
    act(() => {
      result.current.setNewTaskWorkspacePath('/work/api');
      result.current.setNewTaskRepos('/work/web');
    });

    await act(async () => {
      await result.current.handleAddTask();
    });
    expect(result.current.newTaskWorkspacePath).toBe('');
    expect(result.current.newTaskRepos).toBe('');

    act(() => {
      result.current.setNewTaskWorkspacePath('/work/api');
      result.current.setNewTaskRepos('/work/web');
      result.current.resetAddForm();
    });
    expect(result.current.newTaskWorkspacePath).toBe('');
    expect(result.current.newTaskRepos).toBe('');
  });

  it.each([
    ['extra_repos', 'overlapping_repos', 'repoIssue.overlapping'],
    ['extra_repos', 'too_many', 'repoIssue.tooMany'],
    ['extra_repos', 'needs_working_folder', 'repoIssue.needsFolder'],
    ['extra_repos', 'not_a_directory', 'repoIssue.notADirectory'],
    ['workspace_path', 'not_absolute', 'repoIssue.notAbsolute'],
    ['extra_repos', 'too_broad', 'tooBroad'],
    ['workspace_path', 'dangerous', 'dangerous'],
  ])('says why a %s refusal (%s) was refused and keeps what was typed', async (field, issue, message) => {
    createTaskMock.mockRejectedValue(new ApiError('refused', 40001, [{ field, issue }]));
    const { result, onCreated } = setup();
    startTask(result);
    act(() => {
      result.current.setNewTaskWorkspacePath('/work/api');
      result.current.setNewTaskRepos('/work/web');
    });

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(toast.error).toHaveBeenCalledWith(message);
    expect(onCreated).not.toHaveBeenCalled();
    expect(result.current.newTaskWorkspacePath).toBe('/work/api');
    expect(result.current.newTaskRepos).toBe('/work/web');
  });

  it('keeps the generic message for a refusal that is not about a folder', async () => {
    createTaskMock.mockRejectedValue(new ApiError('refused', 40001, [{ field: 'title', issue: 'too_many' }]));
    const { result } = setup();
    startTask(result);

    await act(async () => {
      await result.current.handleAddTask();
    });

    expect(toast.error).toHaveBeenCalledWith('addError');
  });
});
