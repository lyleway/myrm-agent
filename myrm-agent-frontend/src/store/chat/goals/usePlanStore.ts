import { create } from 'zustand';
import { fetchWithTimeout } from '@/lib/api';

export type PlanStep = {
  step_id: string;
  description: string;
  expected_output: string;
  status: 'pending' | 'in_progress' | 'completed' | 'skipped' | 'blocked';
  dependencies: string[];
};

export type Plan = {
  goal: string;
  reasoning: string;
  /** Stamped by the server on every write. Never compared here: a rollback or a deleted plan file restarts it. */
  revision?: number;
  steps: PlanStep[];
  current_step_id?: string;
};

interface PlanStore {
  plan: Plan | null;
  isLoading: boolean;
  clearPlan: () => void;
  fetchPlan: (chatId: string) => Promise<void>;
}

// Orders the replies: only the newest request may write, so a slower older reply never overwrites a newer plan.
let _lastFetchId = 0;

export const usePlanStore = create<PlanStore>((set) => ({
  plan: null,
  isLoading: false,
  clearPlan: () => {
    // A reply still on its way belongs to a chat the user has left; it must not bring that plan back.
    _lastFetchId++;
    set({ plan: null, isLoading: false });
  },
  fetchPlan: async (chatId: string) => {
    const fetchId = ++_lastFetchId;
    set({ isLoading: true });
    try {
      const res = await fetchWithTimeout(`/goals/${chatId}/plan`);
      const data: { plan?: Plan | null } | undefined = res.ok ? await res.json() : undefined;
      // After the last await: a reply whose body is still being read must not write over a newer plan either.
      if (fetchId !== _lastFetchId) {
        return;
      }
      if (data !== undefined) {
        set({ plan: data.plan || null });
      }
    } catch (error) {
      if (fetchId !== _lastFetchId) {
        return;
      }
      console.error('Failed to fetch goal progress:', error);
    } finally {
      if (fetchId === _lastFetchId) {
        set({ isLoading: false });
      }
    }
  },
}));
