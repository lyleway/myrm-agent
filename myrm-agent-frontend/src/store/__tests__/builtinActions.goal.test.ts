import { expectDefined } from '@/test-utils/expectDefined';
import { describe, it, expect, vi, beforeEach, type Mock } from 'vitest';

const showI18nToastMock = vi.fn();

vi.mock('@/store/useChatStore', () => ({
  default: { getState: () => ({ chatId: 'test-chat-123' }) },
}));

vi.mock('@/services/i18nToastService', () => ({
  showI18nToast: (...args: unknown[]) => showI18nToastMock(...args),
}));

vi.mock('@/lib/api', () => ({
  apiRequest: vi.fn(),
  fetchWithTimeout: vi.fn(),
}));

import type { GoalStatus } from '@/components/features/chat-window/goals/goalStatusTypes';
import { fetchWithTimeout } from '@/lib/api';
import { buildBuiltinActions } from '@/store/builtinActions';
import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import { normalizeGoalState } from '@/store/chat/messageStream/streamHelpers';

const STATUS_URL = '/goals/test-chat-123/status';

const json = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
const refusal = (status: number, code: string) => json(status, { detail: { code, message: 'refused' } });
const receipt = (newStatus: GoalStatus) => json(200, { status: 'success', goal_id: 'goal-1', new_status: newStatus });
const goalPayload = (status: GoalStatus) => ({
  goal_id: 'goal-1',
  objective: 'Ship it',
  status,
  tokens_used: 0,
  time_used_seconds: 0,
});

