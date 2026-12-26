import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getMobilePushSurface, setMobilePushSurface } from '../surfaceFlag';

/** A minimal in-memory IndexedDB good enough for one store, one put and one get. */
function installFakeIndexedDb(initial: Map<string, unknown> = new Map()): Map<string, unknown> {
  const store = new Map(initial);
  const db = {
    objectStoreNames: { contains: () => true },
    createObjectStore: () => undefined,
    close: () => undefined,
    transaction: () => {
      const request: { result?: unknown; onsuccess?: () => void } = {};
      const transaction = {
        oncomplete: undefined as (() => void) | undefined,
        onerror: undefined as (() => void) | undefined,
        onabort: undefined as (() => void) | undefined,
        objectStore: () => ({
          get: (key: string) => {
            request.result = store.get(key);
            queueMicrotask(() => {
              request.onsuccess?.();
              transaction.oncomplete?.();
            });
            return request;
          },
          put: (value: unknown, key: string) => {
            store.set(key, value);
            queueMicrotask(() => transaction.oncomplete?.());
            return request;
          },
        }),
      };
      return transaction;
    },
  };
  const fake = {
    open: () => {
      const request: { result?: unknown; onsuccess?: () => void } = { result: db };
      queueMicrotask(() => request.onsuccess?.());
      return request;
    },
  };
  vi.stubGlobal('indexedDB', fake);
  return store;
}

describe('mobile push surface flag', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('writes and reads the mobile surface', async () => {
    const store = installFakeIndexedDb();

    await setMobilePushSurface();
    await expect(getMobilePushSurface()).resolves.toBe('mobile');
    expect(store.get('surface')).toBe('mobile');
  });

  it('reads nothing before it was written, and nothing without indexedDB', async () => {
    installFakeIndexedDb();

    await expect(getMobilePushSurface()).resolves.toBeNull();
    vi.stubGlobal('indexedDB', undefined);
    await expect(getMobilePushSurface()).resolves.toBeNull();
  });
});
