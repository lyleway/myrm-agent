import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useGoalPlanSync } from '../useGoalPlanSync';
import { usePlanStore } from '@/store/chat/goals/usePlanStore';

const makePlan = () => ({
  goal: 'Test',
  reasoning: '',
  steps: [{ step_id: 'a', description: 'Step A', status: 'pending' as const, expected_output: '', dependencies: [] }],
});

describe('useGoalPlanSync', () => {
  let fetchPlan: Mock<(chatId: string) => Promise<void>>;

  beforeEach(() => {
    fetchPlan = vi.fn<(chatId: string) => Promise<void>>().mockResolvedValue(undefined);
    usePlanStore.setState({ plan: null, isLoading: false, fetchPlan });
  });

  it('asks the server for the plan when the chat opens', () => {
    renderHook(() => useGoalPlanSync('chat-1'));

    expect(fetchPlan).toHaveBeenCalledTimes(1);
    expect(fetchPlan).toHaveBeenCalledWith('chat-1');
  });

  it('drops the plan of the chat that was left and asks for the plan of the chat that was opened', () => {
    const { rerender } = renderHook(({ id }) => useGoalPlanSync(id), {
      initialProps: { id: 'chat-1' as string | null },
    });

    act(() => {
      usePlanStore.setState({ plan: makePlan() });
    });
    expect(usePlanStore.getState().plan).not.toBeNull();
    fetchPlan.mockClear();

    rerender({ id: 'chat-2' });

    expect(usePlanStore.getState().plan).toBeNull();
    expect(fetchPlan).toHaveBeenCalledWith('chat-2');
  });

  it('drops the plan and asks for none when no chat is open', () => {
    const { rerender } = renderHook(({ id }) => useGoalPlanSync(id), {
      initialProps: { id: 'chat-1' as string | null },
    });

    act(() => {
      usePlanStore.setState({ plan: makePlan() });
    });
    fetchPlan.mockClear();

    rerender({ id: null });

    expect(usePlanStore.getState().plan).toBeNull();
    expect(fetchPlan).not.toHaveBeenCalled();
  });

  it('asks the server again when the workspace stream reconnects, keeping the plan on screen until it answers', () => {
    renderHook(() => useGoalPlanSync('chat-1'));

    act(() => {
      usePlanStore.setState({ plan: makePlan() });
    });
    fetchPlan.mockClear();

    act(() => {
      window.dispatchEvent(new CustomEvent('myrm_workspace_stream_reconnected'));
    });

    expect(fetchPlan).toHaveBeenCalledTimes(1);
    expect(fetchPlan).toHaveBeenCalledWith('chat-1');
    expect(usePlanStore.getState().plan).toEqual(makePlan());
  });

  it('stops listening for reconnects once unmounted', () => {
    const { unmount } = renderHook(() => useGoalPlanSync('chat-1'));
    unmount();
    fetchPlan.mockClear();

    window.dispatchEvent(new CustomEvent('myrm_workspace_stream_reconnected'));

    expect(fetchPlan).not.toHaveBeenCalled();
  });
});
