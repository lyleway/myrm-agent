/**
 * [INPUT]
 * ./knownSseEventTypes::KNOWN_SSE_EVENT_TYPE_VALUES, normalizeSseEventType (POS: SSE type 白名单)
 * ./types::AgentStreamEvent (POS: 全部 SSE 事件的 discriminated union)
 *
 * [OUTPUT]
 * SseEnvelope / parseSseEnvelope：SSE 行 JSON 校验层，拒绝未知 type，规范化 harness 别名后交给 reducer。
 *
 * [POS]
 * 手写严格校验替代运行时 schema 库：只在入口处校验必须的 type/messageId/error/error_type/compression_exhausted
 * 与 data，未知字段原样保留（原 catchall 语义），通过后再规范化 harness 的 cancelled 别名。
 */
import { isKnownSseEventType, normalizeSseEventType } from './knownSseEventTypes';
import type { AgentStreamEvent } from './types';

export interface SseEnvelope {
  type: string;
  messageId?: string;
  error?: string;
  error_type?: string;
  compression_exhausted?: boolean;
  data?: unknown;
  [key: string]: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isOptionalString(value: unknown): value is string | undefined {
  return value === undefined || typeof value === 'string';
}

function isOptionalBoolean(value: unknown): value is boolean | undefined {
  return value === undefined || typeof value === 'boolean';
}

/**
 * Validates an SSE payload and returns a normalized envelope for the stream reducer.
 * Returns null when the payload is not an object, a checked field has the wrong type,
 * or the event type is not in the known set.
 */
export function parseSseEnvelope(raw: unknown): AgentStreamEvent | null {
  if (!isRecord(raw)) {
    return null;
  }
  if (
    typeof raw.type !== 'string' ||
    !isOptionalString(raw.messageId) ||
    !isOptionalString(raw.error) ||
    !isOptionalString(raw.error_type) ||
    !isOptionalBoolean(raw.compression_exhausted)
  ) {
    return null;
  }
  if (!isKnownSseEventType(raw.type)) {
    return null;
  }
  const normalizedType = normalizeSseEventType(raw.type);
  if (!isKnownSseEventType(normalizedType)) {
    return null;
  }
  return {
    ...raw,
    type: normalizedType,
  } as AgentStreamEvent;
}
