import type { Messages } from './locale-manifest';

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function mergeDeep(base: unknown, extra: unknown): unknown {
  if (isPlainObject(base) && isPlainObject(extra)) {
    const merged: Record<string, unknown> = { ...base };
    for (const [key, value] of Object.entries(extra)) {
      merged[key] = key in base ? mergeDeep(base[key], value) : value;
    }
    return merged;
  }
  return extra === undefined ? base : extra;
}

export function mergeMessages(base: Messages, extra: Partial<Messages>): Messages {
  return mergeDeep(base, extra) as Messages;
}
