import { describe, expect, it } from 'vitest';

import { HELPER_KEYS, helperKeySequence, type HelperKey } from '../terminalKeys';

describe('helperKeySequence', () => {
  it.each([
    ['escape', '\x1b'],
    ['tab', '\t'],
    ['interrupt', '\x03'],
    ['endOfInput', '\x04'],
  ] as const)('sends the control code of %s whatever the cursor key mode', (key, expected) => {
    expect(helperKeySequence(key, false)).toBe(expected);
    expect(helperKeySequence(key, true)).toBe(expected);
  });

  it.each([
    ['up', '\x1b[A', '\x1bOA'],
    ['down', '\x1b[B', '\x1bOB'],
    ['right', '\x1b[C', '\x1bOC'],
    ['left', '\x1b[D', '\x1bOD'],
  ] as const)('sends the arrow %s as an editor or pager expects it in application mode', (key, normal, application) => {
    expect(helperKeySequence(key, false)).toBe(normal);
    expect(helperKeySequence(key, true)).toBe(application);
  });

  it('offers every key it can send, each once, in a fixed order', () => {
    const all: HelperKey[] = ['escape', 'tab', 'interrupt', 'endOfInput', 'up', 'down', 'left', 'right'];

    expect([...HELPER_KEYS]).toEqual(all);
    expect(new Set(HELPER_KEYS.map((key) => helperKeySequence(key, false))).size).toBe(all.length);
  });
});
