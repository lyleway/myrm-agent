import { describe, expect, it } from 'vitest';

import type { ProgressItem } from '@/store/chat/types';
import { settleInterruptedTools } from '../interruptedTools';
import { makeStep } from './progressStepsKit';

const INTERRUPTED = 'interrupted';

const toolCall = (overrides: Partial<ProgressItem> = {}): ProgressItem =>
  makeStep({
    step_key: 'delegation_claude_tool',
    tool_call_id: 'toolu_1',
    items: [{ text: 'claude: Write — note.txt' }],
    status: undefined,
    ...overrides,
  });

describe('settleInterruptedTools', () => {
  it('leaves a call without a result alone while the turn runs: it is in flight', () => {
    const steps = [toolCall()];

    expect(settleInterruptedTools(steps, true, INTERRUPTED)).toBe(steps);
  });

  it('reads a call that never got a result as interrupted once the turn is over', () => {
    const [step] = settleInterruptedTools([toolCall()], false, INTERRUPTED);

    expect(step).toMatchObject({ status: 'warning', error: INTERRUPTED, tool_call_id: 'toolu_1' });
  });

  it('settles a call a helper agent made the same way, and keeps it under its parent', () => {
    const [step] = settleInterruptedTools([toolCall({ parent_step_key: 'toolu_agent' })], false, INTERRUPTED);

    expect(step).toMatchObject({ status: 'warning', parent_step_key: 'toolu_agent' });
  });

  it.each([
    ['finished', toolCall({ status: 'complete' })],
    ['failed', toolCall({ status: 'error', error: 'Permission denied' })],
    ['refused', toolCall({ status: 'error', error: 'The user did not allow this action.' })],
    [
      'the status line of the delegation',
      makeStep({ step_key: 'delegation_claude_status', items: [], status: undefined }),
    ],
    ['a step of the agent itself', makeStep({ step_key: 'web_search', status: undefined })],
  ])('does not touch %s', (_kind, step) => {
    const steps = [step];

    expect(settleInterruptedTools(steps, false, INTERRUPTED)).toBe(steps);
  });

  it('settles only the calls that have no result, and hands back the others as they were', () => {
    const finished = toolCall({ tool_call_id: 'toolu_2', status: 'complete' });
    const cut = toolCall({ tool_call_id: 'toolu_3' });

    const settled = settleInterruptedTools([finished, cut], false, INTERRUPTED);

    expect(settled[0]).toBe(finished);
    expect(settled[1]).toMatchObject({ tool_call_id: 'toolu_3', status: 'warning' });
  });

  it('does not change the steps it was given', () => {
    const cut = toolCall();

    settleInterruptedTools([cut], false, INTERRUPTED);

    expect(cut.status).toBeUndefined();
    expect(cut.error).toBeUndefined();
  });
});
