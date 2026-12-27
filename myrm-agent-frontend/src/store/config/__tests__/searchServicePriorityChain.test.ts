/**
 * The search priority chain: at most one enabled configuration holds each priority, and the lowest priority leads.
 */

import { describe, expect, it } from 'vitest';
import {
  addSearchServiceConfig,
  enableSearchServiceConfig,
  getActiveSearchServiceConfig,
  getSearchServiceDisplayName,
  migrateSearchConfigItem,
  normalizeSearchServiceConfigs,
  removeSearchServiceConfig,
  suggestNextPriority,
  updateSearchServiceConfig,
} from '@/store/config/searchService';
import type { SearchServiceConfigItem } from '@/store/config/types';

const config = (
  id: string,
  priority: number,
  enabled: boolean,
  overrides: Partial<SearchServiceConfigItem> = {},
): SearchServiceConfigItem => ({ id, enabled, priority, search_service: 'tavily', createdAt: 1, ...overrides });

const enabledIds = (configs: SearchServiceConfigItem[]) => configs.filter((c) => c.enabled).map((c) => c.id);

describe('display names', () => {
  it('names Keenable from the fallback table and falls back to the raw slug for an unknown provider', () => {
    expect(getSearchServiceDisplayName('keenable')).toBe('Keenable');
    expect(getSearchServiceDisplayName('unknown_provider')).toBe('unknown_provider');
  });
});

describe('legacy configurations', () => {
  it.each([
    ['a fallback', 2, 'fallback'],
    ['a primary', 1, 'primary'],
    ['no role', 1, undefined],
  ] as const)('migrates %s without a priority to priority %i', (_label, expected, role) => {
    expect(migrateSearchConfigItem({ ...config('a', 0, true), role }).priority).toBe(expected);
  });

  it('keeps a valid priority and drops the legacy role', () => {
    const migrated = migrateSearchConfigItem({ ...config('a', 3, true), role: 'fallback' });

    expect(migrated.priority).toBe(3);
    expect(migrated).not.toHaveProperty('role');
  });

  it('gives every configuration its own priority, moving a repeated or invalid one to the next free slot', () => {
    const normalized = normalizeSearchServiceConfigs([
      config('a', 1, true),
      config('b', 1, true),
      config('c', 9, false),
      config('d', 2.5, false),
    ]);

    expect(normalized.map((c) => c.priority)).toEqual([1, 2, 3, 4]);
  });

  it('keeps the last slot for what no longer fits', () => {
    const normalized = normalizeSearchServiceConfigs(Array.from({ length: 6 }, (_, i) => config(`c${i}`, 1, false)));

    expect(normalized.map((c) => c.priority)).toEqual([1, 2, 3, 4, 5, 5]);
  });
});

describe('enabling a configuration', () => {
  const chain = [config('a', 1, true), config('b', 1, false), config('c', 2, true)];

  it('switches off the configuration that held its priority and leaves the others alone', () => {
    expect(enabledIds(enableSearchServiceConfig(chain, 'b'))).toEqual(['b', 'c']);
  });

  it('returns the same list for an unknown id', () => {
    expect(enableSearchServiceConfig(chain, 'zzz')).toBe(chain);
  });
});

describe('adding a configuration', () => {
  it('an enabled one takes its priority from the enabled configuration that held it', () => {
    const next = addSearchServiceConfig([config('a', 1, true), config('c', 2, true)], config('n', 1, true));

    expect(enabledIds(next)).toEqual(['c', 'n']);
  });

  it('a disabled one displaces nobody', () => {
    const next = addSearchServiceConfig([config('a', 1, true)], config('n', 1, false));

    expect(enabledIds(next)).toEqual(['a']);
    expect(next).toHaveLength(2);
  });

  it('puts an out-of-range priority back to the first', () => {
    expect(addSearchServiceConfig([], config('n', 9, false))[0].priority).toBe(1);
  });
});

describe('updating a configuration', () => {
  const chain = [config('a', 1, true), config('b', 2, false), config('c', 3, true)];

  it('returns the same list for an unknown id', () => {
    expect(updateSearchServiceConfig(chain, 'zzz', { name: 'x' })).toBe(chain);
  });

  it('enabling it, or moving an enabled one onto a priority, displaces the holder of that priority', () => {
    expect(enabledIds(updateSearchServiceConfig(chain, 'b', { enabled: true, priority: 1 }))).toEqual(['b', 'c']);
    expect(enabledIds(updateSearchServiceConfig(chain, 'c', { priority: 1 }))).toEqual(['c']);
  });

  it('editing a disabled one displaces nobody, though it sits on a taken priority', () => {
    const next = updateSearchServiceConfig(chain, 'b', { name: 'Renamed', priority: 1 });

    expect(enabledIds(next)).toEqual(['a', 'c']);
    expect(next.find((c) => c.id === 'b')).toMatchObject({ name: 'Renamed', priority: 1, enabled: false });
  });

  it('puts an out-of-range priority back to the first', () => {
    expect(updateSearchServiceConfig(chain, 'b', { priority: 0 }).find((c) => c.id === 'b')?.priority).toBe(1);
  });
});

describe('removing a configuration', () => {
  it('drops only that one', () => {
    const remaining = removeSearchServiceConfig([config('a', 1, true), config('b', 2, true)], 'a');

    expect(remaining.map((c) => c.id)).toEqual(['b']);
  });
});

describe('the chain head and the next free priority', () => {
  it('proposes the first priority no enabled configuration holds, ignoring disabled ones', () => {
    expect(suggestNextPriority([])).toBe(1);
    expect(suggestNextPriority([config('a', 1, true), config('b', 2, false), config('c', 3, true)])).toBe(2);
  });

  it('proposes the last priority once every one is taken', () => {
    expect(suggestNextPriority([1, 2, 3, 4, 5].map((p) => config(`c${p}`, p, true)))).toBe(5);
  });

  it('has no head while nothing is enabled', () => {
    expect(getActiveSearchServiceConfig([config('a', 1, false)])).toBeNull();
  });

  it('leads with the lowest priority whatever order the list is in, filling the gaps with null', () => {
    const head = getActiveSearchServiceConfig([
      config('a', 2, true, { search_service: 'perplexity', api_key: 'k2' }),
      config('b', 1, true, { search_service: 'brave', api_key: 'k1', api_base: 'https://b', extra_params: { x: 1 } }),
      config('c', 1, false, { search_service: 'serper' }),
    ]);

    expect(head).toEqual({ search_service: 'brave', api_key: 'k1', api_base: 'https://b', extra_params: { x: 1 } });
    expect(getActiveSearchServiceConfig([config('a', 1, true, { search_service: 'searxng' })])).toEqual({
      search_service: 'searxng',
      api_key: null,
      api_base: null,
      extra_params: null,
    });
  });
});
