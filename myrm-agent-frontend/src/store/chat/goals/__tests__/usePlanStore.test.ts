import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferred } from '@/test-utils/deferred';
import { expectDefined } from '@/test-utils/expectDefined';
import { usePlanStore } from '../usePlanStore';

vi.mock('@/lib/api', () => ({
  fetchWithTimeout: vi.fn(),
}));

function makePlan(statuses: Array<'pending' | 'in_progress' | 'completed' | 'skipped'> = ['pending']) {
  return {
    goal: 'Test goal',
    reasoning: '',
    steps: statuses.map((status, i) => ({
      step_id: `step_${i}`,
      description: `Step ${i}`,
      expected_output: '',
      status,
      dependencies: [],
    })),
  };
}

describe('usePlanStore', () => {
  beforeEach(() => {
    usePlanStore.setState({ plan: null, isLoading: false });
  });

  describe('clearPlan', () => {
    it('sets plan to null', () => {
      usePlanStore.setState({ plan: makePlan() });
      expect(usePlanStore.getState().plan).not.toBeNull();

      usePlanStore.getState().clearPlan();
      expect(usePlanStore.getState().plan).toBeNull();
    });

    it('is no-op when plan is already null', () => {
      usePlanStore.getState().clearPlan();
      expect(usePlanStore.getState().plan).toBeNull();
    });
  });

  describe('fetchPlan', () => {
    let fetchMock: ReturnType<typeof vi.fn>;

    beforeEach(async () => {
      const api = await import('@/lib/api');
      fetchMock = api.fetchWithTimeout as ReturnType<typeof vi.fn>;
      fetchMock.mockReset();
    });

    afterEach(() => {
      vi.restoreAllMocks();
    });

    it('updates plan on successful fetch', async () => {
      const plan = makePlan(['pending']);
      fetchMock.mockResolvedValueOnce({
        ok: true,
        json: async () => ({ plan }),
      });

      await usePlanStore.getState().fetchPlan('chat-1');
      expect(usePlanStore.getState().plan).toEqual(plan);
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('discards stale response when newer fetch is issued', async () => {
      const stalePlan = makePlan(['pending']);
      const freshPlan = makePlan(['in_progress']);

      let resolveStale: ((v: unknown) => void) | undefined;
      const stalePromise = new Promise((r) => {
        resolveStale = r;
      });

      fetchMock
        .mockReturnValueOnce(stalePromise)
        .mockResolvedValueOnce({ ok: true, json: async () => ({ plan: freshPlan }) });

      const staleCall = usePlanStore.getState().fetchPlan('chat-1');
      const freshCall = usePlanStore.getState().fetchPlan('chat-2');

      await freshCall;
      expect(usePlanStore.getState().plan).toEqual(freshPlan);

      expectDefined(resolveStale, 'resolveStale');
      resolveStale({ ok: true, json: async () => ({ plan: stalePlan }) });
      await staleCall;

      expect(usePlanStore.getState().plan).toEqual(freshPlan);
    });

    it('discards a reply that arrives after the plan was cleared', async () => {
      let resolveReply: ((v: unknown) => void) | undefined;
      fetchMock.mockReturnValueOnce(
        new Promise((r) => {
          resolveReply = r;
        }),
      );

      const fetching = usePlanStore.getState().fetchPlan('chat-1');
      expect(usePlanStore.getState().isLoading).toBe(true);
      usePlanStore.getState().clearPlan();

      expectDefined(resolveReply, 'resolveReply');
      resolveReply({ ok: true, json: async () => ({ plan: makePlan(['in_progress']) }) });
      await fetching;

      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('discards a reply whose body is still being read when a newer fetch has written', async () => {
      const staleBody = deferred<unknown>();
      const readStaleBody = vi.fn(() => staleBody.promise);
      const freshPlan = makePlan(['in_progress']);
      fetchMock
        .mockResolvedValueOnce({ ok: true, json: readStaleBody })
        .mockResolvedValueOnce({ ok: true, json: async () => ({ plan: freshPlan }) });

      const staleCall = usePlanStore.getState().fetchPlan('chat-1');
      await vi.waitFor(() => expect(readStaleBody).toHaveBeenCalledTimes(1));
      await usePlanStore.getState().fetchPlan('chat-1');
      expect(usePlanStore.getState().plan).toEqual(freshPlan);

      staleBody.resolve({ plan: makePlan(['pending']) });
      await staleCall;

      expect(usePlanStore.getState().plan).toEqual(freshPlan);
    });

    it('discards a reply whose body finishes after the plan was cleared', async () => {
      const body = deferred<unknown>();
      const readBody = vi.fn(() => body.promise);
      fetchMock.mockResolvedValueOnce({ ok: true, json: readBody });

      const fetching = usePlanStore.getState().fetchPlan('chat-1');
      await vi.waitFor(() => expect(readBody).toHaveBeenCalledTimes(1));
      usePlanStore.getState().clearPlan();

      body.resolve({ plan: makePlan(['in_progress']) });
      await fetching;

      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('ignores the failure of a reply that a newer fetch has already replaced', async () => {
      const staleBody = deferred<unknown>();
      const readStaleBody = vi.fn(() => staleBody.promise);
      const freshPlan = makePlan(['in_progress']);
      const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      fetchMock
        .mockResolvedValueOnce({ ok: true, json: readStaleBody })
        .mockResolvedValueOnce({ ok: true, json: async () => ({ plan: freshPlan }) });

      const staleCall = usePlanStore.getState().fetchPlan('chat-1');
      await vi.waitFor(() => expect(readStaleBody).toHaveBeenCalledTimes(1));
      await usePlanStore.getState().fetchPlan('chat-1');

      staleBody.reject(new Error('Body cut off'));
      await staleCall;

      expect(consoleSpy).not.toHaveBeenCalled();
      expect(usePlanStore.getState().plan).toEqual(freshPlan);
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('keeps the screen as is when the newest fetch fails while an older body is still being read', async () => {
      const olderBody = deferred<unknown>();
      const readOlderBody = vi.fn(() => olderBody.promise);
      const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      fetchMock
        .mockResolvedValueOnce({ ok: true, json: readOlderBody })
        .mockRejectedValueOnce(new Error('Network error'));

      const olderCall = usePlanStore.getState().fetchPlan('chat-1');
      await vi.waitFor(() => expect(readOlderBody).toHaveBeenCalledTimes(1));
      await usePlanStore.getState().fetchPlan('chat-1');
      expect(consoleSpy).toHaveBeenCalledWith('Failed to fetch goal progress:', expect.any(Error));
      expect(usePlanStore.getState().isLoading).toBe(false);

      olderBody.resolve({ plan: makePlan(['pending']) });
      await olderCall;

      expect(consoleSpy).toHaveBeenCalledTimes(1);
      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('does not update isLoading from stale call', async () => {
      let resolveStale: ((v: unknown) => void) | undefined;
      const stalePromise = new Promise((r) => {
        resolveStale = r;
      });

      fetchMock
        .mockReturnValueOnce(stalePromise)
        .mockResolvedValueOnce({ ok: true, json: async () => ({ plan: null }) });

      const staleCall = usePlanStore.getState().fetchPlan('chat-1');
      await usePlanStore.getState().fetchPlan('chat-2');

      expect(usePlanStore.getState().isLoading).toBe(false);

      expectDefined(resolveStale, 'resolveStale');
      resolveStale({ ok: true, json: async () => ({ plan: makePlan() }) });
      await staleCall;

      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('handles fetch error gracefully', async () => {
      fetchMock.mockRejectedValueOnce(new Error('Network error'));
      const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

      await usePlanStore.getState().fetchPlan('chat-1');

      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
      consoleSpy.mockRestore();
    });

    it('logs a reply whose body cannot be read and ends the loading state', async () => {
      const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      fetchMock.mockResolvedValueOnce({
        ok: true,
        json: () => Promise.reject(new Error('Unexpected end of JSON input')),
      });

      await usePlanStore.getState().fetchPlan('chat-1');

      expect(consoleSpy).toHaveBeenCalledWith('Failed to fetch goal progress:', expect.any(Error));
      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('handles non-200 response without crashing', async () => {
      fetchMock.mockResolvedValueOnce({ ok: false, status: 404 });

      await usePlanStore.getState().fetchPlan('chat-1');

      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('handles response with null plan field', async () => {
      fetchMock.mockResolvedValueOnce({
        ok: true,
        json: async () => ({ plan: null }),
      });

      await usePlanStore.getState().fetchPlan('chat-1');

      expect(usePlanStore.getState().plan).toBeNull();
      expect(usePlanStore.getState().isLoading).toBe(false);
    });

    it('shows the plan the server serves even when its revision is lower than the one on screen', async () => {
      // A rollback or a deleted plan file restarts the numbering, so a lower revision is then the newer truth.
      usePlanStore.setState({ plan: { ...makePlan(['in_progress']), revision: 5 } });
      const restarted = { ...makePlan(['pending']), revision: 1 };
      fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ plan: restarted }) });

      await usePlanStore.getState().fetchPlan('chat-1');

      expect(usePlanStore.getState().plan).toEqual(restarted);
    });
  });
});
