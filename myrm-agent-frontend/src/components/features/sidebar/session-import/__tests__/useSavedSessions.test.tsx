import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import { listAgentSessions } from '@/services/agentSessions';
import type { SavedSession, SavedSessionPage, SessionAgent } from '@/services/agentSessionTypes';
import { deferred } from '@/test-utils/deferred';

import { useSavedSessions } from '../useSavedSessions';

vi.mock('@/services/agentSessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/agentSessions')>()),
  listAgentSessions: vi.fn(),
}));

const CLAUDE: SessionAgent = { name: 'claude', backend: 'claude', needsFolder: false };
const CODEX: SessionAgent = { name: 'codex', backend: 'codex', needsFolder: false };
const GEMINI: SessionAgent = { name: 'gemini', backend: 'acp', needsFolder: true };

const session = (sessionId: string): SavedSession => ({
  sessionId,
  title: `Conversation ${sessionId}`,
  cwd: '/work/api',
  createdAt: 1_700_000_000,
  updatedAt: 1_700_000_100,
  chatId: null,
  taskId: null,
});

const page = (ids: string[], nextCursor: string | null = null): SavedSessionPage => ({
  sessions: ids.map(session),
  nextCursor,
});

const failure = (reason: string) => new ApiError('refused', 409, [{ field: 'reason', issue: reason }]);

const ids = (sessions: SavedSession[]) => sessions.map((entry) => entry.sessionId);

type Question = { agent: SessionAgent | null; folder: string | null };

function mountList(initial: Question) {
  return renderHook(({ agent, folder }: Question) => useSavedSessions(agent, folder), { initialProps: initial });
}

beforeEach(() => {
  vi.mocked(listAgentSessions).mockReset();
});

describe('the first page', () => {
  it('is read as soon as the question is complete, for an agent that needs no folder', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page(['a', 'b'], 'next'));

    const { result } = mountList({ agent: CLAUDE, folder: null });

    expect(result.current.status).toBe('loading');
    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(ids(result.current.sessions)).toEqual(['a', 'b']);
    expect(result.current.hasMore).toBe(true);
    expect(listAgentSessions).toHaveBeenCalledExactlyOnceWith({ agent: 'claude', folder: undefined });
  });

  it('does not name a folder to an agent that does not list by folder, even when one was chosen', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page(['a']));

    const { result } = mountList({ agent: CLAUDE, folder: '/work/api' });

    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(listAgentSessions).toHaveBeenCalledExactlyOnceWith({ agent: 'claude', folder: undefined });
  });

  it('waits for the folder an agent that lists by folder needs, then asks about it', async () => {
    vi.mocked(listAgentSessions).mockResolvedValue(page(['g1']));

    const { result, rerender } = mountList({ agent: GEMINI, folder: null });

    expect(result.current.status).toBe('idle');
    expect(listAgentSessions).not.toHaveBeenCalled();

    rerender({ agent: GEMINI, folder: '/work/api' });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(listAgentSessions).toHaveBeenCalledExactlyOnceWith({ agent: 'gemini', folder: '/work/api' });
  });

  it('asks nothing while there is no agent', () => {
    const { result } = mountList({ agent: null, folder: null });

    expect(result.current.status).toBe('idle');
    expect(result.current.sessions).toEqual([]);
    expect(listAgentSessions).not.toHaveBeenCalled();
  });

  it('says why it could not be read, and reads it again on request', async () => {
    vi.mocked(listAgentSessions)
      .mockRejectedValueOnce(failure('source_unavailable'))
      .mockResolvedValue(page(['a']));

    const { result } = mountList({ agent: CODEX, folder: null });

    await waitFor(() => expect(result.current.status).toBe('failed'));
    expect(result.current.failure).toBe('source_unavailable');
    expect(result.current.sessions).toEqual([]);

    act(() => result.current.reload());
    expect(result.current.status).toBe('loading');
    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(result.current.failure).toBeNull();
    expect(ids(result.current.sessions)).toEqual(['a']);
    expect(listAgentSessions).toHaveBeenCalledTimes(2);
  });

  it('calls a failure the server did not name a plain failure', async () => {
    vi.mocked(listAgentSessions).mockRejectedValue(new Error('offline'));

    const { result } = mountList({ agent: CODEX, folder: null });

    await waitFor(() => expect(result.current.status).toBe('failed'));
    expect(result.current.failure).toBe('failed');
  });
});

