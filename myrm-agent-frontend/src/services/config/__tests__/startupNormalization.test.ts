import { describe, expect, it, vi } from 'vitest';
import { runStartupNormalization } from '@/services/config/startupNormalization';
import type { ConfigKey, ConfigRecord } from '@/services/config/types';
import { CURRENT_RETRIEVAL_VALUE, RETIRED_RETRIEVAL_VALUE } from './retiredRetrievalValue';

const rows = (values: Partial<Record<ConfigKey, unknown>>): Map<ConfigKey, ConfigRecord> =>
  new Map(
    Object.entries(values).map(([key, value]) => [
      key as ConfigKey,
      {
        key: key as ConfigKey,
        value: value as never,
        meta: { version: '1000_0', updatedAt: '2026-01-01T00:00:00.000Z', deviceId: 'dev' },
      },
    ]),
  );

describe('runStartupNormalization', () => {
  it('commits the normalized value of a cached row that still holds retired fields', async () => {
    const commitIfDirty = vi.fn().mockReturnValue(true);
    const stored = { retrieval: RETIRED_RETRIEVAL_VALUE };

    await runStartupNormalization(rows(stored), rows(stored), commitIfDirty, ['retrieval']);

    expect(commitIfDirty).toHaveBeenCalledTimes(1);
    expect(commitIfDirty).toHaveBeenCalledWith('retrieval', CURRENT_RETRIEVAL_VALUE);
  });

  it('commits a row the server has never held', async () => {
    const commitIfDirty = vi.fn().mockReturnValue(true);

    await runStartupNormalization(rows({ retrieval: CURRENT_RETRIEVAL_VALUE }), rows({}), commitIfDirty, ['retrieval']);

    expect(commitIfDirty).toHaveBeenCalledWith('retrieval', CURRENT_RETRIEVAL_VALUE);
  });

  it('commits nothing for a row that is already normalized', async () => {
    const commitIfDirty = vi.fn();
    const stored = { retrieval: CURRENT_RETRIEVAL_VALUE };

    await runStartupNormalization(rows(stored), rows(stored), commitIfDirty, ['retrieval']);

    expect(commitIfDirty).not.toHaveBeenCalled();
  });

  it('skips a key that has no cached row', async () => {
    const commitIfDirty = vi.fn();

    await runStartupNormalization(rows({}), rows({}), commitIfDirty, ['retrieval']);

    expect(commitIfDirty).not.toHaveBeenCalled();
  });

  it('leaves a row without a value alone when its key has no normalizer to supply one', async () => {
    const commitIfDirty = vi.fn();

    await runStartupNormalization(rows({ mcpServers: null }), rows({ mcpServers: { mcpConfigs: [] } }), commitIfDirty, [
      'mcpServers',
    ]);

    expect(commitIfDirty).not.toHaveBeenCalled();
  });

  it('does not rewrite a key without a normalizer while its value equals the base', async () => {
    const commitIfDirty = vi.fn();
    const stored = { mcpServers: { mcpConfigs: [] } };

    await runStartupNormalization(rows(stored), rows(stored), commitIfDirty, ['mcpServers']);

    expect(commitIfDirty).not.toHaveBeenCalled();
  });

  it('normalizes only the keys it was asked for', async () => {
    const commitIfDirty = vi.fn();
    const stored = { retrieval: RETIRED_RETRIEVAL_VALUE };

    await runStartupNormalization(rows(stored), rows(stored), commitIfDirty, ['providers']);

    expect(commitIfDirty).not.toHaveBeenCalled();
  });

  it('normalizes every startup key when none is named', async () => {
    const commitIfDirty = vi.fn().mockReturnValue(true);
    const stored = { retrieval: RETIRED_RETRIEVAL_VALUE };

    await runStartupNormalization(rows(stored), rows(stored), commitIfDirty);

    expect(commitIfDirty).toHaveBeenCalledWith('retrieval', CURRENT_RETRIEVAL_VALUE);
  });
});
