import { act, renderHook } from '@testing-library/react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { describe, expect, it } from 'vitest';
import { createFormSetters } from '../fieldSetters';
import { createEmptyForm } from '../form';

function useFormHarness() {
  const [form, setForm] = useState(createEmptyForm);
  const set = useMemo(() => createFormSetters(setForm), []);
  const commits = useRef(0);
  useEffect(() => {
    commits.current += 1;
  });
  return { form, set, commits };
}

describe('createFormSetters', () => {
  it('sets one field and leaves the others untouched', () => {
    const { result } = renderHook(useFormHarness);
    const before = result.current.form;

    act(() => result.current.set.name('Agent'));

    expect(result.current.form).toEqual({ ...before, name: 'Agent' });
  });

  it('applies functional updates to the latest value, one after another', () => {
    const { result } = renderHook(useFormHarness);

    act(() => {
      result.current.set.suggestionPrompts((prev) => [...prev, 'a']);
      result.current.set.suggestionPrompts((prev) => [...prev, 'b']);
    });

    expect(result.current.form.suggestionPrompts).toEqual(['a', 'b']);
  });

  it('keeps simultaneous updates to different fields', () => {
    const { result } = renderHook(useFormHarness);

    act(() => {
      result.current.set.name('Agent');
      result.current.set.maxIterations(7);
    });

    expect(result.current.form).toMatchObject({ name: 'Agent', maxIterations: 7 });
  });

  it('skips the re-render when the value is unchanged', () => {
    const { result } = renderHook(useFormHarness);
    const commitsBefore = result.current.commits.current;

    act(() => result.current.set.name(''));

    expect(result.current.commits.current).toBe(commitsBefore);
  });

  it('hands out setters that stay stable across renders', () => {
    const { result } = renderHook(useFormHarness);
    const first = result.current.set;

    act(() => result.current.set.name('Agent'));

    expect(result.current.set).toBe(first);
    expect(result.current.set.name).toBe(first.name);
  });
});
