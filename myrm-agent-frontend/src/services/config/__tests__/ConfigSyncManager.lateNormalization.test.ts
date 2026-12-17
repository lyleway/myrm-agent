/**
 * Cloud mode loads only the core keys before startup normalization runs; every other key arrives afterwards. A
 * normalized key that arrives late is normalized as it lands, so a stored `retrieval` value sheds its retired fields
 * in cloud mode as it does in local mode.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getConfigSyncManager, resetConfigSyncManager } from '@/services/config/ConfigSyncManager';
import { serveCloudBackend } from './fakeCloudBackend';
import { CURRENT_RETRIEVAL_VALUE, RETIRED_RETRIEVAL_VALUE } from './retiredRetrievalValue';

vi.mock('@/lib/deploy-mode', () => ({
  isLocalMode: () => false,
  getApiBaseUrl: () => 'http://test.local',
}));
vi.mock('@/lib/backend-health', () => ({
  ensureLocalBackendReady: vi.fn(),
}));
vi.mock('@/lib/platform-readiness', () => ({
  ensurePlatformReadiness: vi.fn(),
}));
vi.mock('@/lib/guest', () => ({
  getAuthToken: () => 'test-token',
}));

describe('ConfigSyncManager: normalizing a key that lands after startup (cloud mode)', () => {
  beforeEach(() => {
    resetConfigSyncManager();
    localStorage.clear();
  });

  afterEach(() => {
    resetConfigSyncManager();
    localStorage.clear();
    Reflect.deleteProperty(navigator, 'locks');
    vi.restoreAllMocks();
  });

  it('re-saves the retrieval value without the retired fields once the background load delivers it', async () => {
    const writes = serveCloudBackend({ rows: { retrieval: { value: RETIRED_RETRIEVAL_VALUE, version: '1000_3' } } });
    const manager = getConfigSyncManager();

    await manager.initialize();
    await vi.waitFor(() => expect(manager.get('retrieval')).toEqual(CURRENT_RETRIEVAL_VALUE));
    await manager.forceSync();

    expect(writes.flatMap((write) => write.changes)).toEqual([
      expect.objectContaining({ key: 'retrieval', value: CURRENT_RETRIEVAL_VALUE, expectedVersion: '1000_3' }),
    ]);
  });

  it('writes nothing for a retrieval value that has no retired field', async () => {
    const writes = serveCloudBackend({ rows: { retrieval: { value: CURRENT_RETRIEVAL_VALUE, version: '1000_3' } } });
    const manager = getConfigSyncManager();

    await manager.initialize();
    await vi.waitFor(() => expect(manager.get('retrieval')).toEqual(CURRENT_RETRIEVAL_VALUE));
    await manager.forceSync();

    expect(writes).toEqual([]);
  });

  it('lands the value as stored, and says so, when the browser refuses the migration lock', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    Object.defineProperty(navigator, 'locks', {
      configurable: true,
      value: { request: vi.fn().mockRejectedValue(new Error('lock refused')) },
    });
    const writes = serveCloudBackend({ rows: { retrieval: { value: RETIRED_RETRIEVAL_VALUE, version: '1000_3' } } });
    const manager = getConfigSyncManager();

    await manager.initialize();

    await vi.waitFor(() =>
      expect(warn).toHaveBeenCalledWith('[ConfigSync] Normalizing late-arriving keys failed:', expect.any(Error)),
    );
    expect(manager.get('retrieval')).toEqual(RETIRED_RETRIEVAL_VALUE);
    await manager.forceSync();
    expect(writes).toEqual([]);
  });
});
