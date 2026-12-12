/**
 * Every request that changes a goal ends the same few ways, and only two of them mean the goal on screen cannot be
 * trusted any more.
 *
 * Real scenario: a 404 from a reverse proxy in front of the server is not "the goal is gone". Only the server's own
 * refusal codes make a refusal stale or busy; anything else is a plain failure.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { riskHeld } = vi.hoisted(() => ({ riskHeld: vi.fn() }));
vi.mock('@/services/riskHeldToast', () => ({ riskHeldErrorFromResponse: riskHeld }));

import { GOAL_REFUSAL_CODES } from '../goalControls';
import { goalWriteFailureOf, needsReread } from '../goalWriteOutcome';

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const refusal = (status: number, code: unknown) => json(status, { detail: { code, message: 'refused' } });

describe('goalWriteFailureOf', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    riskHeld.mockResolvedValue(null);
  });

  it.each([
    ['busy', refusal(409, GOAL_REFUSAL_CODES.busy)],
    ['stale', refusal(409, GOAL_REFUSAL_CODES.state_conflict)],
    ['stale', refusal(404, GOAL_REFUSAL_CODES.not_found)],
  ] as const)("reads %s from the code of the server's refusal", async (expected, response) => {
    expect(await goalWriteFailureOf(response)).toBe(expected);
  });

  it.each([
    ['a conflict with a code nobody knows', refusal(409, 'something_else')],
    ['a conflict whose code is not text', refusal(409, 7)],
    ['a conflict with a plain text reason', json(409, { detail: 'refused' })],
    ['a conflict that is not JSON', new Response('<html>conflict</html>', { status: 409 })],
    ['a not-found that carries no code', json(404, { detail: 'Not Found' })],
    ['a server error', json(500, { detail: 'boom' })],
  ])('is a plain failure for %s', async (_reason, response) => {
    expect(await goalWriteFailureOf(response)).toBe('failed');
  });

  it('is held when a risk rule holds the text, and then only', async () => {
    riskHeld.mockResolvedValueOnce(new Error('held'));

    expect(await goalWriteFailureOf(json(400, { detail: { code: 'risk_held' } }))).toBe('held');
    expect(await goalWriteFailureOf(json(400, { detail: 'invalid' }))).toBe('failed');
  });

  it('leaves the response readable for the caller', async () => {
    const response = refusal(409, GOAL_REFUSAL_CODES.busy);

    await goalWriteFailureOf(response);

    expect(response.bodyUsed).toBe(false);
  });
});

describe('needsReread', () => {
  it.each([
    ['stale', true],
    ['unconfirmed', true],
    ['busy', false],
    ['held', false],
    ['failed', false],
  ] as const)('after a %s request the goal on screen needs rereading: %s', (failure, expected) => {
    expect(needsReread(failure)).toBe(expected);
  });
});
