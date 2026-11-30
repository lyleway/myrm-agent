import { describe, expect, it } from 'vitest';

import { isRemoteRuleRefusal } from '../externalAgentPermission';

const answer = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const envelope = (...details: Array<{ field: string; issue: string }>) => ({ error: { details } });
const REMOTE = { field: 'reason', issue: 'remote' };

describe('isRemoteRuleRefusal', () => {
  it('reads the reason under detail, where the server puts every refusal but a 404', async () => {
    expect(await isRemoteRuleRefusal(answer(409, { detail: envelope(REMOTE) }))).toBe(true);
  });

  it('reads the reason of an envelope sent bare', async () => {
    expect(await isRemoteRuleRefusal(answer(409, envelope({ field: 'agent', issue: 'claude' }, REMOTE)))).toBe(true);
  });

  it.each([
    ['another status', answer(403, { detail: envelope(REMOTE) })],
    ['success', answer(200, { detail: envelope(REMOTE) })],
    ['another reason', answer(409, { detail: envelope({ field: 'reason', issue: 'asset_tampered' }) })],
    ['the same word under another field', answer(409, { detail: envelope({ field: 'agent', issue: 'remote' }) })],
    ['a plain message', answer(409, { detail: 'remote' })],
    ['no details', answer(409, { detail: { error: {} } })],
    ['a body that is not JSON', new Response('conflict', { status: 409 })],
    ['an empty body', new Response(null, { status: 409 })],
  ])('does not take %s for a refusal because of the connection', async (_, response) => {
    expect(await isRemoteRuleRefusal(response)).toBe(false);
  });
});
