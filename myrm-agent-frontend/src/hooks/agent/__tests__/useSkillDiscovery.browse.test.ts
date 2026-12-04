/** @vitest-environment jsdom */

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DiscoverySearchResponse, DiscoverySearchResult } from '@/services/skill';
import { useSkillDiscovery } from '../useSkillDiscovery';

const searchMock = vi.hoisted(() => vi.fn());
const listRecommendedMock = vi.hoisted(() => vi.fn());
const uninstallMock = vi.hoisted(() => vi.fn());
const { stableT } = vi.hoisted(() => ({ stableT: (key: string) => key }));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/services/skill', () => ({
  searchDiscoverySkills: searchMock,
  listRecommendedSkills: listRecommendedMock,
  previewDiscoverySkill: vi.fn(),
  installDiscoverySkill: vi.fn(),
  updateDiscoverySkill: vi.fn(),
  uninstallDiscoverySkill: uninstallMock,
}));

function entry(overrides: Partial<DiscoverySearchResult>): DiscoverySearchResult {
  return {
    id: 'skill',
    name: 'Skill',
    description: '',
    source: 'github',
    author: '',
    install_url: 'https://example.com/skill',
    install_method: 'git',
    version: '',
    stars: 0,
    downloads: 0,
    tags: [],
    readme_url: null,
    subdirectory: null,
    installed_version: null,
    installed_skill_id: null,
    upgrade_available: false,
    ...overrides,
  };
}

function response(results: DiscoverySearchResult[]): DiscoverySearchResponse {
  return { results, total: results.length, query: '' };
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

const SHELF = [entry({ id: 'emil', name: 'Emil', source: 'recommended', license: 'MIT' })];
const FOUND = [entry({ id: 'found', name: 'Found', source: 'clawhub' })];

describe('useSkillDiscovery.browse', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    searchMock.mockResolvedValue(response(FOUND));
    listRecommendedMock.mockResolvedValue(response(SHELF));
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads the recommended shelf into the results', async () => {
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await result.current.browse();
    });

    expect(result.current.results).toEqual(SHELF);
    expect(result.current.showingRecommended).toBe(true);
    expect(result.current.isSearching).toBe(false);
    expect(result.current.searchError).toBeNull();
  });

  it('does not call the shelf an answer when it is empty', async () => {
    listRecommendedMock.mockResolvedValue(response([]));
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await result.current.browse();
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.showingRecommended).toBe(false);
  });

  it('drops the shelf as soon as a search starts, then shows the search results', async () => {
    const answer = deferred<DiscoverySearchResponse>();
    searchMock.mockReturnValueOnce(answer.promise);
    const { result } = renderHook(() => useSkillDiscovery());
    await act(async () => {
      await result.current.browse();
    });

    let searching: Promise<void> = Promise.resolve();
    act(() => {
      searching = result.current.search('design');
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.showingRecommended).toBe(false);
    expect(result.current.isSearching).toBe(true);

    await act(async () => {
      answer.resolve(response(FOUND));
      await searching;
    });

    expect(result.current.results).toEqual(FOUND);
    expect(result.current.showingRecommended).toBe(false);
    expect(result.current.isSearching).toBe(false);
  });

  it('keeps the newest answer when an older request finishes late', async () => {
    const shelf = deferred<DiscoverySearchResponse>();
    listRecommendedMock.mockReturnValueOnce(shelf.promise);
    const { result } = renderHook(() => useSkillDiscovery());

    let browsing: Promise<void> = Promise.resolve();
    act(() => {
      browsing = result.current.browse();
    });
    await act(async () => {
      await result.current.search('design');
    });
    await act(async () => {
      shelf.resolve(response(SHELF));
      await browsing;
    });

    expect(result.current.results).toEqual(FOUND);
    expect(result.current.showingRecommended).toBe(false);
    expect(result.current.isSearching).toBe(false);
  });

  it('keeps a late search answer away from a shelf the user went back to', async () => {
    const answer = deferred<DiscoverySearchResponse>();
    searchMock.mockReturnValueOnce(answer.promise);
    const { result } = renderHook(() => useSkillDiscovery());

    let searching: Promise<void> = Promise.resolve();
    act(() => {
      searching = result.current.search('design');
    });
    await act(async () => {
      await result.current.browse();
    });
    await act(async () => {
      answer.resolve(response(FOUND));
      await searching;
    });

    expect(result.current.results).toEqual(SHELF);
    expect(result.current.showingRecommended).toBe(true);
  });

  it('does not bring cleared results back when a request answers afterwards', async () => {
    const shelf = deferred<DiscoverySearchResponse>();
    listRecommendedMock.mockReturnValueOnce(shelf.promise);
    const { result } = renderHook(() => useSkillDiscovery());

    let browsing: Promise<void> = Promise.resolve();
    act(() => {
      browsing = result.current.browse();
    });
    act(() => {
      result.current.clearResults();
    });
    await act(async () => {
      shelf.resolve(response(SHELF));
      await browsing;
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.showingRecommended).toBe(false);
    expect(result.current.isSearching).toBe(false);
  });

  it('stays quiet when the shelf cannot be loaded so search keeps working', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    listRecommendedMock.mockRejectedValue(new Error('shelf down'));
    const { result } = renderHook(() => useSkillDiscovery());

    await act(async () => {
      await result.current.browse();
    });

    expect(result.current.results).toEqual([]);
    expect(result.current.showingRecommended).toBe(false);
    expect(result.current.searchError).toBeNull();
    expect(result.current.isSearching).toBe(false);
    expect(logged).toHaveBeenCalledTimes(1);

    await act(async () => {
      await result.current.search('design');
    });
    expect(result.current.results).toEqual(FOUND);
  });

  it('keeps an uninstalled shelf entry listed so it can be installed again', async () => {
    const installed = entry({
      id: 'emil',
      source: 'recommended',
      installed_version: '1.0.0',
      installed_skill_id: 'local::emil',
    });
    listRecommendedMock.mockResolvedValue(response([installed]));
    uninstallMock.mockResolvedValue({ success: true, skill_id: 'local::emil', skill_name: 'Emil', version: '1.0.0' });
    const { result } = renderHook(() => useSkillDiscovery());
    await act(async () => {
      await result.current.browse();
    });

    await act(async () => {
      await result.current.uninstall('local::emil');
    });

    expect(result.current.results).toHaveLength(1);
    expect(result.current.results[0]).toMatchObject({
      id: 'emil',
      installed_version: null,
      installed_skill_id: null,
    });
  });

  it('removes an uninstalled search result from the list', async () => {
    const installed = entry({ id: 'found', installed_version: '1.0.0', installed_skill_id: 'local::found' });
    searchMock.mockResolvedValue(response([installed]));
    uninstallMock.mockResolvedValue({ success: true, skill_id: 'local::found', skill_name: 'Found', version: '1.0.0' });
    const { result } = renderHook(() => useSkillDiscovery());
    await act(async () => {
      await result.current.search('found');
    });

    await act(async () => {
      await result.current.uninstall('local::found');
    });

    expect(result.current.results).toEqual([]);
  });
});
