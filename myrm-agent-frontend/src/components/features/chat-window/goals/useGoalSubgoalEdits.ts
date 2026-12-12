'use client';

import { useTranslations } from 'next-intl';
import { toast } from 'sonner';
import { addGoalSubgoal, type GoalSubgoalResult, removeGoalSubgoal } from '@/store/chat/goals/goalSubgoalClient';
import { needsReread } from '@/store/chat/goals/goalWriteOutcome';
import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import type { GoalState } from './goalStatusTypes';

/**
 * The card's subgoal edits for the goal it shows. An edit names that goal, and a removal also names the `created_at` the
 * card shows at that position, so a list that changed since (another tab) is refused instead of removing a different
 * subgoal. After an edit that was taken, or may have been, the goal is read again: the list on screen then matches the
 * server's, and the next removal names what the server has.
 */
export function useGoalSubgoalEdits(chatId: string, goal: GoalState) {
  const t = useTranslations('Goal');

  const settle = (
    result: GoalSubgoalResult,
    done: 'subgoalAdded' | 'subgoalRemoved',
    failed: 'subgoalAddFailed' | 'subgoalRemoveFailed',
  ): void => {
    const { outcome } = result;
    if (outcome === 'done') {
      toast.success(t(done));
    } else if (outcome === 'stale') {
      toast.error(t('goalActionStale'));
    } else if (outcome === 'unconfirmed') {
      toast.error(t('goalActionUnconfirmed'));
    } else if (outcome === 'failed') {
      toast.error(t(failed));
    }
    if (outcome === 'done' || needsReread(outcome)) {
      void useGoalStore.getState().refreshActiveGoal(chatId);
    }
  };

  /** Resolves whether the server took the subgoal, so the input can keep a text that was not taken. */
  const addSubgoal = async (text: string): Promise<boolean> => {
    if (!text.trim()) {
      return false;
    }
    const result = await addGoalSubgoal(chatId, goal.goalId, text);
    settle(result, 'subgoalAdded', 'subgoalAddFailed');
    return result.outcome === 'done';
  };

  const removeSubgoal = async (index: number): Promise<void> => {
    const createdAt = goal.subgoals?.[index]?.created_at;
    if (createdAt === undefined) {
      return;
    }
    settle(await removeGoalSubgoal(chatId, goal.goalId, index, createdAt), 'subgoalRemoved', 'subgoalRemoveFailed');
  };

  return { addSubgoal, removeSubgoal };
}
