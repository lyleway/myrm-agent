import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { E2EEHandshakeError } from '../errors';
import { E2EE_ALGORITHM } from '../protocol';
import { E2EESession } from '../session';
import { useE2EEStatus } from '../useE2EEStatus';

const SERVER_KEY = new Uint8Array(32).fill(9);
const KEYS = { initiatorToResponder: new Uint8Array(32), responderToInitiator: new Uint8Array(32) };
const session = () => new E2EESession('test-session-abc12345', SERVER_KEY, KEYS);

const ensure = vi.hoisted(() => vi.fn<() => Promise<unknown>>());
const held = vi.hoisted(() => vi.fn<() => unknown>());

vi.mock('@/lib/mobileRemote', () => ({ ensureMobileE2EE: () => ensure() }));
vi.mock('@/lib/e2ee/sessionManager', () => ({ getE2EESession: () => held() }));

beforeEach(() => {
  ensure.mockReset();
  held.mockReset().mockReturnValue(null);
});

describe('useE2EEStatus', () => {
  it('is not established while the page has no session, and says which algorithm it will use', async () => {
    ensure.mockResolvedValue(null);

    const { result } = renderHook(() => useE2EEStatus());
    await waitFor(() => expect(ensure).toHaveBeenCalled());

    expect(result.current).toEqual({
      established: false,
      fingerprint: null,
      algorithm: E2EE_ALGORITHM,
      sessionIdPrefix: null,
      error: null,
    });
  });

  it('is established, with the fingerprint of the desktop key and a short session id, once the handshake is through', async () => {
    const opened = session();
    ensure.mockImplementation(() => {
      held.mockReturnValue(opened);
      return Promise.resolve(opened);
    });

    const { result } = renderHook(() => useE2EEStatus());

    await waitFor(() => expect(result.current.established).toBe(true));
    expect(result.current.fingerprint).toMatch(/^[0-9a-f]{4}( [0-9a-f]{4}){3}$/);
    expect(result.current.sessionIdPrefix).toBe('test-ses');
    expect(result.current.error).toBeNull();
  });

  it('starts established when the page already holds a session', async () => {
    held.mockReturnValue(session());
    ensure.mockResolvedValue(session());

    const { result } = renderHook(() => useE2EEStatus());

    expect(result.current.established).toBe(true);
    await waitFor(() => expect(ensure).toHaveBeenCalled());
  });

  it.each(['failed', 'upgrade_required'] as const)('reports why the handshake failed: %s', async (reason) => {
    ensure.mockRejectedValue(new E2EEHandshakeError(reason, 'no'));

    const { result } = renderHook(() => useE2EEStatus());

    await waitFor(() => expect(result.current.error).toBe(reason));
    expect(result.current.established).toBe(false);
  });

  it('says nothing about errors that are not handshake errors', async () => {
    ensure.mockRejectedValue(new Error('network error'));

    const { result } = renderHook(() => useE2EEStatus());
    await waitFor(() => expect(ensure).toHaveBeenCalled());
    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.error).toBeNull();
    expect(result.current.established).toBe(false);
  });

  it('does not touch its state after the page that asked is gone', async () => {
    const pending: { resolve: (value: E2EESession | null) => void } = { resolve: () => undefined };
    ensure.mockReturnValue(
      new Promise((resolve) => {
        pending.resolve = resolve;
      }),
    );

    const { result, unmount } = renderHook(() => useE2EEStatus());
    unmount();
    held.mockReturnValue(session());
    pending.resolve(session());
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });

    expect(result.current.established).toBe(false);
  });
});
