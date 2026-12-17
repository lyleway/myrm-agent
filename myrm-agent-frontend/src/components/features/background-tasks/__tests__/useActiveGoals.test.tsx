// @vitest-environment jsdom
/**
 * The panel's goal controls are made for the goal the panel lists, one at a time per chat, and the list is read again
 * whenever what it shows may no longer be what the server has.
 *
 * Real scenario: the panel lists goal A of chat 1 while the user replaced it with goal B in the chat itself. Pausing A
 * from the panel is refused as stale and the panel lists B; nothing happens to B.
 */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchMock, postMock, toastMock, stableT } = vi.hoisted(() => ({
  stableT: (key: string) => key,
  fetchMock: vi.fn(),
  postMock: vi.fn(),
  toastMock: { success: vi.fn(), error: vi.fn() },
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/lib/utils/toast', () => ({ toast: toastMock }));
vi.mock('@/lib/api', () => ({ fetchWithTimeout: fetchMock }));
vi.mock('@/store/chat/goals/goalActionClient', () => ({ postGoalAction: postMock }));

import type { ActiveGoal } from '../backgroundTasksPanel.constants';
import { useActiveGoals } from '../useActiveGoals';

const goal = (sessionId: string, goalId: string): ActiveGoal => ({
  goal_id: goalId,
  session_id: sessionId,
  objective: `Objective of ${goalId}`,
  status: 'active',
  tokens_used: 0,
  created_at: '2026-01-01T00:00:00Z',
});

const listed = [goal('chat-1', 'goal-1')];

describe('useActiveGoals goal controls', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    fetchMock.mockResolvedValue({ ok: true, json: async () => ({ goals: listed }) });
  });

  it('sends the control for the listed goal and confirms it once the server took it', async () => {
    postMock.mockResolvedValue({ outcome: 'done', goalId: 'goal-1', status: 'paused' });
    const { result } = renderHook(() => useActiveGoals());

    await act(async () => {
      await result.current.handleGoalAction(goal('chat-1', 'goal-1'), 'pause');
    });

    expect(postMock).toHaveBeenCalledWith('chat-1', 'goal-1', 'pause');
    expect(toastMock.success).toHaveBeenCalledWith('goalActionSuccess');
    expect(result.current.activeGoals).toEqual(listed);
  });

  it('ignores a control for a chat whose previous control is still out, and takes the next once it was answered', async () => {
    let answer: (value: { outcome: 'done'; goalId: string; status: string }) => void = () => undefined;
    postMock
      .mockReturnValueOnce(new Promise((resolve) => (answer = resolve)))
      .mockResolvedValue({ outcome: 'done', goalId: 'goal-1', status: 'active' });
    const { result } = renderHook(() => useActiveGoals());

    let first: Promise<void> = Promise.resolve();
    await act(async () => {
      first = result.current.handleGoalAction(goal('chat-1', 'goal-1'), 'pause');
      await result.current.handleGoalAction(goal('chat-1', 'goal-1'), 'cancel');
    });

    expect(postMock).toHaveBeenCalledTimes(1);
    expect([...result.current.pendingSessionIds]).toEqual(['chat-1']);

    await act(async () => {
      answer({ outcome: 'done', goalId: 'goal-1', status: 'paused' });
      await first;
    });

    expect(result.current.pendingSessionIds.size).toBe(0);
    await act(async () => {
      await result.current.handleGoalAction(goal('chat-1', 'goal-1'), 'resume');
    });
    expect(postMock.mock.calls.map(([, , action]) => action)).toEqual(['pause', 'resume']);
  });

  it('holds only the chat whose control is out', async () => {
    postMock
      .mockReturnValueOnce(new Promise(() => undefined))
      .mockResolvedValue({ outcome: 'done', goalId: 'goal-2', status: 'paused' });
    const { result } = renderHook(() => useActiveGoals());

    await act(async () => {
      void result.current.handleGoalAction(goal('chat-1', 'goal-1'), 'pause');
      await result.current.handleGoalAction(goal('chat-2', 'goal-2'), 'pause');
    });

    expect(postMock.mock.calls.map(([chatId, goalId]) => [chatId, goalId])).toEqual([
      ['chat-1', 'goal-1'],
      ['chat-2', 'goal-2'],
    ]);
  });

  it.each([
    ['done', 'goalActionSuccess', true],
    ['stale', 'goalActionStale', true],
    ['unconfirmed', 'goalActionUnconfirmed', true],
    ['busy', 'goalActionBusy', false],
    ['failed', 'goalActionFailed_pause', false],
    ['held', null, false],
  ] as const)(
    'a %s control is worded for what happened; the list is read again: %s',
    async (outcome, message, relists) => {
      postMock.mockResolvedValue(outcome === 'done' ? { outcome, goalId: 'goal-1', status: 'paused' } : { outcome });
      const { result } = renderHook(() => useActiveGoals());

      await act(async () => {
        await result.current.handleGoalAction(goal('chat-1', 'goal-1'), 'pause');
      });

      const shown = [...toastMock.success.mock.calls, ...toastMock.error.mock.calls].map(([text]) => text);
      expect(shown).toEqual(message ? [message] : []);
      expect(fetchMock).toHaveBeenCalledTimes(relists ? 1 : 0);
    },
  );
});
