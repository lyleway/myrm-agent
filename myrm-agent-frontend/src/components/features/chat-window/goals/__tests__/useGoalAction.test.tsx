// @vitest-environment jsdom
/**
 * One goal control is out at a time, whichever button of the card sent it, and it is made for the goal the card shows.
 *
 * Real scenario: "retry now" in the usage-limit row and the resume button of the header both put a waiting goal back
 * to work; pressing both before the server answered must not send the request twice. A card that is behind (its goal
 * was replaced in another tab) is told so and reads the goal again, instead of acting on the new goal.
 */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { postMock, sonnerToast, stableT, storeActions } = vi.hoisted(() => ({
  stableT: (key: string) => key,
  postMock: vi.fn(),
  sonnerToast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
  storeActions: { updateGoalStatus: vi.fn(), refreshActiveGoal: vi.fn() },
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('sonner', () => ({ toast: sonnerToast }));
vi.mock('@/store/chat/goals/goalActionClient', () => ({ postGoalAction: postMock }));
vi.mock('@/store/chat/goals/useGoalStore', () => ({ useGoalStore: { getState: () => storeActions } }));

import { useGoalAction } from '../useGoalAction';

const done = (status: string, goalId = 'goal-1') => ({ outcome: 'done', goalId, status });

describe('useGoalAction', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('ignores a second control while the first is out, and takes the next one once it was answered', async () => {
    let answer: (result: ReturnType<typeof done>) => void = () => undefined;
    postMock.mockReturnValueOnce(new Promise((resolve) => (answer = resolve))).mockResolvedValue(done('cancelled'));
    const { result } = renderHook(() => useGoalAction('chat-1', 'goal-1'));

    let first: Promise<boolean> = Promise.resolve(false);
    let second = true;
    await act(async () => {
      first = result.current.run('unwait');
      second = await result.current.run('resume');
    });

    expect(second).toBe(false);
    expect(result.current.pendingAction).toBe('unwait');
    expect(postMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      answer(done('active'));
      expect(await first).toBe(true);
    });

    expect(result.current.pendingAction).toBeNull();
    await act(async () => {
      expect(await result.current.run('cancel')).toBe(true);
    });
    expect(postMock.mock.calls.map(([, , action]) => action)).toEqual(['unwait', 'cancel']);
  });

  it('keeps a control that is still out from holding the controls of another chat', async () => {
    let answer: (result: ReturnType<typeof done>) => void = () => undefined;
    postMock.mockReturnValueOnce(new Promise((resolve) => (answer = resolve))).mockResolvedValue(done('paused'));
    const { result, rerender } = renderHook(({ chatId, goalId }) => useGoalAction(chatId, goalId), {
      initialProps: { chatId: 'chat-1', goalId: 'goal-1' },
    });

    let first: Promise<boolean> = Promise.resolve(false);
    await act(async () => {
      first = result.current.run('resume');
    });
    expect(result.current.pendingAction).toBe('resume');

    rerender({ chatId: 'chat-2', goalId: 'goal-2' });
    expect(result.current.pendingAction).toBeNull();
    await act(async () => {
      expect(await result.current.run('pause')).toBe(true);
    });

    rerender({ chatId: 'chat-1', goalId: 'goal-1' });
    expect(result.current.pendingAction).toBe('resume');
    await act(async () => {
      expect(await result.current.run('resume')).toBe(false);
    });
    expect(postMock.mock.calls.map(([chatId, goalId, action]) => [chatId, goalId, action])).toEqual([
      ['chat-1', 'goal-1', 'resume'],
      ['chat-2', 'goal-2', 'pause'],
    ]);

    await act(async () => {
      answer(done('active'));
      await first;
    });
    expect(result.current.pendingAction).toBeNull();
  });

  it.each([
    ['chat', null, 'goal-1'],
    ['goal', 'chat-1', null],
  ])('sends nothing without a %s', async (_missing, chatId, goalId) => {
    const { result } = renderHook(() => useGoalAction(chatId, goalId));

    await act(async () => {
      expect(await result.current.run('pause')).toBe(false);
    });

    expect(postMock).not.toHaveBeenCalled();
  });

  it('names the goal the card shows and writes the status the server reports onto that goal', async () => {
    postMock.mockResolvedValue(done('needs_human_review'));
    const { result } = renderHook(() => useGoalAction('chat-1', 'goal-1'));

    await act(async () => {
      expect(await result.current.run('resume')).toBe(true);
    });

    expect(postMock).toHaveBeenCalledWith('chat-1', 'goal-1', 'resume', undefined);
    expect(sonnerToast.success).toHaveBeenCalledWith('goalActionSuccess_resume');
    expect(storeActions.updateGoalStatus).toHaveBeenCalledWith('chat-1', 'goal-1', 'needs_human_review', undefined);
  });

  it('keeps the note of a pause as the reason of the pause, and not the note of a rejected review', async () => {
    postMock.mockResolvedValueOnce(done('paused')).mockResolvedValueOnce(done('active'));
    const { result } = renderHook(() => useGoalAction('chat-1', 'goal-1'));

    await act(async () => {
      await result.current.run('pause', '  waiting for design  ');
      await result.current.run('reject', 'try the other approach');
    });

    expect(storeActions.updateGoalStatus.mock.calls.map(([, , , reason]) => reason)).toEqual([
      'waiting for design',
      undefined,
    ]);
  });

  it.each([
    ['busy', 'goalActionBusy', false],
    ['stale', 'goalActionStale', true],
    ['unconfirmed', 'goalActionUnconfirmed', true],
    ['failed', 'goalActionFailed_resume', false],
  ] as const)(
    'a %s control is worded for what happened, writes nothing and frees the controls',
    async (outcome, message, rereads) => {
      postMock.mockResolvedValueOnce({ outcome }).mockResolvedValue(done('active'));
      const { result } = renderHook(() => useGoalAction('chat-1', 'goal-1'));

      await act(async () => {
        expect(await result.current.run('resume')).toBe(false);
      });

      expect(sonnerToast.error).toHaveBeenCalledWith(message);
      expect(storeActions.updateGoalStatus).not.toHaveBeenCalled();
      expect(storeActions.refreshActiveGoal.mock.calls).toEqual(rereads ? [['chat-1']] : []);
      await act(async () => {
        expect(await result.current.run('resume')).toBe(true);
      });
    },
  );

  it('says nothing more when a risk rule holds the note: the notice was shown when it was refused', async () => {
    postMock.mockResolvedValue({ outcome: 'held' });
    const { result } = renderHook(() => useGoalAction('chat-1', 'goal-1'));

    await act(async () => {
      expect(await result.current.run('reject', 'held text')).toBe(false);
    });

    expect(sonnerToast.error).not.toHaveBeenCalled();
    expect(sonnerToast.success).not.toHaveBeenCalled();
    expect(storeActions.updateGoalStatus).not.toHaveBeenCalled();
  });
});
