// @vitest-environment jsdom
/**
 * The goal controls of the card name the goal on screen, and answer a double click, a goal that is still finishing its
 * last step, a goal that moved on and an answer that never came.
 *
 * Real scenario: the user pauses a goal and presses resume right away. The goal's last step is still winding down, so
 * the server refuses and the goal stays paused; the card says to try again in a moment instead of "failed", and the
 * resume button works again. Pressing resume twice in a row asks the server once. When the goal was replaced in another
 * tab, the press is refused and the card shows the goal the server has now, instead of resuming that one by mistake.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchMock, chatState, sonnerToast, stableT } = vi.hoisted(() => ({
  stableT: (key: string) => key,
  fetchMock: vi.fn(),
  chatState: { chatId: 'chat-1' },
  sonnerToast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('sonner', () => ({ toast: sonnerToast }));
vi.mock('@/lib/api', () => ({ fetchWithTimeout: fetchMock }));
vi.mock('@/components/features/checkpoint/TaskAirbagCapsule', () => ({ TaskAirbagCapsule: () => null }));
vi.mock('@/services/notification', () => ({
  notificationService: { permission: 'default', requestPermission: vi.fn() },
}));
vi.mock('@/store/useChatStore', () => ({
  default: Object.assign((selector: (state: typeof chatState) => unknown) => selector(chatState), {
    getState: () => chatState,
  }),
}));

import { useGoalStore } from '@/store/chat/goals/useGoalStore';
import { normalizeGoalState } from '@/store/chat/messageStream/streamHelpers';
import { GoalStatusCard } from '../GoalStatusCard';
import type { GoalStatus } from '../goalStatusTypes';

const jsonResponse = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
const refusal = (status: number, code: string) => jsonResponse(status, { detail: { code, message: 'refused' } });
const receipt = (status: GoalStatus, goalId = 'g1') =>
  jsonResponse(200, { status: 'success', goal_id: goalId, new_status: status });
const goalPayload = (goalId: string, status: GoalStatus) => ({
  goal_id: goalId,
  objective: `Goal ${goalId}`,
  status,
  tokens_used: 0,
  time_used_seconds: 0,
});

const isStatusPost = ([url, init]: unknown[]) =>
  String(url).endsWith('/goals/chat-1/status') && (init as RequestInit | undefined)?.method === 'POST';
const isStatusRead = ([url, init]: unknown[]) =>
  String(url).endsWith('/goals/chat-1/status') && (init as RequestInit | undefined)?.method === undefined;

/** Answers the status POSTs with `reply` and the reads of the goal with the goal the server has now. */
function serve(reply: () => Promise<Response>, serverGoal?: ReturnType<typeof goalPayload>): void {
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (isStatusPost([url, init])) {
      return reply();
    }
    return isStatusRead([url, init]) ? jsonResponse(200, { goal: serverGoal ?? null }) : jsonResponse(200);
  });
}

function openCard(status: GoalStatus): void {
  useGoalStore.setState({
    chatId: chatState.chatId,
    activeGoal: normalizeGoalState(goalPayload('g1', status)),
  });
  render(<GoalStatusCard />);
}

const resumeButton = () => screen.getByRole('button', { name: 'usageLimitResume' });
const statusPosts = () => fetchMock.mock.calls.filter(isStatusPost);
const postedActions = () => statusPosts().map(([, init]) => JSON.parse(String((init as RequestInit).body)));

describe('GoalStatusCard goal controls', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chatState.chatId = 'chat-1';
  });

  it('asks the server once when resume is pressed twice, and holds the controls until it answers', async () => {
    let answer: (response: Response) => void = () => undefined;
    serve(() => new Promise<Response>((resolve) => (answer = resolve)));
    openCard('paused');

    fireEvent.click(resumeButton());
    await waitFor(() => expect(resumeButton()).toBeDisabled());
    expect(screen.getByRole('button', { name: 'cancel' })).toBeDisabled();
    fireEvent.click(resumeButton());
    expect(statusPosts()).toHaveLength(1);

    answer(receipt('active'));
    await waitFor(() => expect(useGoalStore.getState().activeGoal?.status).toBe('active'));
    expect(sonnerToast.success).toHaveBeenCalledTimes(1);
    expect(sonnerToast.success).toHaveBeenCalledWith('goalActionSuccess_resume');
    expect(screen.getByRole('button', { name: 'cancel' })).toBeEnabled();
  });

  it('says the goal is still finishing its last step, and keeps it paused, when the server refuses the resume', async () => {
    serve(async () => refusal(409, 'goal_busy'));
    openCard('paused');

    fireEvent.click(resumeButton());

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('goalActionBusy'));
    expect(sonnerToast.error).toHaveBeenCalledTimes(1);
    expect(sonnerToast.success).not.toHaveBeenCalled();
    expect(useGoalStore.getState().activeGoal?.status).toBe('paused');
    await waitFor(() => expect(resumeButton()).toBeEnabled());
  });

  it('puts a waiting goal back to work the same way, naming the goal it was pressed for', async () => {
    serve(async () => receipt('active'));
    openCard('wait');

    fireEvent.click(resumeButton());

    await waitFor(() => expect(sonnerToast.success).toHaveBeenCalledWith('goalActionSuccess_unwait'));
    expect(postedActions()).toEqual([{ action: 'unwait', goal_id: 'g1' }]);
    expect(useGoalStore.getState().activeGoal?.status).toBe('active');
  });

  it('shows the goal the server has now, and resumes nothing, when the goal on screen was replaced elsewhere', async () => {
    serve(async () => refusal(409, 'goal_state_conflict'), goalPayload('g2', 'active'));
    openCard('paused');

    fireEvent.click(resumeButton());

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('goalActionStale'));
    await waitFor(() => expect(useGoalStore.getState().activeGoal).toMatchObject({ goalId: 'g2', status: 'active' }));
    expect(sonnerToast.success).not.toHaveBeenCalled();
    expect(postedActions()).toEqual([{ action: 'resume', goal_id: 'g1' }]);
  });

  it('says the result is not confirmed when no answer comes, and shows what the server did with the goal', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    serve(async () => Promise.reject(new Error('timed out')), goalPayload('g1', 'active'));
    openCard('paused');

    fireEvent.click(resumeButton());

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('goalActionUnconfirmed'));
    await waitFor(() => expect(useGoalStore.getState().activeGoal?.status).toBe('active'));
    expect(sonnerToast.success).not.toHaveBeenCalled();
  });

  it('names the control that failed and lets it be pressed again', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    serve(async () => jsonResponse(500));
    openCard('paused');

    fireEvent.click(resumeButton());

    await waitFor(() => expect(sonnerToast.error).toHaveBeenCalledWith('goalActionFailed_resume'));
    expect(useGoalStore.getState().activeGoal?.status).toBe('paused');
    await waitFor(() => expect(resumeButton()).toBeEnabled());
  });
});