describe('the pages after it', () => {
  it('continues from the cursor of the page before and ends when there is no cursor', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['a', 'b'], 'c1'))
      .mockResolvedValueOnce(page(['c'], null));
    const { result } = mountList({ agent: CLAUDE, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    expect(result.current.loadingMore).toBe(true);
    await waitFor(() => expect(result.current.loadingMore).toBe(false));

    expect(ids(result.current.sessions)).toEqual(['a', 'b', 'c']);
    expect(result.current.hasMore).toBe(false);
    expect(listAgentSessions).toHaveBeenLastCalledWith({ agent: 'claude', folder: undefined, cursor: 'c1' });
  });

  it('shows a conversation the next page repeats once', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['a', 'b'], 'c1'))
      .mockResolvedValueOnce(page(['b', 'c']));
    const { result } = mountList({ agent: CLAUDE, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    await waitFor(() => expect(result.current.loadingMore).toBe(false));

    expect(ids(result.current.sessions)).toEqual(['a', 'b', 'c']);
  });

  it('asks for a page once while it is on its way, and not at all after the last', async () => {
    const next = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['a'], 'c1'))
      .mockReturnValueOnce(next.promise);
    const { result } = mountList({ agent: CLAUDE, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    act(() => result.current.loadMore());
    expect(listAgentSessions).toHaveBeenCalledTimes(2);

    await act(async () => next.resolve(page(['b'])));
    act(() => result.current.loadMore());
    expect(listAgentSessions).toHaveBeenCalledTimes(2);
  });

  it('keeps what was read when a later page fails, and tries that page again on request', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['a'], 'c1'))
      .mockRejectedValueOnce(failure('source_unavailable'))
      .mockResolvedValueOnce(page(['b']));
    const { result } = mountList({ agent: CLAUDE, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    await waitFor(() => expect(result.current.failure).toBe('source_unavailable'));
    expect(result.current.status).toBe('ready');
    expect(ids(result.current.sessions)).toEqual(['a']);
    expect(result.current.hasMore).toBe(true);
    expect(result.current.loadingMore).toBe(false);

    act(() => result.current.loadMore());
    expect(result.current.failure).toBeNull();
    await waitFor(() => expect(ids(result.current.sessions)).toEqual(['a', 'b']));
    expect(listAgentSessions).toHaveBeenLastCalledWith({ agent: 'claude', folder: undefined, cursor: 'c1' });
  });

  it('asks the agent that lists by folder about the same folder for every page', async () => {
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['g1'], 'c1'))
      .mockResolvedValueOnce(page(['g2']));
    const { result } = mountList({ agent: GEMINI, folder: '/work/api' });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    await waitFor(() => expect(result.current.loadingMore).toBe(false));

    expect(listAgentSessions).toHaveBeenLastCalledWith({ agent: 'gemini', folder: '/work/api', cursor: 'c1' });
  });
});

