import { describe, expect, it } from 'vitest';

import { resolveProgressSteps } from '@/components/features/message-box/assistant-message/messagePayloads';
import { parseMessages } from '@/store/chat/messageHydration';
import type { Message, ProgressItem } from '@/store/chat/types';
import { collapseResumedToolSteps } from '../resumedToolSteps';
import {
  ANALYZING_STEP,
  CALL_IDS,
  REQUEST_ID,
  hydratedApprovalChain,
  shellStep,
  storedRow,
} from './resumedToolStepsFixture';

/** What each row shows, by call id where a step has one. */
const shownSteps = (rows: Message[]): string[][] =>
  rows.map((row) => resolveProgressSteps(row).map((step) => step.tool_call_id ?? step.step_key));

function deepFreeze<T>(value: T): T {
  if (typeof value === 'object' && value !== null && !Object.isFrozen(value)) {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}

describe('collapseResumedToolSteps', () => {
  describe('an approval chain stored one row per resumed stream', () => {
    it('shows each call once, in the last row that holds it, and keeps the analysis step of every row', () => {
      const rows = hydratedApprovalChain();

      const shown = collapseResumedToolSteps(rows);

      expect(shownSteps(shown)).toEqual([
        [],
        ['analyzing_query'],
        ['analyzing_query', CALL_IDS.a],
        ['analyzing_query', CALL_IDS.b],
        ['analyzing_query', CALL_IDS.c],
      ]);
      expect(shown.map((row) => row.messageId)).toEqual(rows.map((row) => row.messageId));
    });

    it('cuts the persisted copy of the steps too, which the row falls back to when its own list is empty', () => {
      const shown = collapseResumedToolSteps(hydratedApprovalChain());

      expect(shown[1].metadata?.progressSteps).toEqual([ANALYZING_STEP]);
      expect(shown[1].metadata?.request_message_id).toBe(REQUEST_ID);
      expect(shown[2].metadata?.progressSteps).toEqual([ANALYZING_STEP, shellStep('a')]);
    });

    it('leaves the stored rows as they are: the input is not changed and rows that need no cut stay the same object', () => {
      const rows = deepFreeze(hydratedApprovalChain());

      const shown = collapseResumedToolSteps(rows);

      expect(shown).not.toBe(rows);
      expect(shown[0]).toBe(rows[0]);
      expect(shown[4]).toBe(rows[4]);
      expect(shown[1]).not.toBe(rows[1]);
      expect(resolveProgressSteps(rows[1]).map((step) => step.tool_call_id)).toEqual([undefined, CALL_IDS.a]);
    });
  });

  describe('which copy of a call is kept', () => {
    it('keeps the copy of the later row, which carries how the call ended', () => {
      const failed = shellStep('a', { status: 'error', error: 'exit 1' });
      const rows = parseMessages([storedRow('asst-1', [shellStep('a')]), storedRow('asst-2', [failed])]);

      const shown = collapseResumedToolSteps(rows);

      expect(resolveProgressSteps(shown[0])).toEqual([]);
      expect(resolveProgressSteps(shown[1])).toEqual([failed]);
    });

    it('does not bring a dropped call back through the persisted copy when the first row ends up empty', () => {
      const rows = parseMessages([storedRow('asst-1', [shellStep('a')]), storedRow('asst-2', [shellStep('a')])]);

      const shown = collapseResumedToolSteps(rows);

      expect(shown[0].progressSteps).toEqual([]);
      expect(resolveProgressSteps(shown[0])).toEqual([]);
    });

    it('cuts a row that keeps its steps only in the metadata', () => {
      const metadataOnly = (id: string, steps: ProgressItem[]): Message => ({
        ...storedRow(id, steps),
        requestMessageId: REQUEST_ID,
      });
      const rows = [metadataOnly('asst-1', [ANALYZING_STEP, shellStep('a')]), metadataOnly('asst-2', [shellStep('a')])];

      const shown = collapseResumedToolSteps(rows);

      expect(shownSteps(shown)).toEqual([['analyzing_query'], [CALL_IDS.a]]);
      expect(shown[0].progressSteps).toBeUndefined();
    });

    it('cuts the steps of a row whose metadata the history API sent as a JSON string, and leaves the string alone', () => {
      const asString = (message: Message): Message => ({
        ...message,
        metadata: JSON.stringify(message.metadata) as unknown as Message['metadata'],
      });
      const rows = parseMessages([
        asString(storedRow('asst-1', [shellStep('a')])),
        asString(storedRow('asst-2', [shellStep('a')])),
      ]);

      const shown = collapseResumedToolSteps(rows);

      expect(shown[0].progressSteps).toEqual([]);
      expect(shown[1].progressSteps).toEqual([shellStep('a')]);
      expect(typeof shown[0].metadata).toBe('string');
    });
  });

  describe('which rows are compared', () => {
    it('compares only rows of one request: the same call id in another request stays', () => {
      const rows = parseMessages([
        storedRow('asst-1', [shellStep('a')], 'r-first'),
        storedRow('asst-2', [shellStep('a')], 'r-first'),
        storedRow('asst-3', [shellStep('a')], 'r-second'),
        storedRow('asst-4', [shellStep('a')], 'r-second'),
        storedRow('asst-5', [shellStep('a')], 'r-third'),
      ]);

      const shown = collapseResumedToolSteps(rows);

      expect(shownSteps(shown)).toEqual([[], [CALL_IDS.a], [], [CALL_IDS.a], [CALL_IDS.a]]);
    });

    it('leaves user rows, rows of no request, and the compacted summary row where they are', () => {
      const summary: Message = {
        messageId: 'compacted-summary-view',
        chatId: 'chat-1',
        createdAt: new Date('2026-12-14T11:00:00Z'),
        content: '',
        role: 'system',
        isCompactedSummaryView: true,
      };
      const live: Message = { ...storedRow('live', []), requestMessageId: undefined, progressSteps: [shellStep('a')] };
      const rows = [summary, ...hydratedApprovalChain(), live];

      const shown = collapseResumedToolSteps(rows);

      expect(shown).toHaveLength(rows.length);
      expect(shown[0]).toBe(summary);
      expect(shown[1]).toBe(rows[1]);
      expect(shown.at(-1)).toBe(live);
      expect(shownSteps(shown).slice(2, 6)).toEqual([
        ['analyzing_query'],
        ['analyzing_query', CALL_IDS.a],
        ['analyzing_query', CALL_IDS.b],
        ['analyzing_query', CALL_IDS.c],
      ]);
    });

    it('keeps steps that carry no call id', () => {
      const search = { step_key: 'search' };
      const rows = parseMessages([
        storedRow('asst-1', [ANALYZING_STEP, search]),
        storedRow('asst-2', [ANALYZING_STEP, search]),
      ]);

      expect(collapseResumedToolSteps(rows)).toBe(rows);
    });
  });

  describe('nothing to collapse', () => {
    it('returns the same list when no call repeats within a request', () => {
      const rows = parseMessages([storedRow('asst-1', [shellStep('a')]), storedRow('asst-2', [shellStep('b')])]);

      expect(collapseResumedToolSteps(rows)).toBe(rows);
    });

    it('does not read the steps of a request that owns a single row', () => {
      const guarded = (id: string, requestId: string): Message => {
        const row: Message = { ...storedRow(id, [shellStep('a')], requestId), requestMessageId: requestId };
        Object.defineProperty(row, 'progressSteps', {
          enumerable: true,
          get() {
            throw new Error(`steps of ${id} were read`);
          },
        });
        return row;
      };

      expect(() =>
        collapseResumedToolSteps([guarded('asst-1', 'r-first'), guarded('asst-2', 'r-second')]),
      ).not.toThrow();
      expect(() => collapseResumedToolSteps([guarded('asst-1', 'r-first'), guarded('asst-2', 'r-first')])).toThrow(
        'steps of asst-1 were read',
      );
    });

    it('returns an empty list for an empty chat', () => {
      const rows: Message[] = [];

      expect(collapseResumedToolSteps(rows)).toBe(rows);
    });
  });

  describe('repeated projection', () => {
    it('hands back the row it made for the same source row while the same calls stay dropped', () => {
      const rows = hydratedApprovalChain();
      const first = collapseResumedToolSteps(rows);

      const sameRows = collapseResumedToolSteps([...rows]);
      const withNextStream = collapseResumedToolSteps([
        ...rows,
        ...parseMessages([storedRow('asst-5', [ANALYZING_STEP, shellStep('c')])]),
      ]);

      expect(sameRows[1]).toBe(first[1]);
      expect(sameRows[3]).toBe(first[3]);
      expect(withNextStream[1]).toBe(first[1]);
      expect(withNextStream[3]).toBe(first[3]);
      expect(withNextStream[4]).not.toBe(first[4]);
      expect(shownSteps(withNextStream).slice(4)).toEqual([['analyzing_query'], ['analyzing_query', CALL_IDS.c]]);
    });
  });
});
