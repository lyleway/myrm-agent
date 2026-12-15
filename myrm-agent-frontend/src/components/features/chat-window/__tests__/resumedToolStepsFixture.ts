/**
 * [INPUT]
 * - @/store/chat/messageHydration::parseMessages (POS: the hydration a reload runs on stored rows)
 *
 * [OUTPUT]
 * - REQUEST_ID / CALL_IDS / ANALYZING_STEP: ids and the step every row starts with
 * - shellStep: A tool step the way the stream stores it
 * - storedRow: One assistant row as the history API returns it, with the steps in its metadata
 * - storedApprovalChain / hydratedApprovalChain: The rows of a turn whose three commands were approved one at a time
 *
 * [POS]
 * Shared fixture of the resumed-tool-steps tests. Each approval resumes the turn in a new stream and each stream
 * stores its own assistant row, which repeats the call the stream resumed: the first row holds [analysis, A], the second
 * [analysis, A, B], the third [analysis, B, C] and the last [analysis, C].
 */
import { parseMessages } from '@/store/chat/messageHydration';
import type { Message, ProgressItem } from '@/store/chat/types';

export const REQUEST_ID = 'r-approval-chain';
export const CALL_IDS = { a: 'tool-call-a', b: 'tool-call-b', c: 'tool-call-c' } as const;

export const ANALYZING_STEP: ProgressItem = { step_key: 'analyzing_query' };

export function shellStep(call: keyof typeof CALL_IDS, overrides: Partial<ProgressItem> = {}): ProgressItem {
  return {
    step_key: 'bash_code_execute_tool_tool',
    tool_name: 'bash_code_execute_tool',
    items: [{ code: `rm -rf approval_scratch_${call}` }],
    tool_call_id: CALL_IDS[call],
    reason: `Remove approval_scratch_${call} directory as requested`,
    ...overrides,
  };
}

/** An assistant row as the history API returns it: the steps sit in `metadata`, the request id in `request_message_id`. */
export function storedRow(messageId: string, steps: ProgressItem[], requestId: string = REQUEST_ID): Message {
  return {
    messageId,
    chatId: 'chat-1',
    role: 'assistant',
    content: '',
    createdAt: new Date('2026-12-14T11:57:20Z'),
    metadata: { request_message_id: requestId, progressSteps: steps },
  };
}

export function storedApprovalChain(): Message[] {
  return [
    {
      messageId: REQUEST_ID,
      chatId: 'chat-1',
      role: 'user',
      content: 'Run these three commands, one call each',
      createdAt: new Date('2026-12-14T11:57:13Z'),
    },
    storedRow('asst-1', [ANALYZING_STEP, shellStep('a')]),
    storedRow('asst-2', [ANALYZING_STEP, shellStep('a'), shellStep('b')]),
    storedRow('asst-3', [ANALYZING_STEP, shellStep('b'), shellStep('c')]),
    storedRow('asst-4', [ANALYZING_STEP, shellStep('c')]),
  ];
}

export function hydratedApprovalChain(): Message[] {
  return parseMessages(storedApprovalChain());
}
