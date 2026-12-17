import { describe, expect, it } from 'vitest';

import { buildEditedArgs, hasEditedChanges, initialEditedArgs, isMultilineValue, type InputEntry } from '../editedArgs';
import { EDIT_VECTORS } from './editVectors';

describe('initialEditedArgs', () => {
  it('shows strings as they are, objects as indented JSON, and missing values as empty text', () => {
    const entries: InputEntry[] = [
      ['command', 'ls -la'],
      ['options', { depth: 2 }],
      ['timeout', 30],
      ['cwd', null],
      ['env', undefined],
    ];

    expect(initialEditedArgs(entries)).toEqual({
      command: 'ls -la',
      options: '{\n  "depth": 2\n}',
      timeout: '30',
      cwd: '',
      env: '',
    });
  });
});

describe('isMultilineValue', () => {
  it.each([
    ['a string with a line break', 'line1\nline2', true],
    ['a string with a carriage return', 'line1\rline2', true],
    ['a string of one line', 'select 1', false],
    ['an object, which starts as indented JSON', { depth: 2 }, true],
    ['a list, which starts as indented JSON', [1, 2], true],
    ['an empty object, which starts as one line', {}, false],
    ['a number', 30, false],
    ['a boolean', true, false],
    ['null, which starts as empty text', null, false],
    ['a missing value, which starts as empty text', undefined, false],
  ])('reads %s', (_what, value, multiline) => {
    expect(isMultilineValue(value)).toBe(multiline);
  });
});

describe('buildEditedArgs', () => {
  const original = {
    order_id: '0123',
    count: '42',
    flag: 'true',
    note: null,
    body: '{"a": 1}',
    big: 1234567890123456800,
    options: { token: 'sk-pro...6789', mode: 'r' },
    query: 'select 1',
  };
  const untouched = initialEditedArgs(Object.entries(original));

  it('gives every key back with its own value and type when no text was touched', () => {
    const { args, invalidFields } = buildEditedArgs(original, untouched);

    expect(args).toStrictEqual(original);
    expect(invalidFields).toEqual([]);
  });

  it('changes only the key whose text was edited', () => {
    const { args } = buildEditedArgs(original, { ...untouched, query: 'select 2' });

    expect(args).toStrictEqual({ ...original, query: 'select 2' });
  });

  it('keeps an edited string a string, however it reads', () => {
    const { args, invalidFields } = buildEditedArgs(original, {
      ...untouched,
      count: '100',
      flag: 'false',
      body: '{"a": 2}',
      order_id: '007',
    });

    expect(args).toMatchObject({ count: '100', flag: 'false', body: '{"a": 2}', order_id: '007' });
    expect(invalidFields).toEqual([]);
  });

  it('keeps a string a string when it is edited into broken JSON', () => {
    const { args, invalidFields } = buildEditedArgs({ command: 'ls' }, { command: '{"broken":' });

    expect(args).toEqual({ command: '{"broken":' });
    expect(invalidFields).toEqual([]);
  });

  it.each([
    ['a number', { timeout: 30 }, '45', 45],
    ['a boolean', { overwrite: true }, 'false', false],
    ['an object', { env: { A: 1 } }, '{"A": 2}', { A: 2 }],
    ['an array', { paths: ['/'] }, '["/a", "/b"]', ['/a', '/b']],
  ])('writes %s back as the same kind of JSON', (_kind, source, text, expected) => {
    const [key] = Object.keys(source);

    expect(buildEditedArgs(source, { [key]: text })).toEqual({ args: { [key]: expected }, invalidFields: [] });
  });

  it.each([
    ['a number into words', { timeout: 30 }, 'soon'],
    ['a number into nothing', { timeout: 30 }, ''],
    ['a number into a quoted string', { timeout: 30 }, '"30"'],
    ['a boolean into a number', { overwrite: true }, '1'],
    ['an object into broken JSON', { env: { A: 1 } }, '{"A": '],
    ['an object into an array', { env: { A: 1 } }, '[1, 2]'],
    ['an object into null', { env: { A: 1 } }, 'null'],
    ['an array into an object', { paths: ['/'] }, '{"a": 1}'],
  ])('refuses %s', (_edit, source, text) => {
    const [key] = Object.keys(source);

    expect(buildEditedArgs(source, { [key]: text }).invalidFields).toEqual([key]);
  });

  it.each([
    ['null', { limit: null }],
    ['a missing value', { limit: undefined }],
  ])('reads text over %s as JSON when it parses and as a string when it does not', (_kind, source) => {
    expect(buildEditedArgs(source, { limit: '5' }).args).toEqual({ limit: 5 });
    expect(buildEditedArgs(source, { limit: '[WIP] later' })).toEqual({
      args: { limit: '[WIP] later' },
      invalidFields: [],
    });
  });

  it('names every refused field, in the order of the call, and still gives the rest back', () => {
    const { args, invalidFields } = buildEditedArgs(
      { a: 1, b: 'text', c: { x: 1 }, d: true },
      { a: 'x', b: 'changed', c: '{', d: 'maybe' },
    );

    expect(invalidFields).toEqual(['a', 'c', 'd']);
    expect(args).toEqual({ b: 'changed' });
  });

  it('keeps the keys the edit view did not list, and does not add keys the call never had', () => {
    const { args } = buildEditedArgs({ command: 'ls', timeout: 30 }, { command: 'pwd', extra: 'surprise' });

    expect(args).toStrictEqual({ command: 'pwd', timeout: 30 });
  });

  it('does not take a name that every object inherits for something the person typed', () => {
    const { args } = buildEditedArgs({ constructor: 'a', toString: 'b' }, {});

    expect(args).toStrictEqual({ constructor: 'a', toString: 'b' });
  });

  it('gives a key named __proto__ back as a key of its own', () => {
    const call: Record<string, unknown> = JSON.parse('{"__proto__": {"x": 1}, "q": "a"}');

    const { args } = buildEditedArgs(call, { q: 'b' });

    expect(Object.keys(args)).toEqual(['__proto__', 'q']);
    expect(Object.getPrototypeOf(args)).toBe(Object.prototype);
  });

  it('leaves the original call as it was', () => {
    const call = { options: { mode: 'r' }, q: 'a' };

    buildEditedArgs(call, { options: '{"mode": "w"}', q: 'b' });

    expect(call).toStrictEqual({ options: { mode: 'r' }, q: 'a' });
  });
});

