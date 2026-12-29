/**
 * [INPUT]
 * - (none)
 *
 * [OUTPUT]
 * - isPlainObject, deepEqual, deepClone
 *
 * [POS]
 * Plain-data helpers shared by config merge/sync paths. They cover the JSON-shaped
 * values those paths carry and keep a stable, dependency-free contract.
 */

const hasOwn = Object.prototype.hasOwnProperty;

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== 'object') {
    return false;
  }
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

export function deepEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) {
    return true;
  }
  if (typeof a === 'number' && typeof b === 'number' && Number.isNaN(a) && Number.isNaN(b)) {
    return true;
  }
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') {
    return false;
  }
  if (a instanceof Date || b instanceof Date) {
    return a instanceof Date && b instanceof Date && a.getTime() === b.getTime();
  }
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) {
      return false;
    }
    return a.every((item, index) => deepEqual(item, b[index]));
  }
  if (!isPlainObject(a) || !isPlainObject(b)) {
    return false;
  }
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  if (keysA.length !== keysB.length) {
    return false;
  }
  return keysA.every((key) => hasOwn.call(b, key) && deepEqual(a[key], b[key]));
}

function cloneValue(value: unknown): unknown {
  if (value === null || typeof value !== 'object') {
    return value;
  }
  if (value instanceof Date) {
    return new Date(value.getTime());
  }
  if (Array.isArray(value)) {
    return value.map(cloneValue);
  }
  if (value instanceof Map) {
    return new Map(Array.from(value, ([k, v]) => [cloneValue(k), cloneValue(v)]));
  }
  if (value instanceof Set) {
    return new Set(Array.from(value, (item) => cloneValue(item)));
  }
  if (!isPlainObject(value)) {
    return value;
  }
  const copy: Record<string, unknown> = {};
  for (const key of Object.keys(value)) {
    copy[key] = cloneValue(value[key]);
  }
  return copy;
}

export function deepClone<T>(value: T): T {
  return cloneValue(value) as T;
}
