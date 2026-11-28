import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const manager = vi.hoisted(() => ({
  get: vi.fn(),
  ensureKeyLoaded: vi.fn(),
}));

vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => manager,
}));

import { useStoredConfig } from '@/hooks/settings/useStoredConfig';

const STORED = { enabled: true, proxies: ['http://127.0.0.1:8080'] };

describe('useStoredConfig', () => {
  beforeEach(() => {
    manager.get.mockReset().mockReturnValue(null);
    manager.ensureKeyLoaded.mockReset().mockResolvedValue(true);
  });

  it('waits for, and reads, the key it was given', async () => {
    renderHook(() => useStoredConfig('captchaSolverConfig'));

    await waitFor(() => expect(manager.get).toHaveBeenCalledWith('captchaSolverConfig'));
    expect(manager.ensureKeyLoaded).toHaveBeenCalledWith('captchaSolverConfig');
  });

  it('returns nothing until the manager has the key, then the stored value', async () => {
    let finishLoad: (known: boolean) => void = () => {};
    manager.ensureKeyLoaded.mockReturnValue(new Promise<boolean>((resolve) => (finishLoad = resolve)));
    manager.get.mockReturnValue(STORED);

    const { result } = renderHook(() => useStoredConfig('browserProxy'));

    expect(result.current).toBeUndefined();
    expect(manager.get).not.toHaveBeenCalled();
    await act(async () => {
      finishLoad(true);
    });
    expect(result.current).toEqual(STORED);
  });

  it('returns null once the manager knows that nothing is stored', async () => {
    const { result } = renderHook(() => useStoredConfig('browserProxy'));

    await waitFor(() => expect(result.current).toBeNull());
  });

  it('returns nothing for good when the manager could not read the key', async () => {
    manager.ensureKeyLoaded.mockResolvedValue(false);
    manager.get.mockReturnValue(STORED);

    const { result } = renderHook(() => useStoredConfig('browserProxy'));
    await waitFor(() => expect(manager.ensureKeyLoaded).toHaveBeenCalled());
    await act(async () => {});

    expect(result.current).toBeUndefined();
    expect(manager.get).not.toHaveBeenCalled();
  });

  it('reads nothing once the component is gone', async () => {
    let finishLoad: (known: boolean) => void = () => {};
    manager.ensureKeyLoaded.mockReturnValue(new Promise<boolean>((resolve) => (finishLoad = resolve)));

    const { unmount } = renderHook(() => useStoredConfig('browserProxy'));
    unmount();
    await act(async () => {
      finishLoad(true);
    });

    expect(manager.get).not.toHaveBeenCalled();
  });
});
