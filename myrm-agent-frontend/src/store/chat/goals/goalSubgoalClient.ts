/**
 * [INPUT]
 * @/lib/api::fetchWithTimeout (POS: REST with a deadline)
 * @/store/chat/goals/goalWriteOutcome::goalWriteFailureOf (POS: what a refused request stands for)
 *
 * [OUTPUT]
 * - GoalSubgoalResult: whether the server took a subgoal edit, or why not.
 * - addGoalSubgoal: adds a subgoal to the goal the caller shows.
 * - removeGoalSubgoal: removes the subgoal the caller shows at a position.
 *
 * [POS]
 * The requests behind the subgoal list of the goal card. An edit names the goal it was made for; a removal names the
 * subgoal by its position and the `created_at` the card shows there, so a list that changed since (another tab added or
 * removed one) is refused as stale instead of removing a different subgoal. Neither call throws.
 */

import { fetchWithTimeout } from '@/lib/api';
import { type GoalWriteFailure, goalWriteFailureOf } from './goalWriteOutcome';

export type GoalSubgoalResult = { outcome: 'done' } | { outcome: GoalWriteFailure };

async function send(request: () => Promise<Response>, what: string): Promise<GoalSubgoalResult> {
  try {
    const res = await request();
    return res.ok ? { outcome: 'done' } : { outcome: await goalWriteFailureOf(res) };
  } catch (error) {
    console.error(`Network error: failed to ${what}`, error);
    return { outcome: 'unconfirmed' };
  }
}

export function addGoalSubgoal(chatId: string, goalId: string, text: string): Promise<GoalSubgoalResult> {
  return send(
    () =>
      fetchWithTimeout(`/goals/${chatId}/subgoals`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ goal_id: goalId, text }),
      }),
    'add subgoal',
  );
}

export function removeGoalSubgoal(
  chatId: string,
  goalId: string,
  index: number,
  createdAt: string,
): Promise<GoalSubgoalResult> {
  const seen = new URLSearchParams({ goal_id: goalId, created_at: createdAt });
  return send(
    () => fetchWithTimeout(`/goals/${chatId}/subgoals/${index}?${seen.toString()}`, { method: 'DELETE' }),
    'remove subgoal',
  );
}
