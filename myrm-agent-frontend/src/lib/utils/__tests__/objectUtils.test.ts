import { describe, expect, it } from 'vitest';
import { deepClone, deepEqual, isPlainObject } from '../objectUtils';

describe('objectUtils', () => {
  it('recognises plain records and rejects arrays and class instances', () => {
    expect(isPlainObject({})).toBe(true);
    expect(isPlainObject(Object.create(null))).toBe(true);
    expect(isPlainObject([])).toBe(false);
    expect(isPlainObject(new Date())).toBe(false);
    expect(isPlainObject(null)).toBe(false);
  });

  it('compares nested JSON-shaped values independently of key order', () => {
    expect(deepEqual({ a: 1, b: [1, { c: 2 }] }, { b: [1, { c: 2 }], a: 1 })).toBe(true);
    expect(deepEqual({ a: 1 }, { a: 1, b: undefined })).toBe(false);
    expect(deepEqual([1, 2], [1, 2, 3])).toBe(false);
    expect(deepEqual(new Date(1), new Date(1))).toBe(true);
    expect(deepEqual(new Date(1), new Date(2))).toBe(false);
    expect(deepEqual(Number.NaN, Number.NaN)).toBe(true);
  });

  it('clones nested objects, arrays and dates without sharing references', () => {
    const source = { nested: { list: [1, { value: 'x' }] }, when: new Date(5) };
    const copy = deepClone(source);

    expect(copy).toEqual(source);
    expect(copy).not.toBe(source);
    expect(copy.nested).not.toBe(source.nested);
    expect(copy.nested.list).not.toBe(source.nested.list);
    expect(copy.when).not.toBe(source.when);
  });

  it('clones Maps and Sets independently so cache snapshots never share mutable state', () => {
    const map = new Map<string, { version: string }>([['chatSettings', { version: '1000_0' }]]);
    const set = new Set([{ id: 1 }]);

    const mapCopy = deepClone(map);
    const setCopy = deepClone(set);

    expect(mapCopy).toEqual(map);
    expect(mapCopy).not.toBe(map);
    expect(mapCopy.get('chatSettings')).not.toBe(map.get('chatSettings'));
    (mapCopy.get('chatSettings') as { version: string }).version = '2000_0';
    expect(map.get('chatSettings')?.version).toBe('1000_0');
    expect(setCopy).toEqual(set);
    expect(setCopy).not.toBe(set);
    expect([...setCopy][0]).not.toBe([...set][0]);
  });
});
