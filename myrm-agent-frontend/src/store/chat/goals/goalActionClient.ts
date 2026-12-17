/**
 * [INPUT]
 * @/lib/api::fetchWithTimeout (POS: REST with a deadline)
 * @/store/chat/goals/goalWriteOutcome::goalWriteFailureOf (POS: what a refused request stands for)
 *
 * [OUTPUT]
 * - GoalActionResult: what became of a goal control: done with the server's receipt, or why it did not take effect.
 * - postGoalAction: sends one goal control for the goal the caller shows and says what became of it, never throws.
 *
 * [POS]
 * The request behind every goal control (goal card, background-tasks panel, `/goal` command), so each of them tells a
 * goal that moved on, a goal still finishing its last step, a held note and an answer that never came apart in the same
 * way. The control names the goal it was made for; the receipt names the goal and the status the server left it in, so
 * the caller writes what the server did instead of what it expected. The caller words the failure in its own toast; a
 * held note has been explained here already.
 */

import {
  type GoalAction,
  type GoalStatus,
  isGoalStatus,
} from '@/components/features/chat-window/goals/goalStatusTypes';
import { fetchWithTimeout } from '@/lib/api';
import { type GoalWriteFailure, goalWriteFailureOf } from './goalWriteOutcome';

export type GoalActionResult = { outcome: 'done'; goalId: string; status: GoalStatus } | { outcome: GoalWriteFailure };

/** The goal and status a successful control reports; null when the body is not a receipt. */
async function receiptOf(response: Response): Promise<{ goalId: string; status: GoalStatus } | null> {
  const body: unknown = await response.json().catch(() => null);
  if (typeof body !== 'object' || body === null) {
    return null;
  }
  const { goal_id: goalId, new_status: status } = body as { goal_id?: unknown; new_status?: unknown };
  return typeof goalId === 'string' && isGoalStatus(status) ? { goalId, status } : null;
}

export async function postGoalAction(
  chatId: string,
  goalId: string,
  action: GoalAction,
  note?: string,
): Promise<GoalActionResult> {
  try {
    const trimmedNote = note?.trim();
    const res = await fetchWithTimeout(`/goals/${chatId}/status`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(trimmedNote ? { action, goal_id: goalId, note: trimmedNote } : { action, goal_id: goalId }),
    });
    if (!res.ok) {
      return { outcome: await goalWriteFailureOf(res) };
    }
    const receipt = await receiptOf(res);
    return receipt ? { outcome: 'done', ...receipt } : { outcome: 'unconfirmed' };
  } catch (error) {
    console.error(`Network error: failed to ${action} goal`, error);
    return { outcome: 'unconfirmed' };
  }
}
