/**
 * [INPUT]
 * - @shared/config/goal_controls.json (POS: the statuses each goal control starts from and the `detail.code` of the refusals; the server's route test runs every control against every status)
 * - @/components/features/chat-window/goals/goalStatusTypes::GoalAction, GoalStatus (POS: goal vocabulary)
 *
 * [OUTPUT]
 * - canControlGoal: whether a control applies to a goal in a status
 * - restartActionFor: the control that puts a goal in a status back to work, if it takes one
 * - GOAL_REFUSAL_CODES: the `detail.code` of the refusals the goal write routes answer with
 *
 * [POS]
 * The one place the web client decides which controls a goal offers, so a button the server would refuse is never shown
 * and the cards read the same table the server and the chat commands are checked against.
 */

import type { GoalAction, GoalStatus } from '@/components/features/chat-window/goals/goalStatusTypes';
import contract from '@shared/config/goal_controls.json';

interface ControlRule {
  to: GoalStatus;
  from: readonly GoalStatus[];
}

const RULES = contract.controls as Readonly<Record<GoalAction, ControlRule>>;

export const GOAL_REFUSAL_CODES = contract.refusal_codes;

/** Whether `action` starts from `status`; a goal already where the action leads takes no control. */
export function canControlGoal(action: GoalAction, status: GoalStatus): boolean {
  return RULES[action].from.includes(status);
}

/** `unwait` for a waiting goal, `resume` for a paused or budget-limited one; none for a goal that is running, in review or finished. */
export function restartActionFor(status: GoalStatus): 'unwait' | 'resume' | null {
  return (['unwait', 'resume'] as const).find((action) => canControlGoal(action, status)) ?? null;
}
