/** @vitest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { deferred } from '@/test-utils/deferred';
import type { TerminalAvailability } from '@/services/terminal';

const mocks = vi.hoisted(() => ({ getTerminalAvailability: vi.fn<() => Promise<TerminalAvailability>>() }));

vi.mock('@/services/terminal', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/terminal')>()),
  getTerminalAvailability: mocks.getTerminalAvailability,
}));

import { useTerminalAvailability } from '../useTerminalAvailability';

describe('useTerminalAvailability', () => {
  beforeEach(() => {
    mocks.getTerminalAvailability.mockReset();
  });

  it('is loading until the server answers, then available', async () => {
    const answer = deferred<TerminalAvailability>();
    mocks.getTerminalAvailability.mockReturnValue(answer.promise);
    const { result } = renderHook(() => useTerminalAvailability());
    expect(result.current).toEqual({ status: 'loading' });

    await act(async () => answer.resolve({ available: true, reason: null }));

    expect(result.current).toEqual({ status: 'available' });
  });

  it.each([['deployment'], ['remote'], ['host']] as const)('says why no terminal is offered: %s', async (reason) => {
    mocks.getTerminalAvailability.mockResolvedValue({ available: false, reason });
    const { result } = renderHook(() => useTerminalAvailability());

    await waitFor(() => expect(result.current).toEqual({ status: 'unavailable', reason }));
  });

  it('counts a refusal without a reason as not offered for an unknown reason', async () => {
    mocks.getTerminalAvailability.mockResolvedValue({ available: false, reason: null });
    const { result } = renderHook(() => useTerminalAvailability());

    await waitFor(() => expect(result.current).toEqual({ status: 'unavailable', reason: 'unknown' }));
  });

  it('counts a failed question as not offered, because the fallback always works and a terminal that cannot start does not', async () => {
    mocks.getTerminalAvailability.mockRejectedValue(new Error('404'));
    const { result } = renderHook(() => useTerminalAvailability());

    await waitFor(() => expect(result.current).toEqual({ status: 'unavailable', reason: 'unknown' }));
  });

  it('asks nothing while disabled, and asks when it becomes enabled', async () => {
    mocks.getTerminalAvailability.mockResolvedValue({ available: true, reason: null });
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: false },
    });
    expect(mocks.getTerminalAvailability).not.toHaveBeenCalled();
    expect(result.current).toEqual({ status: 'loading' });

    rerender({ enabled: true });

    await waitFor(() => expect(result.current).toEqual({ status: 'available' }));
    expect(mocks.getTerminalAvailability).toHaveBeenCalledTimes(1);
  });

  it('asks again each time it is enabled anew, starting from loading', async () => {
    mocks.getTerminalAvailability.mockResolvedValueOnce({ available: true, reason: null });
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: true },
    });
    await waitFor(() => expect(result.current).toEqual({ status: 'available' }));

    rerender({ enabled: false });
    expect(result.current).toEqual({ status: 'loading' });
    mocks.getTerminalAvailability.mockResolvedValueOnce({ available: false, reason: 'remote' });
    rerender({ enabled: true });

    await waitFor(() => expect(result.current).toEqual({ status: 'unavailable', reason: 'remote' }));
    expect(mocks.getTerminalAvailability).toHaveBeenCalledTimes(2);
  });

  it('shows loading, not the earlier answer, while it asks again', async () => {
    mocks.getTerminalAvailability.mockResolvedValueOnce({ available: true, reason: null });
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: true },
    });
    await waitFor(() => expect(result.current).toEqual({ status: 'available' }));
    const second = deferred<TerminalAvailability>();
    mocks.getTerminalAvailability.mockReturnValueOnce(second.promise);

    rerender({ enabled: false });
    rerender({ enabled: true });

    expect(result.current).toEqual({ status: 'loading' });
    await act(async () => second.resolve({ available: false, reason: 'host' }));
    expect(result.current).toEqual({ status: 'unavailable', reason: 'host' });
  });

  it('does not show the earlier answer even for the render in which it is disabled', async () => {
    mocks.getTerminalAvailability.mockResolvedValueOnce({ available: true, reason: null });
    const seen: string[] = [];
    const { result, rerender } = renderHook(
      ({ enabled }) => {
        const state = useTerminalAvailability(enabled);
        seen.push(state.status);
        return state;
      },
      { initialProps: { enabled: true } },
    );
    await waitFor(() => expect(result.current).toEqual({ status: 'available' }));
    seen.length = 0;

    rerender({ enabled: false });

    expect(seen.length).toBeGreaterThan(0);
    expect(seen).toEqual(seen.map(() => 'loading'));
  });

  it('does not take a late answer to an earlier question for the answer to the present one', async () => {
    const first = deferred<TerminalAvailability>();
    const second = deferred<TerminalAvailability>();
    mocks.getTerminalAvailability.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: true },
    });
    rerender({ enabled: false });
    rerender({ enabled: true });

    await act(async () => first.resolve({ available: true, reason: null }));

    expect(result.current).toEqual({ status: 'loading' });
    await act(async () => second.resolve({ available: false, reason: 'remote' }));
    expect(result.current).toEqual({ status: 'unavailable', reason: 'remote' });
  });

  it('does not take a late failure of an earlier question for the answer to the present one', async () => {
    const first = deferred<TerminalAvailability>();
    const second = deferred<TerminalAvailability>();
    mocks.getTerminalAvailability.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: true },
    });
    rerender({ enabled: false });
    rerender({ enabled: true });

    await act(async () => first.reject(new Error('offline')));

    expect(result.current).toEqual({ status: 'loading' });
    await act(async () => second.resolve({ available: true, reason: null }));
    expect(result.current).toEqual({ status: 'available' });
  });

  it('ignores an answer that arrives after it was disabled', async () => {
    const answer = deferred<TerminalAvailability>();
    mocks.getTerminalAvailability.mockReturnValue(answer.promise);
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: true },
    });

    rerender({ enabled: false });
    await act(async () => answer.resolve({ available: true, reason: null }));

    expect(result.current).toEqual({ status: 'loading' });
  });

  it('ignores a failure that arrives after it was disabled', async () => {
    const answer = deferred<TerminalAvailability>();
    mocks.getTerminalAvailability.mockReturnValue(answer.promise);
    const { result, rerender } = renderHook(({ enabled }) => useTerminalAvailability(enabled), {
      initialProps: { enabled: true },
    });

    rerender({ enabled: false });
    await act(async () => answer.reject(new Error('offline')));

    expect(result.current).toEqual({ status: 'loading' });
  });
});
