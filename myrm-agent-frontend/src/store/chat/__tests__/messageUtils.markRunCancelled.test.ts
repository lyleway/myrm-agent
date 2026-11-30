import { describe, expect, it, vi } from 'vitest';

import {
  RUN_CANCELLED_STEP_KEY,
  markRunCancelled,
  settleStoppedRun,
  withRunCancelledStep,
} from '@/store/chat/messageUtils';
import type { Message, ProgressItem } from '@/store/chat/types';

vi.mock('@/services/i18nToastService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/i18nToastService')>()),
  translateI18nKey: (key: string) => `t:${key}`,
}));

const USER_CANCEL_STEP: ProgressItem = {
  step_key: RUN_CANCELLED_STEP_KEY,
  items: [{ text: 't:progressSteps.runCancelled' }],
  status: 'cancelled',
};

function makeMessage(messageId: string, extra: Partial<Message> = {}): Message {
  return {
    messageId,
    chatId: 'chat-1',
    role: 'assistant',
    content: 'partial answer',
    createdAt: new Date('2026-11-30T00:00:00.000Z'),
    progressSteps: [{ step_key: 'searching' }],
    ...extra,
  };
}

describe('withRunCancelledStep', () => {
  it('appends the cancelled step with the words of a user Stop', () => {
    const steps: ProgressItem[] = [{ step_key: 'searching' }];

    expect(withRunCancelledStep(steps, 'user_cancelled')).toEqual([{ step_key: 'searching' }, USER_CANCEL_STEP]);
    expect(steps).toEqual([{ step_key: 'searching' }]);
  });

  it('reads any other reason as a forced end', () => {
    const [step] = withRunCancelledStep(undefined, 'estop');

    expect(step).toEqual({ ...USER_CANCEL_STEP, items: [{ text: 't:progressSteps.runTerminated' }] });
  });

  it('hands back the same list when the run already carries the step, whichever reason comes second', () => {
    const steps: ProgressItem[] = [{ step_key: 'searching' }, USER_CANCEL_STEP];

    expect(withRunCancelledStep(steps, 'estop')).toBe(steps);
  });
});

describe('markRunCancelled', () => {
  it('writes the cancelled step and status on the target message only, leaving the input untouched', () => {
    const target = makeMessage('msg-1');
    const other = makeMessage('msg-2');
    const messages = [target, other];

    const result = markRunCancelled(messages, 'msg-1');

    expect(result[0]).toMatchObject({ completionStatus: 'cancelled', content: 'partial answer' });
    expect(result[0].progressSteps).toEqual([{ step_key: 'searching' }, USER_CANCEL_STEP]);
    expect(result[1]).toBe(other);
    expect(target.completionStatus).toBeUndefined();
    expect(target.progressSteps).toEqual([{ step_key: 'searching' }]);
  });

  it('starts the step list of a message that has none yet', () => {
    const result = markRunCancelled([makeMessage('msg-1', { progressSteps: undefined })], 'msg-1');

    expect(result[0].progressSteps).toEqual([USER_CANCEL_STEP]);
  });

  it.each(['complete', 'truncated', 'budget_blocked', 'error'] as const)(
    'leaves a message that already ended as %s alone',
    (completionStatus) => {
      const messages = [makeMessage('msg-1', { completionStatus })];

      expect(markRunCancelled(messages, 'msg-1')).toBe(messages);
    },
  );

  it('does not stack a second step on a run whose cancel event already arrived', () => {
    const messages = [makeMessage('msg-1', { progressSteps: [USER_CANCEL_STEP] })];

    const result = markRunCancelled(messages, 'msg-1');

    expect(result[0].progressSteps).toEqual([USER_CANCEL_STEP]);
    expect(result[0].completionStatus).toBe('cancelled');
  });

  it('reaches a stored row through the request id of the running turn', () => {
    const earlier = makeMessage('uuid-1', { requestMessageId: 'req-1' });
    const latest = makeMessage('uuid-2', { requestMessageId: 'req-1' });

    const result = markRunCancelled([earlier, latest], 'req-1');

    expect(result[0]).toBe(earlier);
    expect(result[1].completionStatus).toBe('cancelled');
  });

  it('ignores a user message that carries the id and an id nobody carries', () => {
    const messages = [makeMessage('msg-1', { role: 'user' })];

    expect(markRunCancelled(messages, 'msg-1')).toBe(messages);
    expect(markRunCancelled(messages, 'ghost')).toBe(messages);
    expect(markRunCancelled([], 'msg-1')).toEqual([]);
  });
});

describe('settleStoppedRun', () => {
  it('drops the waiting step and marks the run cancelled in one pass', () => {
    const messages = [makeMessage('msg-1', { progressSteps: [{ step_key: 'waiting_for_turn' }] })];

    const result = settleStoppedRun(messages, 'msg-1');

    expect(result[0].progressSteps).toEqual([USER_CANCEL_STEP]);
    expect(result[0].completionStatus).toBe('cancelled');
  });

  it('still clears the waiting step of a run that had finished', () => {
    const messages = [
      makeMessage('msg-1', { completionStatus: 'complete', progressSteps: [{ step_key: 'waiting_for_turn' }] }),
    ];

    const result = settleStoppedRun(messages, 'msg-1');

    expect(result[0].progressSteps).toEqual([]);
    expect(result[0].completionStatus).toBe('complete');
  });

  it('is a no-op when the turn has no assistant message yet', () => {
    const messages = [makeMessage('msg-1', { role: 'user' })];

    expect(settleStoppedRun(messages, 'msg-1')).toBe(messages);
  });
});
