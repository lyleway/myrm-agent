import { describe, expect, it } from 'vitest';
import type { Agent } from '@/services/agent';
import { applyConfigChange, baselineOf, createEmptyForm, formFromAgent, hasFormChanges } from '../form';

const bareAgent: Agent = {
  id: 'a1',
  user_id: 'u1',
  name: 'Bare',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

describe('createEmptyForm', () => {
  it('returns independent collections on every call', () => {
    const a = createEmptyForm();
    const b = createEmptyForm();

    expect(a).toEqual(b);
    expect(a.selectedSkillIds).not.toBe(b.selectedSkillIds);
    expect(a.enabledBuiltinTools).not.toBe(b.enabledBuiltinTools);
  });
});

describe('formFromAgent', () => {
  it('reads the gradient index from the avatar and falls back to 0', () => {
    expect(formFromAgent({ ...bareAgent, avatar_url: 'gradient:7' }).selectedGradient).toBe(7);
    expect(formFromAgent({ ...bareAgent, avatar_url: 'https://example.com/a.png' }).selectedGradient).toBe(0);
    expect(formFromAgent(bareAgent).selectedGradient).toBe(0);
  });

  it('yields exactly the empty form for an agent without optional fields', () => {
    expect(formFromAgent(bareAgent)).toEqual({ ...createEmptyForm(), name: 'Bare' });
  });
});

describe('baselineOf', () => {
  it('records the text the server received and detaches the collections', () => {
    const form = {
      ...createEmptyForm(),
      name: ' A ',
      description: ' d ',
      systemPrompt: ' p ',
      selectedSkillIds: ['s'],
    };

    const baseline = baselineOf(form);

    expect(baseline).toMatchObject({ name: 'A', description: 'd', systemPrompt: 'p' });
    expect(baseline.selectedSkillIds).toEqual(['s']);
    expect(baseline.selectedSkillIds).not.toBe(form.selectedSkillIds);
  });
});

describe('hasFormChanges', () => {
  it('is false for equal content in separate instances', () => {
    expect(hasFormChanges(createEmptyForm(), createEmptyForm())).toBe(false);
  });

  it('compares model selections by provider, model and kwargs', () => {
    const base = { ...createEmptyForm(), modelSelection: { providerId: 'p', model: 'm' } };

    expect(hasFormChanges({ ...base, modelSelection: { providerId: 'p', model: 'm' } }, base)).toBe(false);
    expect(
      hasFormChanges({ ...base, modelSelection: { providerId: 'p', model: 'm', modelKwargs: { t: 1 } } }, base),
    ).toBe(true);
    expect(hasFormChanges({ ...base, modelSelection: null }, base)).toBe(true);
  });

  it('ignores the MCP tool picks', () => {
    const base = createEmptyForm();

    expect(hasFormChanges({ ...base, mcpToolSelections: { s: ['t'] } }, base)).toBe(false);
  });
});

describe('applyConfigChange', () => {
  it('overwrites only the submitted keys', () => {
    const form = { ...createEmptyForm(), name: 'Keep', selectedSkillIds: ['old'], systemPrompt: 'old prompt' };

    const next = applyConfigChange(form, { selectedSkillIds: ['new'] });

    expect(next).toEqual({ ...form, selectedSkillIds: ['new'] });
  });

  it('keeps an empty system prompt and clears an empty browser source', () => {
    const form = { ...createEmptyForm(), systemPrompt: 'old prompt', browserSource: 'cloud' };

    const next = applyConfigChange(form, { systemPrompt: '', browserSource: '' });

    expect(next.systemPrompt).toBe('');
    expect(next.browserSource).toBeUndefined();
  });
});
