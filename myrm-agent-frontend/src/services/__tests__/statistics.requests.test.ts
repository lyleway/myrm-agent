import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  archiveTimelineSkill,
  deleteTimelineMemory,
  getAgentUsage,
  getDailyWrap,
  getLearningLoopStatus,
  getLearningTimeline,
  getModelSessions,
  getPromptCacheRadar,
  getSessionAnalytics,
  getSessionExecutionTrace,
  getSessionUsage,
  getToolStability,
  getTopSessions,
  getUsageStatistics,
  regenerateDailyWrap,
  searchSessionTraces,
  updateTimelineMemory,
} from '@/services/statistics';

const apiRequestMock = vi.fn();

vi.mock('@/lib/api', () => ({
  apiRequest: (...args: unknown[]) => apiRequestMock(...args),
}));

function lastRequest(): { path: string; options: unknown } {
  const [path, options] = apiRequestMock.mock.lastCall ?? [];
  return { path: String(path), options };
}

const GET_REQUESTS: ReadonlyArray<readonly [string, () => Promise<unknown>, string]> = [
  ['usage without a range', () => getUsageStatistics(), '/statistics/usage'],
  ['usage from a start day', () => getUsageStatistics('2026-12-01'), '/statistics/usage?start=2026-12-01'],
  ['usage up to an end day', () => getUsageStatistics(undefined, '2026-12-07'), '/statistics/usage?end=2026-12-07'],
  [
    'usage in a range',
    () => getUsageStatistics('2026-12-01', '2026-12-07'),
    '/statistics/usage?start=2026-12-01&end=2026-12-07',
  ],
  ['session usage, default limit', () => getSessionUsage(), '/statistics/usage/sessions?limit=20'],
  ['session usage, given limit', () => getSessionUsage(5), '/statistics/usage/sessions?limit=5'],
  ['tool stability, all tools', () => getToolStability(), '/statistics/tool-stability?time_range_days=30'],
  [
    'tool stability, one tool',
    () => getToolStability('web_search', 7),
    '/statistics/tool-stability?tool_name=web_search&time_range_days=7',
  ],
  ['top sessions, defaults', () => getTopSessions(), '/statistics/top-sessions?metric=duration&limit=10'],
  [
    'top sessions, windowed',
    () => getTopSessions('tokens', 5, 14),
    '/statistics/top-sessions?metric=tokens&limit=5&time_range_days=14',
  ],
  ['prompt cache radar, default window', () => getPromptCacheRadar(), '/statistics/traces/prompt-cache-radar?days=7'],
  ['prompt cache radar, given window', () => getPromptCacheRadar(30), '/statistics/traces/prompt-cache-radar?days=30'],
  ['trace search, defaults', () => searchSessionTraces(), '/statistics/traces/search?query=&limit=20'],
  [
    'trace search, escaped query',
    () => searchSessionTraces('a&b c', 5),
    '/statistics/traces/search?query=a%26b%20c&limit=5',
  ],
  [
    'model sessions, escaped model',
    () => getModelSessions('openai/gpt-4o mini', 14),
    '/statistics/usage/model-sessions?model=openai%2Fgpt-4o%20mini&days=14',
  ],
  ['model sessions, default window', () => getModelSessions('m'), '/statistics/usage/model-sessions?model=m&days=30'],
  ['agent usage, default window', () => getAgentUsage(), '/statistics/usage/by-agent?days=7'],
  ['agent usage, given window', () => getAgentUsage(30), '/statistics/usage/by-agent?days=30'],
  ['daily wrap', () => getDailyWrap('2026-12-06'), '/statistics/daily-wrap?date=2026-12-06'],
  ['learning loop status, default window', () => getLearningLoopStatus(), '/statistics/learning-loop/status?days=30'],
  ['learning loop status, given window', () => getLearningLoopStatus(7), '/statistics/learning-loop/status?days=7'],
  ['learning timeline, no filters', () => getLearningTimeline(), '/statistics/learning-timeline'],
  [
    'learning timeline, every filter',
    () =>
      getLearningTimeline({ days: 14, agent_id: 'agent-1', kind_filter: 'skill_evolution', limit: 50, cursor: 'c1' }),
    '/statistics/learning-timeline?days=14&agent_id=agent-1&kind_filter=skill_evolution&limit=50&cursor=c1',
  ],
];

