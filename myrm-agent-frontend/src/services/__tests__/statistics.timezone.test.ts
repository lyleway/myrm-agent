import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getDailyJournal,
  getDailyUsage,
  getDailyWrap,
  getGlobalActivityPatterns,
  getGrowthDashboard,
  getUserTimezone,
  regenerateDailyWrap,
} from '@/services/statistics';

const apiRequestMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

function stubBrowserTimezone(timeZone: string | undefined): void {
  vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(
    () => ({ resolvedOptions: () => ({ timeZone }) }) as unknown as Intl.DateTimeFormat,
  );
}

function lastRequestedPath(): string {
  return String(apiRequestMock.mock.lastCall?.[0]);
}

describe('statistics requests name the timezone the server buckets by', () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockResolvedValue({});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('sends the timezone the caller passes', async () => {
    await getGlobalActivityPatterns(30, 'Asia/Shanghai');

    expect(lastRequestedPath()).toBe('/statistics/activity?time_range_days=30&timezone=Asia%2FShanghai');
  });

  it('falls back to the browser timezone when the caller passes none or an empty one', async () => {
    stubBrowserTimezone('America/Los_Angeles');

    await getGlobalActivityPatterns();
    expect(lastRequestedPath()).toBe('/statistics/activity?timezone=America%2FLos_Angeles');

    await getGlobalActivityPatterns(7, '');
    expect(lastRequestedPath()).toBe('/statistics/activity?time_range_days=7&timezone=America%2FLos_Angeles');
  });

  it('falls back to UTC when the browser cannot name a timezone', async () => {
    stubBrowserTimezone(undefined);

    await getGlobalActivityPatterns(90);

    expect(lastRequestedPath()).toBe('/statistics/activity?time_range_days=90&timezone=UTC');
  });

  it('falls back to UTC when reading the browser timezone throws', () => {
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(() => {
      throw new RangeError('Intl is unavailable');
    });

    expect(getUserTimezone()).toBe('UTC');
  });

  it('applies the same browser fallback to the daily usage request', async () => {
    stubBrowserTimezone('Asia/Tokyo');

    await getDailyUsage(14);

    expect(lastRequestedPath()).toBe('/statistics/usage/daily?days=14&timezone=Asia%2FTokyo');
  });

  it('applies the same browser fallback to the growth dashboard request', async () => {
    stubBrowserTimezone('Europe/Berlin');

    await getGrowthDashboard(56);

    expect(lastRequestedPath()).toBe('/statistics/growth-dashboard?days=56&timezone=Europe%2FBerlin');
  });

  it('sends the timezone the caller passes on the daily usage and growth dashboard requests', async () => {
    await getDailyUsage(7, 'Asia/Shanghai');
    expect(lastRequestedPath()).toBe('/statistics/usage/daily?days=7&timezone=Asia%2FShanghai');

    await getGrowthDashboard(84, 'Asia/Shanghai');
    expect(lastRequestedPath()).toBe('/statistics/growth-dashboard?days=84&timezone=Asia%2FShanghai');
  });

  it('applies the same browser fallback to the daily journal request, with or without an agent filter', async () => {
    stubBrowserTimezone('Asia/Tokyo');

    await getDailyJournal('2026-12-06');
    expect(lastRequestedPath()).toBe('/statistics/daily-journal?date=2026-12-06&timezone=Asia%2FTokyo');

    await getDailyJournal('2026-12-06', 'agent-1');
    expect(lastRequestedPath()).toBe(
      '/statistics/daily-journal?date=2026-12-06&timezone=Asia%2FTokyo&agent_id=agent-1',
    );
  });

  it('falls back to UTC on the daily journal request when the browser cannot name a timezone', async () => {
    stubBrowserTimezone(undefined);

    await getDailyJournal('2026-12-06');

    expect(lastRequestedPath()).toBe('/statistics/daily-journal?date=2026-12-06&timezone=UTC');
  });

  it('applies the same browser fallback to the daily wrap request and to its regeneration', async () => {
    stubBrowserTimezone('Asia/Tokyo');

    await getDailyWrap('2026-12-06');
    expect(lastRequestedPath()).toBe('/statistics/daily-wrap?date=2026-12-06&timezone=Asia%2FTokyo');

    await regenerateDailyWrap('2026-12-06');
    expect(lastRequestedPath()).toBe('/statistics/daily-wrap/regenerate?date=2026-12-06&timezone=Asia%2FTokyo');
    expect(apiRequestMock.mock.lastCall?.[1]).toEqual({ method: 'POST' });
  });

  it('falls back to UTC on the daily wrap requests when the browser cannot name a timezone', async () => {
    stubBrowserTimezone(undefined);

    await getDailyWrap('2026-12-06');
    expect(lastRequestedPath()).toBe('/statistics/daily-wrap?date=2026-12-06&timezone=UTC');

    await regenerateDailyWrap('2026-12-06');
    expect(lastRequestedPath()).toBe('/statistics/daily-wrap/regenerate?date=2026-12-06&timezone=UTC');
  });
});
