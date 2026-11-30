import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect } from 'vitest';
import { buildBuiltinActions } from '@/store/builtinActions';

const LANGUAGES = ['zh', 'en'] as const;

function loadLocale(lang: (typeof LANGUAGES)[number]): Record<string, unknown> {
  const source = readFileSync(resolve(process.cwd(), 'locales', `${lang}.json`), 'utf-8');
  return JSON.parse(source) as Record<string, unknown>;
}

function lookupMessage(messages: Record<string, unknown>, key: string): unknown {
  return key.split('.').reduce<unknown>((node, part) => {
    return typeof node === 'object' && node !== null ? (node as Record<string, unknown>)[part] : undefined;
  }, messages);
}

describe('buildBuiltinActions', () => {
  const actions = buildBuiltinActions();

  it('returns 19 builtin actions', () => {
    expect(actions).toHaveLength(19);
  });

  it('all actions have required fields', () => {
    for (const action of actions) {
      expect(action.id).toMatch(/^builtin:/);
      expect(action.name).toBeTruthy();
      expect(action.description).toBeTruthy();
      expect(action.type).toBe('action');
      expect(typeof action.execute).toBe('function');
    }
  });

  it('actions that support arguments have argsHint', () => {
    expect(actions.find((a) => a.name === 'compact')?.argsHint).toBe('[topic]');
    expect(actions.find((a) => a.name === 'yolo')?.argsHint).toBe('[on|off|<seconds>]');
    expect(actions.find((a) => a.name === 'freeze')?.argsHint).toBe('[off|resume]');
  });

  it('actions with aliases have correct aliases', () => {
    expect(actions.find((a) => a.name === 'compact')?.aliases).toEqual(['compress']);
    expect(actions.find((a) => a.name === 'freeze')?.aliases).toEqual(['estop']);
    expect(actions.find((a) => a.name === 'new')?.aliases).toEqual(['reset']);
    expect(actions.find((a) => a.name === 'stop')?.aliases).toEqual(['cancel', 'abort']);
    expect(actions.find((a) => a.name === 'model')?.aliases).toEqual(['switch-model']);
    expect(actions.find((a) => a.name === 'fork')?.aliases).toEqual(['branch']);
    expect(actions.find((a) => a.name === 'sandbox')?.aliases).toEqual(['worktree']);
    expect(actions.find((a) => a.name === 'context')?.aliases).toEqual(['footprint', 'ctx']);

    const loop = actions.find((a) => a.name === 'loop');
    expect(loop?.argsHint).toBe('[--interval <time>] [--times <N>] [--until <cond>] <prompt> | status | stop');
    expect(loop?.aliases).toEqual(['repeat']);

    const pet = actions.find((a) => a.name === 'pet');
    expect(pet?.argsHint).toBe('[toggle | list | <slug>]');
    expect(pet?.aliases).toEqual(['pets']);

    const memo = actions.find((a) => a.name === 'memo');
    expect(memo?.argsHint).toBe('[transcript | topic]');
    expect(memo?.aliases).toEqual(['meeting', 'minutes']);

    const reviewWeek = actions.find((a) => a.name === 'review-week');
    expect(reviewWeek?.argsHint).toBe('[timeframe | focus-area]');
    expect(reviewWeek?.aliases).toEqual(['week-review', 'weekly-digest', 'extract-blockers']);
  });

  it('focus and sandbox actions have no argsHint (no arguments)', () => {
    expect(actions.find((a) => a.name === 'focus')?.argsHint).toBeUndefined();
    expect(actions.find((a) => a.name === 'sandbox')?.argsHint).toBeUndefined();
  });

  it('all action ids are unique', () => {
    const ids = actions.map((a) => a.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('all action names are unique', () => {
    const names = actions.map((a) => a.name);
    expect(new Set(names).size).toBe(names.length);
  });

  it('expected action names exist', () => {
    const names = actions.map((a) => a.name);
    expect(names).toEqual(
      expect.arrayContaining([
        'compact',
        'focus',
        'yolo',
        'freeze',
        'new',
        'stop',
        'model',
        'learn',
        'fork',
        'sandbox',
        'goal',
        'loop',
        'pet',
        'memo',
        'review-week',
        'design-image',
        'context',
      ]),
    );
  });

  it.each(LANGUAGES)('every action description is a message in %s', (lang) => {
    const messages = loadLocale(lang);
    for (const action of actions) {
      expect(lookupMessage(messages, action.description), `${action.name} description key`).toEqual(expect.any(String));
    }
  });
});