describe('statistics reads carry the filters the server reads', () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockResolvedValue({});
  });

  it.each(GET_REQUESTS)('%s', async (_name, call, expectedPath) => {
    await call();

    expect(lastRequest()).toEqual({ path: expectedPath, options: undefined });
  });

  it('reads an execution trace, staying silent only when asked to', async () => {
    await getSessionExecutionTrace('chat-1');
    expect(lastRequest()).toEqual({ path: '/statistics/session/chat-1/trace', options: { silent: undefined } });

    await getSessionExecutionTrace('chat-1', { silent: true });
    expect(lastRequest()).toEqual({ path: '/statistics/session/chat-1/trace', options: { silent: true } });
  });
});

describe('statistics writes name the method, the escaped target and the body', () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
    apiRequestMock.mockResolvedValue({});
  });

  it('regenerates a daily wrap with POST', async () => {
    await regenerateDailyWrap('2026-12-06');

    expect(lastRequest()).toEqual({
      path: '/statistics/daily-wrap/regenerate?date=2026-12-06',
      options: { method: 'POST' },
    });
  });

  it('updates a timeline memory with PUT and a JSON body', async () => {
    await updateTimelineMemory('procedural memory', 'm/1', { content: 'new text', tags: ['a'] });

    expect(lastRequest()).toEqual({
      path: '/statistics/learning-timeline/memory/procedural%20memory/m%2F1',
      options: { method: 'PUT', body: JSON.stringify({ content: 'new text', tags: ['a'] }) },
    });
  });

  it('deletes a timeline memory with DELETE, naming its type in the query', async () => {
    await deleteTimelineMemory('m/1', 'procedural memory');

    expect(lastRequest()).toEqual({
      path: '/statistics/learning-timeline/memory/m%2F1?memory_type=procedural%20memory',
      options: { method: 'DELETE' },
    });
  });

  it('archives a timeline skill with POST and restores it when asked to be active', async () => {
    await archiveTimelineSkill('my skill');
    expect(lastRequest()).toEqual({
      path: '/statistics/learning-timeline/skill/my%20skill/archive?active=false',
      options: { method: 'POST' },
    });

    await archiveTimelineSkill('my skill', true);
    expect(lastRequest().path).toBe('/statistics/learning-timeline/skill/my%20skill/archive?active=true');
  });
});

describe('session analytics are cached for thirty seconds', () => {
  // The cache is module state, so every test reads its own session ids.
  beforeEach(() => {
    apiRequestMock.mockReset();
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-06T00:00:00Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('serves a repeat read inside the window from the cache and refetches once it has elapsed', async () => {
    const first = { generation: 1 };
    const second = { generation: 2 };
    apiRequestMock.mockResolvedValueOnce(first).mockResolvedValueOnce(second);

    expect(await getSessionAnalytics('cache-window')).toBe(first);
    expect(lastRequest().path).toBe('/statistics/session/cache-window');

    vi.advanceTimersByTime(29_999);
    expect(await getSessionAnalytics('cache-window')).toBe(first);
    expect(apiRequestMock).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(1);
    expect(await getSessionAnalytics('cache-window')).toBe(second);
    expect(apiRequestMock).toHaveBeenCalledTimes(2);
  });

  it('refetches on forceRefresh and keeps the fresh result for the next read', async () => {
    const stale = { generation: 1 };
    const fresh = { generation: 2 };
    apiRequestMock.mockResolvedValueOnce(stale).mockResolvedValueOnce(fresh);

    await getSessionAnalytics('cache-force');
    expect(await getSessionAnalytics('cache-force', true)).toBe(fresh);
    expect(await getSessionAnalytics('cache-force')).toBe(fresh);
    expect(apiRequestMock).toHaveBeenCalledTimes(2);
  });

  it('keeps one cache entry per session', async () => {
    apiRequestMock.mockResolvedValueOnce({ id: 'one' }).mockResolvedValueOnce({ id: 'two' });

    expect(await getSessionAnalytics('cache-one')).toEqual({ id: 'one' });
    expect(await getSessionAnalytics('cache-two')).toEqual({ id: 'two' });
    expect(await getSessionAnalytics('cache-one')).toEqual({ id: 'one' });
    expect(apiRequestMock).toHaveBeenCalledTimes(2);
  });
});
