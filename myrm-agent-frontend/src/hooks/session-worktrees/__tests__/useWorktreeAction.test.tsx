import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import { deferred } from '@/test-utils/deferred';

import { useWorktreeAction } from '../useWorktreeAction';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

const refusal = (reason: string) => new ApiError('English text for the log', 409, [{ field: 'reason', issue: reason }]);

describe('useWorktreeAction', () => {
  it('is idle and without an error at first', () => {
    const { result } = renderHook(() => useWorktreeAction());

    expect(result.current.busy).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it('is busy for as long as the action runs, and hands back what it resolved with', async () => {
    const pending = deferred<string>();
    const { result } = renderHook(() => useWorktreeAction());

    let outcome: Promise<string | undefined> | undefined;
    act(() => {
      outcome = result.current.run(() => pending.promise);
    });
    expect(result.current.busy).toBe(true);

    await act(async () => pending.resolve('done'));

    await expect(outcome).resolves.toBe('done');
    expect(result.current.busy).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it('words a failure in the language of the interface, never with the text of the server', async () => {
    const { result } = renderHook(() => useWorktreeAction());

    let outcome: string | undefined = 'untouched';
    await act(async () => {
      outcome = await result.current.run(() => Promise.reject(refusal('chat-busy')));
    });

    expect(outcome).toBeUndefined();
    expect(result.current.error).toBe('The agent is still working. Wait for the reply to finish and try again.');
    expect(result.current.busy).toBe(false);
  });

  it('gives the failure itself to the caller that has to read more than the reason', async () => {
    const { result } = renderHook(() => useWorktreeAction());
    const failure = refusal('undelivered-work');
    const onError = vi.fn();

    await act(async () => {
      await result.current.run(() => Promise.reject(failure), onError);
    });

    expect(onError).toHaveBeenCalledExactlyOnceWith(failure);
  });

  it('does not call the failure handler when the action works', async () => {
    const { result } = renderHook(() => useWorktreeAction());
    const onError = vi.fn();

    await act(async () => {
      await result.current.run(() => Promise.resolve(1), onError);
    });

    expect(onError).not.toHaveBeenCalled();
  });

  it('falls back to a plain sentence for a failure it cannot name', async () => {
    const { result } = renderHook(() => useWorktreeAction());

    await act(async () => {
      await result.current.run(() => Promise.reject(new TypeError('Failed to fetch')));
    });

    expect(result.current.error).toBe('Something went wrong. Please try again.');
  });

  it('forgets the last failure as soon as the next attempt starts', async () => {
    const { result } = renderHook(() => useWorktreeAction());
    await act(async () => {
      await result.current.run(() => Promise.reject(refusal('chat-busy')));
    });
    expect(result.current.error).not.toBeNull();
    const pending = deferred<number>();

    act(() => {
      void result.current.run(() => pending.promise);
    });

    expect(result.current.error).toBeNull();
    expect(result.current.busy).toBe(true);
    await act(async () => pending.resolve(1));
  });

  it('can be cleared by the dialog that is closing', async () => {
    const { result } = renderHook(() => useWorktreeAction());
    await act(async () => {
      await result.current.run(() => Promise.reject(refusal('no-remote')));
    });

    act(() => result.current.clearError());

    expect(result.current.error).toBeNull();
  });
});