describe('hasEditedChanges', () => {
  const entries: InputEntry[] = [
    ['command', 'ls'],
    ['options', { depth: 2 }],
    ['cwd', null],
  ];

  it('is false when nothing was touched, including a null parameter shown as empty text', () => {
    expect(hasEditedChanges(entries, initialEditedArgs(entries))).toBe(false);
  });

  it('is true as soon as one field differs from what the editor started with', () => {
    expect(hasEditedChanges(entries, { ...initialEditedArgs(entries), command: 'ls -la' })).toBe(true);
    expect(hasEditedChanges(entries, { ...initialEditedArgs(entries), cwd: '/tmp' })).toBe(true);
  });
});

describe('the edit vectors shared with the harness', () => {
  /** What the card does with the field texts: no edit for no change or an invalid field, else the whole call. */
  function cardOutcome(shown: Record<string, unknown>, edits: Record<string, string>) {
    const entries = Object.entries(shown);
    const texts = { ...initialEditedArgs(entries), ...edits };
    const { args, invalidFields } = buildEditedArgs(shown, texts);
    const payload = invalidFields.length === 0 && hasEditedChanges(entries, texts) ? args : null;
    return { payload, invalid: invalidFields };
  }

  it('has vectors to read', () => {
    expect(EDIT_VECTORS.length).toBeGreaterThan(0);
  });

  it.each(EDIT_VECTORS.map((vector) => [vector.id, vector] as const))('sends what vector %s expects', (_id, vector) => {
    expect(cardOutcome(vector.shown, vector.edits)).toEqual({ payload: vector.payload, invalid: vector.invalid });
  });
});
