/**
 * [INPUT]
 * - @/components/features/message-box/assistant-message/messagePayloads::resolveProgressSteps (POS: the steps a row shows)
 * - @/lib/utils/typeUtils::isRecord (POS: guard for the persisted metadata copy of the steps)
 *
 * [OUTPUT]
 * - collapseResumedToolSteps: The rows a chat displays, with every tool call shown once across the rows of a request.
 *
 * [POS]
 * Read-side counterpart of the live step merge. A turn that pauses for approval and resumes is stored as one assistant
 * row per stream, and each resumed stream announces the call it resumes once more, so that call is stored in two
 * adjacent rows. While a turn streams, steps are merged by `tool_call_id` inside its one live row; this applies the
 * same rule across the stored rows of a request and keeps the call in the last row, the one that carries its outcome.
 * Display only: the store keeps the stored rows, and the number and order of rows never change.
 */

import { resolveProgressSteps } from '@/components/features/message-box/assistant-message/messagePayloads';
import { isRecord } from '@/lib/utils/typeUtils';
import type { Message, ProgressItem } from '@/store/chat/types';

type RequestRow = Message & { requestMessageId: string };

interface ScannedRow {
  requestId: string;
  steps: ProgressItem[];
}

/** The row shown in place of a source row, reused for as long as the same calls are dropped from it. */
const projectedRows = new WeakMap<Message, { dropped: string; row: Message }>();

function isRequestRow(message: Message): message is RequestRow {
  return message.role === 'assistant' && !!message.requestMessageId;
}

/** Calls can only repeat between rows of one request, so only the requests that own several rows are looked into. */
function requestsOwningSeveralRows(messages: Message[]): Set<string> {
  const seen = new Set<string>();
  const several = new Set<string>();
  for (const message of messages) {
    if (!isRequestRow(message)) {
      continue;
    }
    if (seen.has(message.requestMessageId)) {
      several.add(message.requestMessageId);
    } else {
      seen.add(message.requestMessageId);
    }
  }
  return several;
}

/** Both copies of the steps are cut: `resolveProgressSteps` falls back to the persisted one when the first is empty. */
function withoutCalls(message: Message, dropped: ReadonlySet<string>): Message {
  const droppedKey = [...dropped].join('\n');
  const cached = projectedRows.get(message);
  if (cached?.dropped === droppedKey) {
    return cached.row;
  }

  const keep = (step: ProgressItem): boolean => !step.tool_call_id || !dropped.has(step.tool_call_id);
  const row: Message = { ...message };
  if (message.progressSteps) {
    row.progressSteps = message.progressSteps.filter(keep);
  }
  const metadata = message.metadata;
  if (isRecord(metadata) && Array.isArray(metadata.progressSteps)) {
    row.metadata = { ...metadata, progressSteps: (metadata.progressSteps as ProgressItem[]).filter(keep) };
  }
  projectedRows.set(message, { dropped: droppedKey, row });
  return row;
}

/**
 * Shows each tool call once: a call whose step sits in several assistant rows of one request stays in the last of
 * them. Steps without a `tool_call_id` (the analysis step of every row) are left alone. Returns `messages` itself when
 * no call repeats, and keeps every row that needs no change as the same object.
 */
export function collapseResumedToolSteps(messages: Message[]): Message[] {
  const several = requestsOwningSeveralRows(messages);
  if (several.size === 0) {
    return messages;
  }

  const scanned = new Map<number, ScannedRow>();
  const lastRowOfCall = new Map<string, Map<string, number>>();
  messages.forEach((message, index) => {
    if (!isRequestRow(message) || !several.has(message.requestMessageId)) {
      return;
    }
    const steps = resolveProgressSteps(message);
    scanned.set(index, { requestId: message.requestMessageId, steps });
    let lastRows = lastRowOfCall.get(message.requestMessageId);
    for (const step of steps) {
      if (!step.tool_call_id) {
        continue;
      }
      if (!lastRows) {
        lastRows = new Map();
        lastRowOfCall.set(message.requestMessageId, lastRows);
      }
      lastRows.set(step.tool_call_id, index);
    }
  });

  let rows: Message[] | null = null;
  for (const [index, { requestId, steps }] of scanned) {
    const lastRows = lastRowOfCall.get(requestId);
    const dropped = new Set<string>();
    for (const step of steps) {
      if (step.tool_call_id && lastRows?.get(step.tool_call_id) !== index) {
        dropped.add(step.tool_call_id);
      }
    }
    if (dropped.size > 0) {
      rows ??= messages.slice();
      rows[index] = withoutCalls(messages[index], dropped);
    }
  }
  return rows ?? messages;
}
