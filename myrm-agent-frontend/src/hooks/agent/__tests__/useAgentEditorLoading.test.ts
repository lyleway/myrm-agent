import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Agent } from '@/services/agent';
import { useAgentEditor } from '../useAgentEditor';
import { makeAgent } from './agentEditorFixtures';

const h = vi.hoisted(() => ({
  getAgent: vi.fn(),
  toast: vi.fn(),
  router: { replace: vi.fn(), push: vi.fn() },
  searchParams: new URLSearchParams(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => h.router,
  useSearchParams: () => h.searchParams,
}));
vi.mock('@/store/useAuthStore', () => ({ default: () => ({ user: { id: 'u1' }, isInitialized: true }) }));
vi.mock('@/store/useProviderStore', () => ({ default: { getState: () => ({ defaultModelConfig: null }) } }));
vi.mock('@/hooks/shared/useToast', () => ({ toast: h.toast }));
vi.mock('@/services/agentReadiness', () => ({ invalidateAgentReadiness: vi.fn(async () => {}) }));
vi.mock('@/services/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/agent')>()),
  getAgent: h.getAgent,
}));
vi.mock('../useAgentResources', () => ({
  useAgentResources: () => ({ enabledSkills: [], selectedSkillDetails: [], selectedMcpDetails: [], enabledMcps: [] }),
}));

const t = (key: string) => key;

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe('useAgentEditor loading and deep links', () => {
  beforeEach(() => {
    h.getAgent.mockReset();
    h.toast.mockClear();
    h.searchParams = new URLSearchParams();
  });

  describe('dialog deep link', () => {
    it('opens the dialog named by ?editType= on mount', () => {
      h.searchParams = new URLSearchParams('editType=mcp');
      const { result } = renderHook(() => useAgentEditor(null, true, t));

      expect(result.current.editDialogOpen).toBe(true);
      expect(result.current.editDialogType).toBe('mcp');
    });

    it('ignores an editType that names no dialog', () => {
      h.searchParams = new URLSearchParams('editType=unknown');
      const { result } = renderHook(() => useAgentEditor(null, true, t));

      expect(result.current.editDialogOpen).toBe(false);
      expect(result.current.editDialogType).toBe('skills');
    });

    it('stays closed after the user closes it and re-applies when the URL changes', () => {
      h.searchParams = new URLSearchParams('editType=skills');
      const view = renderHook(() => useAgentEditor(null, true, t));
      expect(view.result.current.editDialogOpen).toBe(true);

      act(() => view.result.current.setEditDialogOpen(false));
      view.rerender();
      expect(view.result.current.editDialogOpen).toBe(false);

      h.searchParams = new URLSearchParams('editType=instruction');
      view.rerender();
      expect(view.result.current.editDialogOpen).toBe(true);
      expect(view.result.current.editDialogType).toBe('instruction');
    });
  });

  describe('load lifecycle', () => {
    it('has nothing to load for a new agent or a missing id', async () => {
      const fresh = renderHook(() => useAgentEditor(null, true, t));
      const missing = renderHook(() => useAgentEditor(null, false, t));

      expect(fresh.result.current.loading).toBe(false);
      expect(missing.result.current.loading).toBe(false);
      await act(async () => {
        await fresh.result.current.reloadAgent();
        await missing.result.current.reloadAgent();
      });
      expect(h.getAgent).not.toHaveBeenCalled();
    });

    it('is loading from the render in which the target agent changes', async () => {
      h.getAgent.mockImplementation(async (id: string) => makeAgent({ id, name: `Agent ${id}` }));
      const view = renderHook(({ id }) => useAgentEditor(id, false, t), { initialProps: { id: 'a' } });
      await waitFor(() => expect(view.result.current.loading).toBe(false));
      expect(view.result.current.name).toBe('Agent a');

      view.rerender({ id: 'b' });
      expect(view.result.current.loading).toBe(true);

      await waitFor(() => expect(view.result.current.loading).toBe(false));
      expect(view.result.current.agent?.id).toBe('b');
      expect(view.result.current.name).toBe('Agent b');
    });

    it('ignores a response that a newer load has replaced', async () => {
      const first = deferred<Agent>();
      const second = deferred<Agent>();
      h.getAgent.mockImplementation((id: string) => (id === 'a' ? first.promise : second.promise));
      const view = renderHook(({ id }) => useAgentEditor(id, false, t), { initialProps: { id: 'a' } });
      view.rerender({ id: 'b' });

      await act(async () => {
        second.resolve(makeAgent({ id: 'b', name: 'Second' }));
      });
      expect(view.result.current.loading).toBe(false);
      expect(view.result.current.name).toBe('Second');

      await act(async () => {
        first.resolve(makeAgent({ id: 'a', name: 'First' }));
      });
      expect(view.result.current.agent?.id).toBe('b');
      expect(view.result.current.name).toBe('Second');
      expect(view.result.current.loading).toBe(false);
    });

    it('is loading again while a manual reload fetches the latest data', async () => {
      h.getAgent.mockResolvedValueOnce(makeAgent({ name: 'Before' }));
      const view = renderHook(() => useAgentEditor('agent-1', false, t));
      await waitFor(() => expect(view.result.current.loading).toBe(false));

      const refreshed = deferred<Agent>();
      h.getAgent.mockReturnValueOnce(refreshed.promise);
      let reload!: Promise<void>;
      act(() => {
        reload = view.result.current.reloadAgent();
      });
      expect(view.result.current.loading).toBe(true);

      await act(async () => {
        refreshed.resolve(makeAgent({ name: 'After' }));
        await reload;
      });
      expect(view.result.current.loading).toBe(false);
      expect(view.result.current.name).toBe('After');
      expect(view.result.current.hasChanges).toBe(false);
    });
  });
});
