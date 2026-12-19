// @vitest-environment jsdom
/**
 * The card's subgoal edits are made for the goal on screen, and the card reads the goal again after an edit that was
 * taken or may have been, so the next removal names what the server has.
 *
 * Real scenario: the user adds a subgoal and removes it a moment later. Without the second read, the list on screen
 * would not know the subgoal it just added, so the removal would have no `created_at` to name it with.
 */
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { addMock, removeMock, sonnerToast, stableT, storeActions } = vi.hoisted(() => ({
  stableT: (key: string) => key,
  addMock: vi.fn(),
  removeMock: vi.fn(),
  sonnerToast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
  storeActions: { refreshActiveGoal: vi.fn() },
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('sonner', () => ({ toast: sonnerToast }));
vi.mock('@/store/chat/goals/goalSubgoalClient', () => ({ addGoalSubgoal: addMock, removeGoalSubgoal: removeMock }));
vi.mock('@/store/chat/goals/useGoalStore', () => ({ useGoalStore: { getState: () => storeActions } }));

import { useGoalSubgoalEdits } from '../useGoalSubgoalEdits';
import type { GoalState } from '../goalStatusTypes';

const goal: GoalState = {
  goalId: 'goal-1',
  objective: 'Ship it',
  status: 'active',
  tokensUsed: 0,
  timeUsedSeconds: 0,
  subgoals: [
    { text: 'first', created_at: '2026-01-01T00:00:00+00:00' },
    { text: 'second', created_at: '2026-01-01T00:00:05+00:00' },
  ],
};

const edits = () => renderHook(() => useGoalSubgoalEdits('chat-1', goal)).result.current;

describe('useGoalSubgoalEdits adding', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('adds the text to the goal on screen, confirms it and reads the goal again', async () => {
    addMock.mockResolvedValue({ outcome: 'done' });

    expect(await edits().addSubgoal('write the docs')).toBe(true);

    expect(addMock).toHaveBeenCalledWith('chat-1', 'goal-1', 'write the docs');
    expect(sonnerToast.success).toHaveBeenCalledWith('subgoalAdded');
    expect(storeActions.refreshActiveGoal).toHaveBeenCalledWith('chat-1');
  });

  it.each(['', '   '])('sends nothing for the blank text %j', async (text) => {
    expect(await edits().addSubgoal(text)).toBe(false);

    expect(addMock).not.toHaveBeenCalled();
    expect(sonnerToast.error).not.toHaveBeenCalled();
  });

  it.each([
    ['stale', 'goalActionStale', true],
    ['unconfirmed', 'goalActionUnconfirmed', true],
    ['failed', 'subgoalAddFailed', false],
  ] as const)('a %s add is worded for what happened and keeps the text', async (outcome, message, rereads) => {
    addMock.mockResolvedValue({ outcome });

    expect(await edits().addSubgoal('write the docs')).toBe(false);

    expect(sonnerToast.error).toHaveBeenCalledWith(message);
    expect(sonnerToast.success).not.toHaveBeenCalled();
    expect(storeActions.refreshActiveGoal.mock.calls).toEqual(rereads ? [['chat-1']] : []);
  });

  it('says nothing more when a risk rule holds the text: the notice was shown when it was refused', async () => {
    addMock.mockResolvedValue({ outcome: 'held' });

    expect(await edits().addSubgoal('key sk-AAAAAABBBBBBCCCCCCDDDD-0')).toBe(false);

    expect(sonnerToast.error).not.toHaveBeenCalled();
    expect(sonnerToast.success).not.toHaveBeenCalled();
    expect(storeActions.refreshActiveGoal).not.toHaveBeenCalled();
  });
});

describe('useGoalSubgoalEdits removing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('names the goal, the position and the creation time the card shows at that position', async () => {
    removeMock.mockResolvedValue({ outcome: 'done' });

    await edits().removeSubgoal(1);

    expect(removeMock).toHaveBeenCalledWith('chat-1', 'goal-1', 1, '2026-01-01T00:00:05+00:00');
    expect(sonnerToast.success).toHaveBeenCalledWith('subgoalRemoved');
    expect(storeActions.refreshActiveGoal).toHaveBeenCalledWith('chat-1');
  });

  it('sends nothing for a position the card does not show', async () => {
    await edits().removeSubgoal(2);

    expect(removeMock).not.toHaveBeenCalled();
    expect(sonnerToast.error).not.toHaveBeenCalled();
  });

  it.each([
    ['stale', 'goalActionStale', true],
    ['unconfirmed', 'goalActionUnconfirmed', true],
    ['failed', 'subgoalRemoveFailed', false],
  ] as const)('a %s removal is worded for what happened', async (outcome, message, rereads) => {
    removeMock.mockResolvedValue({ outcome });

    await edits().removeSubgoal(0);

    expect(sonnerToast.error).toHaveBeenCalledWith(message);
    expect(sonnerToast.success).not.toHaveBeenCalled();
    expect(storeActions.refreshActiveGoal.mock.calls).toEqual(rereads ? [['chat-1']] : []);
  });
});
