import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { useConnectionAttempt } from '../useConnectionAttempt';

describe('useConnectionAttempt', () => {
  it('treats a begun attempt as current', () => {
    const { result } = renderHook(() => useConnectionAttempt());

    const attempt = result.current.begin();

    expect(attempt.isCurrent()).toBe(true);
  });

  it('ends the current attempt', () => {
    const { result } = renderHook(() => useConnectionAttempt());
    const attempt = result.current.begin();

    result.current.end();

    expect(attempt.isCurrent()).toBe(false);
  });

  it('keeps an ended attempt ended when the next one begins', () => {
    const { result } = renderHook(() => useConnectionAttempt());
    const first = result.current.begin();
    result.current.end();

    const second = result.current.begin();

    expect(first.isCurrent()).toBe(false);
    expect(second.isCurrent()).toBe(true);
  });

  it('ends the earlier attempt when a new one begins without an end in between', () => {
    const { result } = renderHook(() => useConnectionAttempt());
    const first = result.current.begin();

    const second = result.current.begin();

    expect(first.isCurrent()).toBe(false);
    expect(second.isCurrent()).toBe(true);
  });

  it('gives the same answers across re-renders', () => {
    const { result, rerender } = renderHook(() => useConnectionAttempt());
    const attempt = result.current.begin();

    rerender();

    expect(attempt.isCurrent()).toBe(true);
    result.current.end();
    expect(attempt.isCurrent()).toBe(false);
  });

  it('returns stable functions so a hook can list them as effect dependencies', () => {
    const { result, rerender } = renderHook(() => useConnectionAttempt());
    const { begin, end } = result.current;

    rerender();

    expect(result.current.begin).toBe(begin);
    expect(result.current.end).toBe(end);
  });
});
