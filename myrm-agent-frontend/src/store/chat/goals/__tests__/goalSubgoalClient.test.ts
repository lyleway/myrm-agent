/**
 * A subgoal edit names the goal it was made for, and a removal names the subgoal by position and creation time.
 *
 * Real scenario: another tab removed the first subgoal, so the second one now sits at position 0. The card still shows
 * it at position 1 with its own `created_at`; the removal is refused as stale instead of removing the wrong subgoal.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchMock, riskHeld } = vi.hoisted(() => ({ fetchMock: vi.fn(), riskHeld: vi.fn() }));
vi.mock('@/lib/api', () => ({ fetchWithTimeout: fetchMock }));
vi.mock('@/services/riskHeldToast', () => ({ riskHeldErrorFromResponse: riskHeld }));

import { GOAL_REFUSAL_CODES } from '../goalControls';
import { addGoalSubgoal, removeGoalSubgoal } from '../goalSubgoalClient';

const json = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
const refusal = (status: number, code: string) => json(status, { detail: { code, message: 'refused' } });

describe('goal subgoal client', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    riskHeld.mockResolvedValue(null);
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  describe('addGoalSubgoal', () => {
    it('posts the text for the goal the card shows', async () => {
      fetchMock.mockResolvedValue(json(200));

      const result = await addGoalSubgoal('chat-1', 'goal-1', 'write the docs');

      expect(result).toEqual({ outcome: 'done' });
      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(url).toBe('/goals/chat-1/subgoals');
      expect(init.method).toBe('POST');
      expect(JSON.parse(String(init.body))).toEqual({ goal_id: 'goal-1', text: 'write the docs' });
    });

    it.each([
      ['stale', 'a goal that moved on', refusal(409, GOAL_REFUSAL_CODES.state_conflict)],
      ['stale', 'a goal the server no longer has', refusal(404, GOAL_REFUSAL_CODES.not_found)],
      ['failed', 'a request the server cannot take', json(400, { detail: 'Goal is not active' })],
      ['failed', 'a server error', json(500)],
    ])('is %s for %s', async (outcome, _reason, response) => {
      fetchMock.mockResolvedValue(response);

      expect(await addGoalSubgoal('chat-1', 'goal-1', 'write the docs')).toEqual({ outcome });
    });

    it('is held, once explained, when a risk rule holds the text', async () => {
      fetchMock.mockResolvedValue(json(400, { detail: { code: 'risk_held' } }));
      riskHeld.mockResolvedValue(new Error('held'));

      expect(await addGoalSubgoal('chat-1', 'goal-1', 'key sk-AAAAAABBBBBBCCCCCCDDDD-0')).toEqual({ outcome: 'held' });
    });

    it('is unconfirmed instead of throwing when no answer comes back', async () => {
      fetchMock.mockRejectedValue(new Error('offline'));

      expect(await addGoalSubgoal('chat-1', 'goal-1', 'write the docs')).toEqual({ outcome: 'unconfirmed' });
    });
  });

  describe('removeGoalSubgoal', () => {
    it('names the goal, the position and the creation time the card shows, encoded so the server reads them back', async () => {
      fetchMock.mockResolvedValue(json(200));

      const result = await removeGoalSubgoal('chat-1', 'goal-1', 1, '2026-01-01T00:00:00+00:00');

      expect(result).toEqual({ outcome: 'done' });
      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      // A bare `+` in a query string reads back as a space, so the timestamp would never match the stored one.
      expect(url).toBe('/goals/chat-1/subgoals/1?goal_id=goal-1&created_at=2026-01-01T00%3A00%3A00%2B00%3A00');
      expect(init.method).toBe('DELETE');
    });

    it('is stale when the list changed since the card read it', async () => {
      fetchMock.mockResolvedValue(refusal(409, GOAL_REFUSAL_CODES.state_conflict));

      expect(await removeGoalSubgoal('chat-1', 'goal-1', 1, '2026-01-01T00:00:00+00:00')).toEqual({
        outcome: 'stale',
      });
    });

    it('is unconfirmed instead of throwing when no answer comes back', async () => {
      fetchMock.mockRejectedValue(new Error('offline'));

      expect(await removeGoalSubgoal('chat-1', 'goal-1', 0, '2026-01-01T00:00:00+00:00')).toEqual({
        outcome: 'unconfirmed',
      });
    });
  });
});
