/**
 * A goal control names the goal it was made for and says what became of it, the same for the card, the panel and `/goal`.
 *
 * Real scenario: the card shows goal A; A is cancelled and B created in another tab; the card's pause must not touch
 * B (the server answers with a state conflict, which the client reports as stale). A pause that gets no answer is
 * neither done nor failed: nobody knows whether the server took it.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchMock, riskHeld } = vi.hoisted(() => ({ fetchMock: vi.fn(), riskHeld: vi.fn() }));
vi.mock('@/lib/api', () => ({ fetchWithTimeout: fetchMock }));
vi.mock('@/services/riskHeldToast', () => ({ riskHeldErrorFromResponse: riskHeld }));

import { GOAL_REFUSAL_CODES } from '../goalControls';
import { postGoalAction } from '../goalActionClient';

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const refusal = (status: number, code: string) => json(status, { detail: { code, message: 'refused' } });
const receipt = (goalId: string, newStatus: string) =>
  json(200, { status: 'success', goal_id: goalId, new_status: newStatus });

describe('postGoalAction', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    riskHeld.mockResolvedValue(null);
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  it('posts the action for the goal on screen, with a trimmed note only when there is one', async () => {
    fetchMock.mockResolvedValue(receipt('goal-1', 'paused'));

    await postGoalAction('chat-1', 'goal-1', 'pause', '  waiting for design  ');
    await postGoalAction('chat-1', 'goal-1', 'cancel', '   ');

    expect(fetchMock.mock.calls.map(([url, init]) => [url, JSON.parse(String((init as RequestInit).body))])).toEqual([
      ['/goals/chat-1/status', { action: 'pause', goal_id: 'goal-1', note: 'waiting for design' }],
      ['/goals/chat-1/status', { action: 'cancel', goal_id: 'goal-1' }],
    ]);
  });

  it('is done with the goal and status the server reports, not the one the action was expected to reach', async () => {
    fetchMock.mockResolvedValue(receipt('goal-1', 'needs_human_review'));

    expect(await postGoalAction('chat-1', 'goal-1', 'resume')).toEqual({
      outcome: 'done',
      goalId: 'goal-1',
      status: 'needs_human_review',
    });
  });

  it.each([
    ['a body that is not a receipt', json(200, { status: 'success' })],
    ['a status nobody knows', receipt('goal-1', 'unknown')],
    ['a body that is not JSON', new Response('<html>ok</html>', { status: 200 })],
  ])('is unconfirmed when the server answers with %s', async (_label, response) => {
    fetchMock.mockResolvedValue(response);

    expect(await postGoalAction('chat-1', 'goal-1', 'pause')).toEqual({ outcome: 'unconfirmed' });
  });

  it.each(['pause', 'resume', 'cancel', 'approve', 'reject', 'unwait'] as const)(
    'is stale when the server says the goal moved on for %s',
    async (action) => {
      fetchMock.mockResolvedValue(refusal(409, GOAL_REFUSAL_CODES.state_conflict));

      expect(await postGoalAction('chat-1', 'goal-1', action)).toEqual({ outcome: 'stale' });
    },
  );

  it('is stale when the server no longer has the goal for this chat', async () => {
    fetchMock.mockResolvedValue(refusal(404, GOAL_REFUSAL_CODES.not_found));

    expect(await postGoalAction('chat-1', 'goal-1', 'pause')).toEqual({ outcome: 'stale' });
  });

  it('is busy when the server refuses to put the goal back to work while its last step finishes', async () => {
    fetchMock.mockResolvedValue(refusal(409, GOAL_REFUSAL_CODES.busy));

    expect(await postGoalAction('chat-1', 'goal-1', 'resume')).toEqual({ outcome: 'busy' });
  });

  it.each([
    ['a conflict that carries no code', json(409, { detail: 'refused' })],
    ['a route that does not exist', json(404, { detail: 'Not Found' })],
    ['an invalid request', json(422, { detail: [] })],
    ['a server error', json(500, { detail: 'boom' })],
  ])('is a plain failure for %s', async (_label, response) => {
    fetchMock.mockResolvedValue(response);

    expect(await postGoalAction('chat-1', 'goal-1', 'resume')).toEqual({ outcome: 'failed' });
  });

  it('is held, once explained, when a risk rule holds the note', async () => {
    fetchMock.mockResolvedValue(json(400, { detail: { code: 'risk_held' } }));
    riskHeld.mockResolvedValue(new Error('held'));

    expect(await postGoalAction('chat-1', 'goal-1', 'reject', 'key sk-AAAAAABBBBBBCCCCCCDDDD-0')).toEqual({
      outcome: 'held',
    });
    expect(riskHeld).toHaveBeenCalledTimes(1);
  });

  it('is unconfirmed instead of throwing when no answer comes back', async () => {
    fetchMock.mockRejectedValue(new Error('offline'));

    expect(await postGoalAction('chat-1', 'goal-1', 'pause')).toEqual({ outcome: 'unconfirmed' });
  });
});