describe('/goal control commands', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useGoalStore.getState().bindChat(null);
  });

  const goalAction = () => {
    const action = buildBuiltinActions().find((a) => a.name === 'goal');
    expectDefined(action, "Action 'goal'");
    return action;
  };

  /** The chat's goal is `goal` when the command reads it; the control itself is answered with `reply`. */
  const serverHas = (goal: { goal_id: string; status: GoalStatus } | null, reply: () => Response | Promise<Response>) =>
    (fetchWithTimeout as Mock).mockImplementation(async (_url: string, init?: RequestInit) =>
      init?.method === 'POST' ? reply() : json(200, { goal }),
    );
  const posts = () =>
    (fetchWithTimeout as Mock).mock.calls
      .filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')
      .map(([url, init]) => [url, JSON.parse(String((init as RequestInit).body))]);

  it.each([
    ['pause', 'goalPaused', 'pause'],
    ['resume', 'goalResumed', 'resume'],
    ['clear', 'goalCleared', 'cancel'],
  ])(
    '/goal %s reports success only after the server took the action, for the goal the chat has',
    async (subcommand, toastKey, apiAction) => {
      serverHas({ goal_id: 'goal-1', status: 'active' }, () => receipt('paused'));

      const result = await goalAction().execute(`/goal ${subcommand}`);

      expect(result).toEqual({ success: true, newInputValue: '' });
      expect(posts()).toEqual([[STATUS_URL, { action: apiAction, goal_id: 'goal-1' }]]);
      expect(showI18nToastMock).toHaveBeenCalledWith(`commands.builtin.${toastKey}`, undefined, { type: 'success' });
    },
  );

  it('/goal pause puts the status the server reports onto the goal card', async () => {
    useGoalStore.getState().bindChat('test-chat-123');
    useGoalStore.getState().setActiveGoal('test-chat-123', normalizeGoalState(goalPayload('active')));
    serverHas({ goal_id: 'goal-1', status: 'active' }, () => receipt('paused'));

    await goalAction().execute('/goal pause');

    expect(useGoalStore.getState().activeGoal).toMatchObject({ goalId: 'goal-1', status: 'paused' });
  });

  it.each(['pause', 'resume', 'clear'])(
    '/goal %s says there is no goal, and sends nothing, when the chat has none',
    async (subcommand) => {
      serverHas(null, () => receipt('paused'));

      const result = await goalAction().execute(`/goal ${subcommand}`);

      expect(result.success).toBe(false);
      expect(posts()).toEqual([]);
      expect(showI18nToastMock).toHaveBeenCalledWith('commands.builtin.goalNoActive', undefined, { type: 'info' });
    },
  );

  it.each([
    ['is still finishing its last step', () => refusal(409, 'goal_busy'), 'goalActionBusy'],
    ['has moved on', () => refusal(409, 'goal_state_conflict'), 'goalActionStale'],
    ['is gone', () => refusal(404, 'goal_not_found'), 'goalActionStale'],
    ['cannot be confirmed', () => json(200, { status: 'success' }), 'goalActionUnconfirmed'],
    ['is refused for another reason', () => json(409, { detail: 'refused' }), 'goalActionFailed'],
    ['meets a server error', () => json(500, { detail: 'boom' }), 'goalActionFailed'],
  ])('/goal resume names why it did not take effect when the goal %s', async (_reason, reply, toastKey) => {
    serverHas({ goal_id: 'goal-1', status: 'paused' }, reply);

    const result = await goalAction().execute('/goal resume');

    expect(result.success).toBe(false);
    expect(showI18nToastMock).toHaveBeenCalledWith(`commands.builtin.${toastKey}`, undefined, { type: 'error' });
    expect(showI18nToastMock).toHaveBeenCalledTimes(1);
  });

  it('/goal pause says the result is not confirmed when no answer comes back', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    serverHas({ goal_id: 'goal-1', status: 'active' }, () => {
      throw new Error('timed out');
    });

    const result = await goalAction().execute('/goal pause');

    expect(result.success).toBe(false);
    expect(showI18nToastMock).toHaveBeenCalledWith('commands.builtin.goalActionUnconfirmed', undefined, {
      type: 'error',
    });
  });

  it('/goal reads the goal again when the control was refused because the goal moved on', async () => {
    useGoalStore.getState().bindChat('test-chat-123');
    useGoalStore.getState().setActiveGoal('test-chat-123', normalizeGoalState(goalPayload('paused')));
    let goal: { goal_id: string; status: GoalStatus } = { goal_id: 'goal-1', status: 'paused' };
    (fetchWithTimeout as Mock).mockImplementation(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        goal = { goal_id: 'goal-1', status: 'complete' };
        return refusal(409, 'goal_state_conflict');
      }
      return json(200, { goal: goalPayload(goal.status) });
    });

    await goalAction().execute('/goal resume');

    await vi.waitFor(() => expect(useGoalStore.getState().activeGoal?.status).toBe('complete'));
  });

  it('/goal pause fails, sending nothing, when the goal cannot be read', async () => {
    (fetchWithTimeout as Mock).mockResolvedValue(json(500, { detail: 'boom' }));

    const result = await goalAction().execute('/goal pause');

    expect(result.success).toBe(false);
    expect(posts()).toEqual([]);
    expect(showI18nToastMock).toHaveBeenCalledWith('commands.builtin.goalActionFailed', undefined, { type: 'error' });
  });

  it('/goal status shows the status of the goal the chat has', async () => {
    serverHas({ goal_id: 'goal-1', status: 'paused' }, () => receipt('paused'));

    const result = await goalAction().execute('/goal status');

    expect(result).toEqual({ success: true, newInputValue: '' });
    expect(showI18nToastMock).toHaveBeenCalledWith(
      'commands.builtin.goalStatus',
      { status: 'paused' },
      { type: 'info' },
    );
  });

  it('/goal status fails instead of claiming there is no goal when the server errors', async () => {
    (fetchWithTimeout as Mock).mockResolvedValue(json(500, { detail: 'boom' }));

    const result = await goalAction().execute('/goal status');

    expect(result.success).toBe(false);
    expect(showI18nToastMock).toHaveBeenCalledWith('commands.builtin.goalActionFailed', undefined, { type: 'error' });
    expect(showI18nToastMock).not.toHaveBeenCalledWith('commands.builtin.goalNoActive', undefined, { type: 'info' });
  });
});