describe('an answer to a question the user has moved on from', () => {
  it('is dropped when another agent was chosen meanwhile', async () => {
    const slow = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockReturnValueOnce(slow.promise)
      .mockResolvedValueOnce(page(['codex-1']));
    const { result, rerender } = mountList({ agent: CLAUDE, folder: null });

    rerender({ agent: CODEX, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    await act(async () => slow.resolve(page(['claude-late'])));

    expect(ids(result.current.sessions)).toEqual(['codex-1']);
  });

  it('is dropped when another folder was chosen meanwhile', async () => {
    const slow = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockReturnValueOnce(slow.promise)
      .mockResolvedValueOnce(page(['in-b']));
    const { result, rerender } = mountList({ agent: GEMINI, folder: '/work/a' });

    rerender({ agent: GEMINI, folder: '/work/b' });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    await act(async () => slow.resolve(page(['in-a'])));

    expect(ids(result.current.sessions)).toEqual(['in-b']);
  });

  it('is dropped when the list was asked for again meanwhile', async () => {
    const slow = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockReturnValueOnce(slow.promise)
      .mockResolvedValueOnce(page(['fresh']));
    const { result } = mountList({ agent: CLAUDE, folder: null });

    act(() => result.current.reload());
    await waitFor(() => expect(result.current.status).toBe('ready'));
    await act(async () => slow.resolve(page(['stale'])));

    expect(ids(result.current.sessions)).toEqual(['fresh']);
  });

  it('shows nothing of the folder that was left while the next one is read', async () => {
    const next = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['in-a']))
      .mockReturnValueOnce(next.promise);
    const { result, rerender } = mountList({ agent: GEMINI, folder: '/work/a' });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    rerender({ agent: GEMINI, folder: '/work/b' });

    expect(result.current.status).toBe('loading');
    expect(result.current.sessions).toEqual([]);
    await act(async () => next.resolve(page(['in-b'])));
    expect(ids(result.current.sessions)).toEqual(['in-b']);
  });

  it('is dropped when it is a failure of the question left behind', async () => {
    const slow = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockReturnValueOnce(slow.promise)
      .mockResolvedValueOnce(page(['codex-1']));
    const { result, rerender } = mountList({ agent: CLAUDE, folder: null });

    rerender({ agent: CODEX, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    await act(async () => slow.reject(failure('source_unavailable')));

    expect(result.current.status).toBe('ready');
    expect(result.current.failure).toBeNull();
  });

  it('is dropped for a next page that arrives after another agent was chosen', async () => {
    const lateNext = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['claude-1'], 'c1'))
      .mockReturnValueOnce(lateNext.promise)
      .mockResolvedValueOnce(page(['codex-1']));
    const { result, rerender } = mountList({ agent: CLAUDE, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    rerender({ agent: CODEX, folder: null });
    await waitFor(() => expect(ids(result.current.sessions)).toEqual(['codex-1']));
    await act(async () => lateNext.resolve(page(['claude-2'])));

    expect(ids(result.current.sessions)).toEqual(['codex-1']);
    expect(result.current.hasMore).toBe(false);
  });

  it('is dropped for a next page that arrives after the list was read again', async () => {
    const latePage = deferred<SavedSessionPage>();
    vi.mocked(listAgentSessions)
      .mockResolvedValueOnce(page(['old-1'], 'c1'))
      .mockReturnValueOnce(latePage.promise)
      .mockResolvedValueOnce(page(['fresh-1']));
    const { result } = mountList({ agent: CLAUDE, folder: null });
    await waitFor(() => expect(result.current.status).toBe('ready'));

    act(() => result.current.loadMore());
    act(() => result.current.reload());
    await waitFor(() => expect(ids(result.current.sessions)).toEqual(['fresh-1']));
    await act(async () => latePage.resolve(page(['old-2'])));

    expect(ids(result.current.sessions)).toEqual(['fresh-1']);
    expect(result.current.hasMore).toBe(false);
  });

  it('shows nothing of an agent that was left while its answer is on the way', () => {
    vi.mocked(listAgentSessions).mockReturnValue(deferred<SavedSessionPage>().promise);
    const { result, rerender } = mountList({ agent: CLAUDE, folder: null });

    rerender({ agent: GEMINI, folder: null });

    expect(result.current.status).toBe('idle');
    expect(result.current.sessions).toEqual([]);
  });
});
