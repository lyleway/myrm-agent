/**
 * [INPUT]
 * - @/store/chat/goals/goalControls::GOAL_REFUSAL_CODES (POS: the `detail.code` of the server's refusals)
 * - @/services/riskHeldToast::riskHeldErrorFromResponse (POS: the one notice for text a risk rule holds)
 *
 * [OUTPUT]
 * - GoalWriteFailure: why a request that changes a goal did not take effect
 * - goalWriteFailureOf: reads the failure out of a response the server refused
 * - needsReread: whether the goal on screen can no longer be trusted after a failure
 *
 * [POS]
 * Every request that changes a goal (a control, a budget top-up, a subgoal edit) ends the same few ways, so the card, the
 * background-tasks panel and the `/goal` command word them the same way: the server refused because the goal moved on
 * (`stale`) or is still finishing its last step (`busy`), a risk rule holds the text (`held`, already explained), the
 * request failed (`failed`), or no answer came back and nobody knows whether it was taken (`unconfirmed`).
 */

import { riskHeldErrorFromResponse } from '@/services/riskHeldToast';
import { GOAL_REFUSAL_CODES } from './goalControls';

export type GoalWriteFailure = 'busy' | 'stale' | 'held' | 'failed' | 'unconfirmed';

const HTTP_CONFLICT = 409;
const HTTP_NOT_FOUND = 404;

async function refusalCodeOf(response: Response): Promise<string | null> {
  const body: unknown = await response
    .clone()
    .json()
    .catch(() => null);
  const detail = typeof body === 'object' && body !== null ? (body as { detail?: unknown }).detail : undefined;
  const code = typeof detail === 'object' && detail !== null ? (detail as { code?: unknown }).code : undefined;
  return typeof code === 'string' ? code : null;
}

/** The failure a non-2xx response stands for; `unconfirmed` is never one, a response is an answer. */
export async function goalWriteFailureOf(response: Response): Promise<Exclude<GoalWriteFailure, 'unconfirmed'>> {
  if (response.status === HTTP_CONFLICT || response.status === HTTP_NOT_FOUND) {
    const code = await refusalCodeOf(response);
    if (code === GOAL_REFUSAL_CODES.busy) {
      return 'busy';
    }
    if (code === GOAL_REFUSAL_CODES.state_conflict || code === GOAL_REFUSAL_CODES.not_found) {
      return 'stale';
    }
    return 'failed';
  }
  return (await riskHeldErrorFromResponse(response)) ? 'held' : 'failed';
}

/** A goal that moved on, or an outcome nobody saw: what the card shows may not be the goal any more, so read it again. */
export function needsReread(failure: GoalWriteFailure): boolean {
  return failure === 'stale' || failure === 'unconfirmed';
}
